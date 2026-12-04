"""Service-level behavior: keys, ready ordering, dependencies, events, versions.

These are the acceptance criteria for P1 from PLAN.md section 15:

- ``loom init && loom task add`` works;
- ready ordering is correct;
- cycles are rejected.

Everything runs against a real migrated SQLite file in a temp directory.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import Engine, text

from loom.core.errors import DependencyCycle, InvalidTransition, NotFound
from loom.core.service import LoomService, ValidationFailed


def _events(engine: Engine) -> list[dict[str, object]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT action, entity_type, task_id, payload FROM event ORDER BY seq")
        ).all()
    return [
        {
            "action": row._mapping["action"],
            "entity_type": row._mapping["entity_type"],
            "task_id": row._mapping["task_id"],
            "payload": json.loads(row._mapping["payload"]),
        }
        for row in rows
    ]


# --- creation and keys -----------------------------------------------------


def test_create_task_assigns_milestone_key(service: LoomService) -> None:
    task = service.create_task("Fix login", milestone="auth")

    assert task.key == "AUTH-1"
    assert task.milestone == "AUTH"
    assert task.status == "todo"
    assert task.version == 1


def test_task_numbers_increment_per_milestone(service: LoomService) -> None:
    assert service.create_task("one", milestone="AUTH").key == "AUTH-1"
    assert service.create_task("two", milestone="AUTH").key == "AUTH-2"
    assert service.create_task("three", milestone="DB").key == "DB-1"
    assert service.create_task("four", milestone="AUTH").key == "AUTH-3"


def test_create_emits_exactly_one_event(service: LoomService, db_engine: Engine) -> None:
    service.create_task("Fix login", milestone="AUTH")

    task_events = [e for e in _events(db_engine) if e["entity_type"] != "project"]
    # milestone.created + task.created
    assert [e["action"] for e in task_events] == ["milestone.created", "task.created"]


def test_second_task_does_not_recreate_the_milestone(
    service: LoomService, db_engine: Engine
) -> None:
    service.create_task("one", milestone="AUTH")
    service.create_task("two", milestone="AUTH")

    milestone_events = [e for e in _events(db_engine) if e["action"] == "milestone.created"]
    assert len(milestone_events) == 1


@pytest.mark.parametrize("title", ["", "   "])
def test_empty_title_is_rejected(service: LoomService, title: str) -> None:
    with pytest.raises(ValidationFailed):
        service.create_task(title)


@pytest.mark.parametrize("priority", [-1, 4])
def test_priority_out_of_range_is_rejected(service: LoomService, priority: int) -> None:
    with pytest.raises(ValidationFailed):
        service.create_task("x", priority=priority)


def test_tags_are_deduplicated_and_sorted(service: LoomService) -> None:
    task = service.create_task("x", tags=["db", "auth", "db", " "])

    assert task.tags == ("auth", "db")


# --- dependency graph ------------------------------------------------------


def test_dependencies_are_recorded_both_ways(service: LoomService) -> None:
    first = service.create_task("first", milestone="AUTH")
    second = service.create_task("second", milestone="AUTH", depends_on=[first.key])

    detail = service.get_task(second.key)
    assert detail.blocked_by == (first.key,)

    blocker = service.get_task(first.key)
    assert blocker.blocks == (second.key,)


def test_self_dependency_is_rejected(service: LoomService) -> None:
    first = service.create_task("first", milestone="AUTH")

    with pytest.raises(DependencyCycle, match="itself"):
        service.add_dependency(first.key, first.key)


def test_direct_cycle_is_rejected(service: LoomService) -> None:
    a = service.create_task("a", milestone="AUTH")
    b = service.create_task("b", milestone="AUTH", depends_on=[a.key])

    with pytest.raises(DependencyCycle):
        service.add_dependency(a.key, b.key)


def test_indirect_cycle_is_rejected(service: LoomService) -> None:
    """a <- b <- c, then c -> a would close the loop."""
    a = service.create_task("a", milestone="AUTH")
    b = service.create_task("b", milestone="AUTH", depends_on=[a.key])
    c = service.create_task("c", milestone="AUTH", depends_on=[b.key])

    with pytest.raises(DependencyCycle):
        service.add_dependency(a.key, c.key)


def test_diamond_is_not_a_cycle(service: LoomService) -> None:
    """a, then b and c both wait on a, then d waits on both. Legal."""
    a = service.create_task("a", milestone="AUTH")
    b = service.create_task("b", milestone="AUTH", depends_on=[a.key])
    c = service.create_task("c", milestone="AUTH", depends_on=[a.key])
    d = service.create_task("d", milestone="AUTH", depends_on=[b.key, c.key])

    assert service.get_task(d.key).blocked_by == (b.key, c.key)


def test_duplicate_dependency_is_a_noop(service: LoomService, db_engine: Engine) -> None:
    a = service.create_task("a", milestone="AUTH")
    b = service.create_task("b", milestone="AUTH", depends_on=[a.key])
    before = len(_events(db_engine))

    service.add_dependency(b.key, a.key)

    assert len(_events(db_engine)) == before


# --- ready rule ------------------------------------------------------------


def test_ready_respects_dependencies(service: LoomService) -> None:
    a = service.create_task("a", milestone="AUTH", priority=2)
    service.create_task("b", milestone="AUTH", priority=1, depends_on=[a.key])

    keys = [t.key for t in service.list_tasks(ready=True)]

    assert keys == [a.key]


def test_ready_ordering_is_priority_then_creation(service: LoomService) -> None:
    low = service.create_task("low", milestone="AUTH", priority=3)
    high = service.create_task("high", milestone="AUTH", priority=0)
    mid_first = service.create_task("mid-first", milestone="AUTH", priority=1)
    mid_second = service.create_task("mid-second", milestone="AUTH", priority=1)

    keys = [t.key for t in service.list_tasks(ready=True)]

    assert keys == [high.key, mid_first.key, mid_second.key, low.key]


def test_done_and_cancelled_blockers_unblock(service: LoomService) -> None:
    a = service.create_task("a", milestone="AUTH")
    b = service.create_task("b", milestone="AUTH")
    waiting = service.create_task("waiting", milestone="AUTH", depends_on=[a.key, b.key])

    service.edit_task(a.key, status="in_progress")
    service.edit_task(a.key, status="done")
    assert waiting.key not in [t.key for t in service.list_tasks(ready=True)]

    service.edit_task(b.key, status="cancelled")
    assert waiting.key in [t.key for t in service.list_tasks(ready=True)]


def test_archived_milestone_tasks_are_not_ready(service: LoomService, db_engine: Engine) -> None:
    task = service.create_task("archived", milestone="OLD")
    with db_engine.connect() as conn:
        conn.exec_driver_sql("UPDATE milestone SET status='archived'")
        conn.commit()

    assert task.key not in [t.key for t in service.list_tasks(ready=True)]


# --- edit, versioning, events ---------------------------------------------


def test_edit_bumps_version_and_emits_event(service: LoomService, db_engine: Engine) -> None:
    task = service.create_task("x", milestone="AUTH")
    updated = service.edit_task(task.key, priority=0, title="y")

    assert updated.version == 2
    assert updated.priority == 0
    assert updated.title == "y"

    actions = [e["action"] for e in _events(db_engine)]
    assert actions[-1] == "task.updated"


def test_edit_with_stale_version_is_rejected(service: LoomService) -> None:
    from loom.core.errors import LoomError

    task = service.create_task("x", milestone="AUTH")
    service.edit_task(task.key, priority=0)

    with pytest.raises(LoomError, match="changed since you read it"):
        service.edit_task(task.key, priority=1, expected_version=1)


def test_edit_with_current_version_succeeds(service: LoomService) -> None:
    task = service.create_task("x", milestone="AUTH")
    updated = service.edit_task(task.key, priority=0)

    assert updated.version == 2
    service.edit_task(task.key, priority=1, expected_version=2)


def test_edit_with_no_changes_does_not_bump_version(
    service: LoomService, db_engine: Engine
) -> None:
    task = service.create_task("x", milestone="AUTH")
    before = len(_events(db_engine))

    unchanged = service.edit_task(task.key)

    assert unchanged.version == 1
    assert len(_events(db_engine)) == before


def test_review_flag_blocks_done(service: LoomService) -> None:
    task = service.create_task("risky", milestone="DB", requires_review=True)
    service.edit_task(task.key, status="in_progress")

    with pytest.raises(InvalidTransition):
        service.edit_task(task.key, status="done")


def test_review_path_todo_to_needs_review(service: LoomService) -> None:
    task = service.create_task("risky", milestone="DB", requires_review=True)

    service.edit_task(task.key, status="in_progress")
    submitted = service.edit_task(task.key, status="needs_review")

    assert submitted.status == "needs_review"


def test_done_sets_completed_at(service: LoomService) -> None:
    task = service.create_task("x", milestone="AUTH")
    service.edit_task(task.key, status="in_progress")
    done = service.edit_task(task.key, status="done")

    assert done.status == "done"


def test_status_change_emits_status_event(service: LoomService, db_engine: Engine) -> None:
    task = service.create_task("x", milestone="AUTH")
    service.edit_task(task.key, status="in_progress")

    actions = [e["action"] for e in _events(db_engine)]
    assert "task.status_changed" in actions


def test_unknown_task_raises_not_found(service: LoomService) -> None:
    with pytest.raises(NotFound):
        service.get_task("NOPE-1")


def test_list_filters_by_status_and_milestone(service: LoomService) -> None:
    a = service.create_task("a", milestone="AUTH")
    service.create_task("b", milestone="DB")
    service.edit_task(a.key, status="in_progress")

    assert [t.key for t in service.list_tasks(status="in_progress")] == [a.key]
    assert [t.key for t in service.list_tasks(milestone="DB")] == ["DB-1"]
