"""SQLAlchemy 2 declarative models for the schema in PLAN.md section 5.

Design notes worth knowing before reading the classes:

**Text timestamps, not DATETIME.** Every timestamp is a TEXT column holding
``YYYY-MM-DDTHH:MM:SS.mmmZ`` (see :mod:`loom.core.clock`). It keeps the SQLite
file inspectable with plain ``sqlite3`` and makes the committed JSONL export
(D-03) byte-identical to what the DB stores. Comparisons are lexicographic and
correct because the format is fixed-width UTC.

**CHECK constraints mirror the plan's SQL.** They are the database's last line
of defense: the service validates first (for good error messages), but a
constraint violation is what makes "impossible state" impossible even when a
future code path forgets a rule.

**No ``relationship()`` on purpose.** Loom runs explicit SQL through
``write_tx``; lazy-loading relationships invite N+1 queries and surprise I/O
inside a transaction (PLAN.md section 6.1: no long-held locks). Explicit joins
in :mod:`loom.db.queries` keep every query visible.

**JSON columns.** ``tags`` and ``files_touched`` are TEXT containing a JSON
array. :class:`JSONList` round-trips through Pydantic so a malformed value
fails at write time rather than at read time (PLAN.md section 5).
"""

from __future__ import annotations

from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from loom.core.errors import LoomError

__all__ = [
    "Actor",
    "Base",
    "Event",
    "Handoff",
    "JSONList",
    "MalformedJSON",
    "Milestone",
    "Note",
    "Project",
    "Task",
    "TaskDependency",
]

_str_list = TypeAdapter(list[str])


class MalformedJSON(LoomError):
    """A JSON column held something that is not the type it claims to be."""

    code = "malformed_json"


class JSONList(TypeDecorator[list[str]]):
    """A ``list[str]`` stored as a JSON text column.

    Validation happens on the way *in* (Pydantic), so a bad value never
    reaches the database. On the way out a corrupt row raises
    :class:`MalformedJSON` with an actionable hint instead of a bare
    ``json.JSONDecodeError``.
    """

    impl = Text
    cache_ok = True

    def process_bind_param(
        self,
        value: list[str] | None,
        dialect: Any,
    ) -> str:
        if value is None:
            return "[]"
        try:
            return _str_list.dump_json(value).decode()
        except ValidationError as exc:  # pragma: no cover - guarded by callers
            raise MalformedJSON(
                f"Expected a list of strings: {exc}",
                hint="Tags and file lists must be plain strings.",
            ) from exc

    def process_result_value(
        self,
        value: str | None,
        dialect: Any,
    ) -> list[str]:
        if value is None:
            return []
        try:
            return _str_list.validate_json(value)
        except ValidationError as exc:
            raise MalformedJSON(
                f"Stored JSON is not a list of strings: {value!r}",
                hint="The database row is corrupt; restore from the export or a backup.",
            ) from exc


class Base(DeclarativeBase):
    """Declarative base; ``Base.metadata`` is what Alembic autogenerates from."""


