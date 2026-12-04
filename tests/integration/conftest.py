"""Fixtures for tests that need a real project directory or database."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine

from loom.core.service import LoomService
from loom.db.engine import create_engine_for


@pytest.fixture
def project_root(tmp_path: Path) -> Path:
    """An empty directory standing in for the root of a user's repo."""
    root = tmp_path / "repo"
    root.mkdir()
    return root


@pytest.fixture
def loom_project(project_root: Path) -> Path:
    """A directory that has been `loom init`-ed, minus the database file.

    Only the marker directory exists. That is deliberate: project *discovery*
    hangs off the `.loom/` directory, while the database file is created by
    the engine on first use. Tests that care about the DB write their own.
    """
    (project_root / ".loom").mkdir()
    return project_root


@pytest.fixture
def db_engine(tmp_path: Path) -> Iterator[Engine]:
    """A migrated, empty SQLite database in a temp directory."""
    engine = create_engine_for(tmp_path / "loom.db")
    yield engine
    engine.dispose()


@pytest.fixture
def service(db_engine: Engine) -> LoomService:
    """A service whose database exists, is migrated, and has a local actor."""
    svc = LoomService(db_engine)
    svc.initialize(name="test-project")
    return svc
