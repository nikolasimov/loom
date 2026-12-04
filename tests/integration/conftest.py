"""Fixtures for tests that need a real project directory on disk."""

from __future__ import annotations

from pathlib import Path

import pytest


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