class Project(Base):
    """The single row describing this Loom project (D-02: one per directory)."""

    __tablename__ = "project"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Milestone(Base):
    """A grouping that also supplies the key prefix for its tasks (``AUTH-3``)."""

    __tablename__ = "milestone"
    __table_args__ = (
        CheckConstraint("status IN ('active','done','archived')", name="ck_milestone_status"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String, nullable=False, default="active")
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Task(Base):
    """The unit of work; see PLAN.md section 3.2 for the status machine."""

    __tablename__ = "task"
    __table_args__ = (
        CheckConstraint(
            "status IN ('todo','in_progress','blocked','needs_review','done','cancelled')",
            name="ck_task_status",
        ),
        CheckConstraint("priority BETWEEN 0 AND 3", name="ck_task_priority"),
        CheckConstraint("requires_review IN (0,1)", name="ck_task_requires_review"),
        # A claim is all-or-nothing: either the task has an owner and a token,
        # or it has neither. This makes "half-claimed" states unrepresentable.
        CheckConstraint("(claimed_by IS NULL) = (claim_token IS NULL)", name="ck_task_claim_pair"),
        Index("ix_task_ready", "status", "priority", "created_at"),
        Index("ix_task_milestone", "milestone_id", "status"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    milestone_id: Mapped[str | None] = mapped_column(
        ForeignKey("milestone.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String, nullable=False, default="todo")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    requires_review: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tags: Mapped[list[str]] = mapped_column(JSONList, nullable=False, default=list)
    claimed_by: Mapped[str | None] = mapped_column(ForeignKey("actor.id"), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String, nullable=True)
    claim_expires_at: Mapped[str | None] = mapped_column(String, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)
    completed_at: Mapped[str | None] = mapped_column(String, nullable=True)


class TaskDependency(Base):
    """Finish-to-start edge: ``task_id`` waits for ``depends_on_task_id``."""

    __tablename__ = "task_dependency"
    __table_args__ = (
        CheckConstraint("task_id <> depends_on_task_id", name="ck_dependency_not_self"),
        Index("ix_dep_blocker", "depends_on_task_id"),
    )

    task_id: Mapped[str] = mapped_column(
        ForeignKey("task.id", ondelete="CASCADE"), primary_key=True
    )
    depends_on_task_id: Mapped[str] = mapped_column(
        ForeignKey("task.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Actor(Base):
    """A human or an agent. Tokens arrive in P3; P1 only needs the local row."""

    __tablename__ = "actor"
    __table_args__ = (
        CheckConstraint("kind IN ('human','agent')", name="ck_actor_kind"),
        CheckConstraint("role IN ('owner','reviewer','worker','reader')", name="ck_actor_role"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False, default="worker")
    token_hash: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)
    token_prefix: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    last_seen_at: Mapped[str | None] = mapped_column(String, nullable=True)


class Note(Base):
    """Durable project memory: decisions, constraints, gotchas."""

    __tablename__ = "note"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('decision','architecture','constraint','convention','gotcha')",
            name="ck_note_kind",
        ),
        CheckConstraint(
            "status IN ('proposed','accepted','rejected','superseded')",
            name="ck_note_status",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="accepted")
    superseded_by: Mapped[str | None] = mapped_column(ForeignKey("note.id"), nullable=True)
    task_id: Mapped[str | None] = mapped_column(
        ForeignKey("task.id", ondelete="SET NULL"), nullable=True
    )
    tags: Mapped[list[str]] = mapped_column(JSONList, nullable=False, default=list)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("actor.id"), nullable=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class Handoff(Base):
    """End-of-session / blocker report so a cold session can continue."""

    __tablename__ = "handoff"
    __table_args__ = (
        CheckConstraint(
            "reason IN ('session_end','blocked','review_submitted',"
            "'changes_requested','abandoned')",
            name="ck_handoff_reason",
        ),
        Index("ix_handoff_task", "task_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"), nullable=False)
    actor_id: Mapped[str] = mapped_column(ForeignKey("actor.id"), nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    files_touched: Mapped[list[str]] = mapped_column(JSONList, nullable=False, default=list)
    what_failed: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_step: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Event(Base):
    """Append-only audit log and change feed (PLAN.md design principle 2).

    ``seq`` is SQLite's ``INTEGER PRIMARY KEY AUTOINCREMENT``: monotonic and
    gap-free enough for cursors, and the reason ``loom log --since`` will work.
    """

    __tablename__ = "event"
    __table_args__ = (
        Index("ix_event_entity", "entity_type", "entity_id", "seq"),
        Index("ix_event_task", "task_id", "seq"),
        {"sqlite_autoincrement": True},
    )

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    entity_id: Mapped[str] = mapped_column(String, nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("actor.id"), nullable=True)
    task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(String, nullable=False)
