"""``LoomService``: the single façade every interface calls.

PLAN.md design principle 3: CLI, HTTP, MCP and web all go through this class;
no business logic in routers or commands. P1 implements the task-graph half —
create, list, show, edit, depend — plus the event log. Claims, handoffs and
reviews arrive in P2 and reuse the same transaction helper.

Two invariants from PLAN.md section 5 are enforced here and covered by tests:

- every task mutation bumps ``version`` and writes exactly one event row, in
  the same transaction as the change;
- the dependency graph stays acyclic.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection

from loom.core.clock import utcnow
from loom.core.errors import LoomError
from loom.core.ids import new_ulid
from loom.core.state_machine import validate_transition
from loom.db.engine import write_tx
from loom.db.migrate import ensure_schema
from loom.db.queries import (
    assert_no_cycle,
    dependency_keys,
    get_task_row,
    next_task_number,
    ready_task_ids,
)

__all__ = ["LoomService", "TaskDetail", "TaskSummary", "ValidationFailed"]

DEFAULT_MILESTONE = "GEN"


class ValidationFailed(LoomError):
    """A caller-supplied value is out of range or malformed."""

    code = "validation_error"


@dataclass(frozen=True)
class TaskSummary:
    """Cheap task shape for lists and boards (no dependency walk)."""

    key: str
    title: str
    status: str
    priority: int
    requires_review: bool
    milestone: str | None
    tags: tuple[str, ...]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class TaskDetail(TaskSummary):
    """Full task shape for `loom task show` and the API detail route."""

    id: str = ""
    description: str = ""
    version: int = 1
    blocked_by: tuple[str, ...] = ()
    blocks: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ActorInfo:
    """The identity a service instance acts as. P1 has exactly one local actor."""

    id: str
    name: str
    kind: str
    role: str


class LoomService:
    """All task-graph use cases. Construct once per process, reuse per command."""

    def __init__(self, engine: Engine, *, actor: ActorInfo | None = None) -> None:
        self.engine = engine
        self._actor = actor
        ensure_schema(engine)

    # -- setup -------------------------------------------------------------

    def initialize(self, *, name: str | None = None) -> ActorInfo:
        """Create the project row and local actor if missing; idempotent.

        ``loom init`` calls this, but so does any write path: a database that
        was migrated but never initialized still needs someone to attribute
        events to.
        """
        with write_tx(self.engine) as conn:
            actor = self._ensure_actor(conn)
            row = conn.execute(text("SELECT id FROM project LIMIT 1")).first()
            if row is None:
                conn.execute(
                    text(
                        "INSERT INTO project (id, name, created_at) "
                        "VALUES (:id, :name, :created_at)"
                    ),
                    {"id": new_ulid(), "name": name or "loom", "created_at": utcnow()},
                )
                self._record_event(
                    conn,
                    entity_type="project",
                    entity_id="project",
                    action="project.initialized",
                    actor_id=actor.id,
                    payload={"name": name or "loom"},
                )
        self._actor = actor
        return actor

    # -- tasks -------------------------------------------------------------

    def create_task(
        self,
        title: str,
        *,
        milestone: str = DEFAULT_MILESTONE,
        priority: int = 2,
        requires_review: bool = False,
        description: str = "",
        tags: Sequence[str] = (),
        depends_on: Sequence[str] = (),
    ) -> TaskDetail:
        """Create a task and its dependency edges in one transaction."""
        self._validate_title(title)
        self._validate_priority(priority)
        clean_tags = self._clean_tags(tags)

        with write_tx(self.engine) as conn:
            actor = self._ensure_actor(conn)
            milestone_key = milestone.strip().upper() or DEFAULT_MILESTONE
            milestone_id = self._ensure_milestone(conn, milestone_key, actor_id=actor.id)

            number = next_task_number(conn, milestone_key)
            key = f"{milestone_key}-{number}"
            now = utcnow()
            task_id = new_ulid()

            conn.execute(
                text(
                    """
                    INSERT INTO task (
                        id, key, milestone_id, title, description, status,
                        priority, requires_review, tags, version,
                        created_at, updated_at
                    ) VALUES (
                        :id, :key, :milestone_id, :title, :description, 'todo',
                        :priority, :requires_review, :tags, 1,
                        :created_at, :updated_at
                    )
                    """
                ),
                {
                    "id": task_id,
                    "key": key,
                    "milestone_id": milestone_id,
                    "title": title.strip(),
                    "description": description,
                    "priority": priority,
                    "requires_review": int(requires_review),
                    "tags": json.dumps(clean_tags),
                    "created_at": now,
                    "updated_at": now,
                },
            )

            for dependency in depends_on:
                self._insert_dependency(
                    conn,
                    task_id=task_id,
                    task_key=key,
                    depends_on_key=dependency,
                    actor_id=actor.id,
                    emit_event=False,
                )

            self._record_event(
                conn,
                entity_type="task",
                entity_id=task_id,
                action="task.created",
                actor_id=actor.id,
                task_id=task_id,
                payload={"key": key, "title": title.strip(), "priority": priority},
            )
            if depends_on:
                self._record_event(
                    conn,
                    entity_type="task",
                    entity_id=task_id,
                    action="task.dependencies_set",
                    actor_id=actor.id,
                    task_id=task_id,
                    payload={"key": key, "depends_on": list(depends_on)},
                )

        return self.get_task(key)

    def list_tasks(
        self,
        *,
        ready: bool = False,
        status: str | None = None,
        milestone: str | None = None,
        include_cancelled: bool = False,
        limit: int = 200,
    ) -> list[TaskSummary]:
        """List tasks in deterministic priority order.

        ``ready=True`` applies the PLAN.md section 3.3 rule, which is why it
        consults the dependency graph and claim state rather than just status.
        """
        with self.engine.connect() as conn:
            if ready:
                ids = ready_task_ids(conn, now=utcnow(), limit=limit)
                if not ids:
                    return []
                rows = conn.execute(
                    text(
                        "SELECT t.*, m.key AS milestone_key FROM task AS t "
                        "LEFT JOIN milestone AS m ON m.id = t.milestone_id "
                        f"WHERE t.id IN ({','.join(f':id{i}' for i in range(len(ids)))})"
                    ),
                    {f"id{i}": value for i, value in enumerate(ids)},
                ).all()
                by_id = {row._mapping["id"]: row for row in rows}
                return [self._summary(by_id[task_id]) for task_id in ids if task_id in by_id]

            clauses: list[str] = []
            params: dict[str, object] = {"limit": limit}
            if status is not None:
                clauses.append("t.status = :status")
                params["status"] = status
            if milestone is not None:
                clauses.append("m.key = :milestone")
                params["milestone"] = milestone.upper()
            if not include_cancelled:
                clauses.append("t.status <> 'cancelled'")

            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                text(
                    "SELECT t.*, m.key AS milestone_key FROM task AS t "
                    "LEFT JOIN milestone AS m ON m.id = t.milestone_id "
                    f"{where} ORDER BY t.priority ASC, t.created_at ASC LIMIT :limit"
                ),
                params,
            ).all()

        return [self._summary(row) for row in rows]

    def get_task(self, key: str) -> TaskDetail:
        """Fetch one task with its dependency edges resolved to keys."""
        with self.engine.connect() as conn:
            row = get_task_row(conn, key)
            blocked_by = dependency_keys(conn, row._mapping["id"])
            blocks = [
                item[0]
                for item in conn.execute(
                    text(
                        "SELECT t.key FROM task_dependency AS d "
                        "JOIN task AS t ON t.id = d.task_id "
                        "WHERE d.depends_on_task_id = :id ORDER BY t.key"
                    ),
                    {"id": row._mapping["id"]},
                ).all()
            ]
            milestone = conn.execute(
                text("SELECT key FROM milestone WHERE id = :id"),
                {"id": row._mapping["milestone_id"]},
            ).scalar()

        return self._detail(
            row,
            milestone=milestone,
            blocked_by=tuple(blocked_by),
            blocks=tuple(blocks),
        )

    def edit_task(
        self,
        key: str,
        *,
        title: str | None = None,
        description: str | None = None,
        priority: int | None = None,
        requires_review: bool | None = None,
        tags: Sequence[str] | None = None,
        status: str | None = None,
        expected_version: int | None = None,
    ) -> TaskDetail:
        """Patch fields; bumps ``version`` and emits one event.

        ``expected_version`` implements the optimistic-concurrency check from
        PLAN.md section 6.2 (the API's ``If-Match``). Action endpoints in P2
        rely on state preconditions instead, so agents avoid read-modify-write.
        """
        if title is not None:
            self._validate_title(title)
        if priority is not None:
            self._validate_priority(priority)

        with write_tx(self.engine) as conn:
            actor = self._ensure_actor(conn)
            row = get_task_row(conn, key)
            mapping = row._mapping
            task_id = mapping["id"]
            task_key = mapping["key"]

            if expected_version is not None and int(mapping["version"]) != expected_version:
                raise LoomError(
                    f"{task_key} changed since you read it "
                    f"(version {mapping['version']}, expected {expected_version}).",
                    hint="Re-read the task and retry with the current version.",
                    context={"task": task_key, "version": mapping["version"]},
                )

            changes: dict[str, object] = {}
            if title is not None:
                changes["title"] = title.strip()
            if description is not None:
                changes["description"] = description
            if priority is not None:
                changes["priority"] = priority
            if requires_review is not None:
                changes["requires_review"] = int(requires_review)
            if tags is not None:
                changes["tags"] = json.dumps(self._clean_tags(tags))
            if status is not None:
                validate_transition(
                    str(mapping["status"]),
                    status,
                    task_key=task_key,
                    actor_kind=actor.kind,
                    actor_role=actor.role,
                    requires_review=bool(mapping["requires_review"]),
                    is_claim_holder=mapping["claimed_by"] == actor.id,
                )
                changes["status"] = status
                if status == "done":
                    changes["completed_at"] = utcnow()

            if not changes:
                return self.get_task(task_key)

            now = utcnow()
            assignments = ", ".join(f"{column} = :{column}" for column in changes)
            conn.execute(
                text(
                    f"UPDATE task SET {assignments}, "
                    "version = version + 1, updated_at = :updated_at WHERE id = :id"
                ),
                {**changes, "updated_at": now, "id": task_id},
            )
            self._record_event(
                conn,
                entity_type="task",
                entity_id=task_id,
                action="task.status_changed" if "status" in changes else "task.updated",
                actor_id=actor.id,
                task_id=task_id,
                payload={"key": task_key, "fields": sorted(changes)},
            )

        return self.get_task(task_key)

    def add_dependency(self, key: str, depends_on: str) -> TaskDetail:
        """Add a finish-to-start edge, rejecting cycles inside the transaction."""
        with write_tx(self.engine) as conn:
            actor = self._ensure_actor(conn)
            row = get_task_row(conn, key)
            task_id, task_key = row._mapping["id"], row._mapping["key"]
            self._insert_dependency(
                conn,
                task_id=task_id,
                task_key=task_key,
                depends_on_key=depends_on,
                actor_id=actor.id,
                emit_event=True,
            )
        return self.get_task(task_key)

    # -- internals ---------------------------------------------------------

    def _ensure_actor(self, conn: Connection) -> ActorInfo:
        """The local actor row. P1 has no auth; P3 adds real tokens."""
        if self._actor is not None:
            return self._actor

        row = conn.execute(
            text("SELECT id, name, kind, role FROM actor ORDER BY created_at LIMIT 1")
        ).first()
        if row is None:
            actor = ActorInfo(id=new_ulid(), name="local", kind="human", role="owner")
            conn.execute(
                text(
                    "INSERT INTO actor (id, name, kind, role, created_at) "
                    "VALUES (:id, :name, :kind, :role, :created_at)"
                ),
                {
                    "id": actor.id,
                    "name": actor.name,
                    "kind": actor.kind,
                    "role": actor.role,
                    "created_at": utcnow(),
                },
            )
            self._actor = actor
            return actor

        actor = ActorInfo(
            id=row._mapping["id"],
            name=row._mapping["name"],
            kind=row._mapping["kind"],
            role=row._mapping["role"],
        )
        self._actor = actor
        return actor

    def _ensure_milestone(self, conn: Connection, key: str, *, actor_id: str) -> str:
        row = conn.execute(text("SELECT id FROM milestone WHERE key = :key"), {"key": key}).first()
        if row is not None:
            return str(row[0])

        milestone_id = new_ulid()
        conn.execute(
            text(
                "INSERT INTO milestone (id, key, title, description, status, position, created_at) "
                "VALUES (:id, :key, :title, '', 'active', :position, :created_at)"
            ),
            {
                "id": milestone_id,
                "key": key,
                "title": key,
                "position": 0,
                "created_at": utcnow(),
            },
        )
        self._record_event(
            conn,
            entity_type="milestone",
            entity_id=milestone_id,
            action="milestone.created",
            actor_id=actor_id,
            payload={"key": key},
        )
        return milestone_id

    def _insert_dependency(
        self,
        conn: Connection,
        *,
        task_id: str,
        task_key: str,
        depends_on_key: str,
        actor_id: str,
        emit_event: bool,
    ) -> None:
        blocker = get_task_row(conn, depends_on_key)
        blocker_id = blocker._mapping["id"]
        blocker_key = blocker._mapping["key"]

        assert_no_cycle(conn, task_id=task_id, depends_on_id=blocker_id)

        existing = conn.execute(
            text(
                "SELECT 1 FROM task_dependency "
                "WHERE task_id = :task_id AND depends_on_task_id = :blocker_id"
            ),
            {"task_id": task_id, "blocker_id": blocker_id},
        ).first()
        if existing is not None:
            return

        conn.execute(
            text(
                "INSERT INTO task_dependency (task_id, depends_on_task_id, created_at) "
                "VALUES (:task_id, :blocker_id, :created_at)"
            ),
            {"task_id": task_id, "blocker_id": blocker_id, "created_at": utcnow()},
        )
        if emit_event:
            self._record_event(
                conn,
                entity_type="task",
                entity_id=task_id,
                action="task.dependency_added",
                actor_id=actor_id,
                task_id=task_id,
                payload={"key": task_key, "depends_on": blocker_key},
            )

    def _record_event(
        self,
        conn: Connection,
        *,
        entity_type: str,
        entity_id: str,
        action: str,
        actor_id: str | None = None,
        task_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Append one audit row. Always called inside the mutation's transaction."""
        conn.execute(
            text(
                "INSERT INTO event (entity_type, entity_id, action, actor_id, "
                "task_id, payload, created_at) VALUES (:entity_type, :entity_id, "
                ":action, :actor_id, :task_id, :payload, :created_at)"
            ),
            {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "action": action,
                "actor_id": actor_id,
                "task_id": task_id,
                "payload": json.dumps(payload or {}, sort_keys=True),
                "created_at": utcnow(),
            },
        )

    @staticmethod
    def _validate_title(title: str) -> None:
        if not title or not title.strip():
            raise ValidationFailed(
                "A task needs a title.",
                hint='Pass a title, e.g. loom task add "Fix the login redirect".',
            )

    @staticmethod
    def _validate_priority(priority: int) -> None:
        if not 0 <= priority <= 3:
            raise ValidationFailed(
                f"Priority must be 0-3, got {priority}.",
                hint="0 is highest (urgent), 3 is lowest.",
            )

    @staticmethod
    def _clean_tags(tags: Sequence[str]) -> list[str]:
        cleaned = [tag.strip() for tag in tags if tag and tag.strip()]
        return sorted(dict.fromkeys(cleaned))

    @staticmethod
    def _summary(row: Any) -> TaskSummary:
        mapping = row._mapping
        return TaskSummary(
            key=mapping["key"],
            title=mapping["title"],
            status=mapping["status"],
            priority=mapping["priority"],
            requires_review=bool(mapping["requires_review"]),
            milestone=mapping.get("milestone_key"),
            tags=tuple(json.loads(mapping["tags"])),
            created_at=mapping["created_at"],
            updated_at=mapping["updated_at"],
        )

    @staticmethod
    def _detail(
        row: Any,
        *,
        milestone: str | None,
        blocked_by: tuple[str, ...],
        blocks: tuple[str, ...],
    ) -> TaskDetail:
        mapping = row._mapping
        return TaskDetail(
            key=mapping["key"],
            title=mapping["title"],
            status=mapping["status"],
            priority=mapping["priority"],
            requires_review=bool(mapping["requires_review"]),
            milestone=milestone,
            tags=tuple(json.loads(mapping["tags"])),
            created_at=mapping["created_at"],
            updated_at=mapping["updated_at"],
            id=mapping["id"],
            description=mapping["description"],
            version=mapping["version"],
            blocked_by=blocked_by,
            blocks=blocks,
        )
