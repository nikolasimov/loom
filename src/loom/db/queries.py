"""Queries that are clearer as SQL than as ORM traversal.

The ready-task rule (PLAN.md section 3.3) and the cycle check are the two
places where the shape of the query *is* the logic. Writing them as explicit
SQL keeps the indexes in view and makes ``EXPLAIN QUERY PLAN`` usable when the
5,000-task performance smoke test in section 14 starts to matter.

Everything here takes an open :class:`sqlalchemy.engine.Connection` so it can
run inside ``write_tx`` (correct for the cycle check) or on a read-only
connection (correct for listings).
"""

from __future__ import annotations

from sqlalchemy import Connection, text
from sqlalchemy.engine import Row

from loom.core.errors import DependencyCycle, NotFound

__all__ = [
    "assert_no_cycle",
    "dependency_keys",
    "next_task_number",
    "ready_task_ids",
]

# A task is ready when it is todo, its milestone is not archived, nothing is
# blocking it, and no live claim exists. ``<= :now`` handles expiry lazily:
# P2's reaper will make the status change explicit and emit an event, but the
# query must never hand out a task whose lease already lapsed.
_READY_SQL = """
SELECT t.id
FROM task AS t
LEFT JOIN milestone AS m ON m.id = t.milestone_id
WHERE t.status = 'todo'
  AND (m.id IS NULL OR m.status <> 'archived')
  AND (t.claim_token IS NULL OR t.claim_expires_at <= :now)
  AND NOT EXISTS (
      SELECT 1
      FROM task_dependency AS d
      JOIN task AS blocker ON blocker.id = d.depends_on_task_id
      WHERE d.task_id = t.id
        AND blocker.status NOT IN ('done', 'cancelled')
  )
ORDER BY t.priority ASC, t.created_at ASC
LIMIT :limit
"""


def ready_task_ids(conn: Connection, *, now: str, limit: int = 200) -> list[str]:
    """Ready task ids in deterministic priority order (see module docstring)."""
    rows = conn.execute(text(_READY_SQL), {"now": now, "limit": limit}).all()
    return [row[0] for row in rows]


def next_task_number(conn: Connection, milestone_key: str) -> int:
    """The next per-milestone task number for key generation (``AUTH-7``).

    Must run inside a write transaction: two concurrent ``task add`` calls
    would otherwise compute the same number and collide on the unique ``key``.
    The ``BEGIN IMMEDIATE`` in ``write_tx`` is what makes read-then-write safe.
    """
    prefix = f"{milestone_key}-"
    row = conn.execute(
        text("SELECT MAX(CAST(SUBSTR(key, :offset) AS INTEGER)) FROM task WHERE key LIKE :like"),
        {"offset": len(prefix) + 1, "like": f"{prefix}%"},
    ).one()
    current = row[0]
    return 1 if current is None else int(current) + 1


def dependency_keys(conn: Connection, task_id: str) -> list[str]:
    """Keys of the tasks ``task_id`` waits for."""
    rows = conn.execute(
        text(
            "SELECT blocker.key FROM task_dependency AS d "
            "JOIN task AS blocker ON blocker.id = d.depends_on_task_id "
            "WHERE d.task_id = :task_id ORDER BY blocker.key"
        ),
        {"task_id": task_id},
    ).all()
    return [row[0] for row in rows]


def assert_no_cycle(conn: Connection, *, task_id: str, depends_on_id: str) -> None:
    """Raise :class:`DependencyCycle` if the new edge would close a loop.

    The walk follows ``depends_on`` edges starting at the prospective blocker:
    if it can reach the task itself, then the task would (transitively) wait on
    itself. A recursive CTE does this in one statement. Cycles are the one
    invariant that cannot be expressed as a CHECK constraint in SQLite, which
    is why it is enforced here, inside the same write transaction as the insert.
    """
    if task_id == depends_on_id:
        raise DependencyCycle(
            "A task cannot depend on itself.",
            hint="Pick a different task.",
        )

    row = conn.execute(
        text(
            """
            WITH RECURSIVE reach(id) AS (
                SELECT :start
                UNION
                SELECT d.depends_on_task_id
                FROM task_dependency AS d
                JOIN reach AS r ON d.task_id = r.id
            )
            SELECT 1 FROM reach WHERE id = :target LIMIT 1
            """
        ),
        {"start": depends_on_id, "target": task_id},
    ).first()

    if row is not None:
        raise DependencyCycle(
            "That dependency would create a cycle.",
            hint="Remove the existing dependency that closes the loop, then retry.",
        )


def get_task_row(conn: Connection, key: str) -> Row[tuple[object, ...]]:
    """Fetch a task by public key or internal id, or raise :class:`NotFound`."""
    row = conn.execute(
        text("SELECT * FROM task WHERE key = :key OR id = :key"), {"key": key}
    ).first()
    if row is None:
        raise NotFound(
            f"No task matches {key!r}.",
            hint="Run `loom task list --all` to see the keys that exist.",
            context={"task": key},
        )
    return row
