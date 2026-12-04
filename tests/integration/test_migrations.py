"""Migrations: upgrade from empty, verify head, downgrade one step, upgrade again.

PLAN.md section 14 item 9. This is the test that stops "works on my database"
from becoming a release problem: it exercises the migration scripts, not just
``Base.metadata.create_all``.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect

from loom.db.engine import create_engine_for
from loom.db.migrate import HEAD, current_revision, downgrade_to, ensure_schema


def test_upgrade_from_empty_reaches_head(tmp_path: Path) -> None:
    engine = create_engine_for(tmp_path / "loom.db")
    try:
        assert current_revision(engine) is None

        ensure_schema(engine)

        assert current_revision(engine) == HEAD
    finally:
        engine.dispose()


def test_all_tables_exist_after_upgrade(tmp_path: Path) -> None:
    engine = create_engine_for(tmp_path / "loom.db")
    try:
        ensure_schema(engine)
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()

    expected = {
        "actor",
        "event",
        "handoff",
        "milestone",
        "note",
        "project",
        "task",
        "task_dependency",
        "alembic_version",
    }
    assert expected <= tables


def test_downgrade_removes_tables_and_upgrade_restores_them(tmp_path: Path) -> None:
    engine = create_engine_for(tmp_path / "loom.db")
    try:
        ensure_schema(engine)

        downgrade_to(engine, "base")
        assert current_revision(engine) is None
        assert "task" not in set(inspect(engine).get_table_names())

        ensure_schema(engine)
        assert current_revision(engine) == HEAD
        assert "task" in set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_ensure_schema_is_idempotent(tmp_path: Path) -> None:
    engine = create_engine_for(tmp_path / "loom.db")
    try:
        ensure_schema(engine)
        first = current_revision(engine)
        ensure_schema(engine)
        assert current_revision(engine) == first == HEAD
    finally:
        engine.dispose()


def test_check_constraints_reject_impossible_rows(tmp_path: Path) -> None:
    """The schema's CHECKs are the last line of defense (PLAN.md section 5)."""
    import pytest
    from sqlalchemy.exc import IntegrityError

    engine = create_engine_for(tmp_path / "loom.db")
    try:
        ensure_schema(engine)

        with pytest.raises(IntegrityError), engine.connect() as conn:
            conn.exec_driver_sql(
                "INSERT INTO task (id, key, title, description, status, priority, "
                "requires_review, tags, version, created_at, updated_at) "
                "VALUES ('x', 'A-1', 't', '', 'bogus', 2, 0, '[]', 1, 'now', 'now')"
            )

        with pytest.raises(IntegrityError), engine.connect() as conn:
            conn.exec_driver_sql(
                "INSERT INTO task (id, key, title, description, status, priority, "
                "requires_review, tags, version, created_at, updated_at) "
                "VALUES ('y', 'A-2', 't', '', 'todo', 9, 0, '[]', 1, 'now', 'now')"
            )
    finally:
        engine.dispose()


def test_head_constant_matches_the_newest_migration() -> None:
    """`HEAD` must be bumped whenever a migration is added.

    Without this, `ensure_schema` would consider an old database current and
    silently skip a migration that exists on disk.
    """
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from loom.db.migrate import MIGRATIONS_DIR

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))

    assert ScriptDirectory.from_config(config).get_current_head() == HEAD
