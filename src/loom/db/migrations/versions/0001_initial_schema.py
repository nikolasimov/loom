"""P1 initial schema: project, milestone, task, dependency, actor, note, handoff, event.

Revision ID: 0001
Revises:
Create Date: 2026-12-04

Generated with ``alembic revision --autogenerate`` against
:mod:`loom.db.models`, then edited for a stable revision id (``0001``, see
PLAN.md section 15) and a missing import.

Deliberately **not** in this revision: the FTS5 external-content tables and
triggers from PLAN.md section 5. Search arrives with the endpoints that expose
it; adding FTS now would mean maintaining triggers for every write path before
there is a query to justify them. The migration after this one adds them.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from loom.db.models import JSONList

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "actor",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=True),
        sa.Column("token_prefix", sa.String(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("last_seen_at", sa.String(), nullable=True),
        sa.CheckConstraint("kind IN ('human','agent')", name="ck_actor_kind"),
        sa.CheckConstraint("role IN ('owner','reviewer','worker','reader')", name="ck_actor_role"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
        sa.UniqueConstraint("token_hash"),
    )

    op.create_table(
        "milestone",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.CheckConstraint("status IN ('active','done','archived')", name="ck_milestone_status"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
    )

    op.create_table(
        "project",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "task",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("milestone_id", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("requires_review", sa.Integer(), nullable=False),
        sa.Column("tags", JSONList(), nullable=False),
        sa.Column("claimed_by", sa.String(), nullable=True),
        sa.Column("claim_token", sa.String(), nullable=True),
        sa.Column("claim_expires_at", sa.String(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.Column("completed_at", sa.String(), nullable=True),
        sa.CheckConstraint(
            "status IN ('todo','in_progress','blocked','needs_review','done','cancelled')",
            name="ck_task_status",
        ),
        sa.CheckConstraint(
            "(claimed_by IS NULL) = (claim_token IS NULL)", name="ck_task_claim_pair"
        ),
        sa.CheckConstraint("priority BETWEEN 0 AND 3", name="ck_task_priority"),
        sa.CheckConstraint("requires_review IN (0,1)", name="ck_task_requires_review"),
        sa.ForeignKeyConstraint(["claimed_by"], ["actor.id"]),
        sa.ForeignKeyConstraint(["milestone_id"], ["milestone.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
    )
    with op.batch_alter_table("task", schema=None) as batch_op:
        batch_op.create_index("ix_task_milestone", ["milestone_id", "status"], unique=False)
        batch_op.create_index("ix_task_ready", ["status", "priority", "created_at"], unique=False)

    op.create_table(
        "task_dependency",
        sa.Column("task_id", sa.String(), nullable=False),
        sa.Column("depends_on_task_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.CheckConstraint("task_id <> depends_on_task_id", name="ck_dependency_not_self"),
        sa.ForeignKeyConstraint(["depends_on_task_id"], ["task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("task_id", "depends_on_task_id"),
    )
    with op.batch_alter_table("task_dependency", schema=None) as batch_op:
        batch_op.create_index("ix_dep_blocker", ["depends_on_task_id"], unique=False)

    op.create_table(
        "note",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("superseded_by", sa.String(), nullable=True),
        sa.Column("task_id", sa.String(), nullable=True),
        sa.Column("tags", JSONList(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('decision','architecture','constraint','convention','gotcha')",
            name="ck_note_kind",
        ),
        sa.CheckConstraint(
            "status IN ('proposed','accepted','rejected','superseded')",
            name="ck_note_status",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["actor.id"]),
        sa.ForeignKeyConstraint(["superseded_by"], ["note.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "handoff",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("task_id", sa.String(), nullable=False),
        sa.Column("actor_id", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("files_touched", JSONList(), nullable=False),
        sa.Column("what_failed", sa.Text(), nullable=True),
        sa.Column("next_step", sa.Text(), nullable=True),
        sa.Column("commit_sha", sa.String(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.CheckConstraint(
            "reason IN ('session_end','blocked','review_submitted',"
            "'changes_requested','abandoned')",
            name="ck_handoff_reason",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["actor.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("handoff", schema=None) as batch_op:
        batch_op.create_index("ix_handoff_task", ["task_id", "created_at"], unique=False)

    op.create_table(
        "event",
        sa.Column("seq", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("entity_type", sa.String(), nullable=False),
        sa.Column("entity_id", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("actor_id", sa.String(), nullable=True),
        sa.Column("task_id", sa.String(), nullable=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["actor.id"]),
        sa.PrimaryKeyConstraint("seq"),
        sqlite_autoincrement=True,
    )
    with op.batch_alter_table("event", schema=None) as batch_op:
        batch_op.create_index("ix_event_entity", ["entity_type", "entity_id", "seq"], unique=False)
        batch_op.create_index("ix_event_task", ["task_id", "seq"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("event", schema=None) as batch_op:
        batch_op.drop_index("ix_event_task")
        batch_op.drop_index("ix_event_entity")
    op.drop_table("event")

    with op.batch_alter_table("handoff", schema=None) as batch_op:
        batch_op.drop_index("ix_handoff_task")
    op.drop_table("handoff")

    op.drop_table("note")

    with op.batch_alter_table("task_dependency", schema=None) as batch_op:
        batch_op.drop_index("ix_dep_blocker")
    op.drop_table("task_dependency")

    with op.batch_alter_table("task", schema=None) as batch_op:
        batch_op.drop_index("ix_task_ready")
        batch_op.drop_index("ix_task_milestone")
    op.drop_table("task")

    op.drop_table("project")
    op.drop_table("milestone")
    op.drop_table("actor")
