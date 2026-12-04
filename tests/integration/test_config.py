"""Spec for slice P1a: finding the Loom project that a command runs inside.

These tests define the contract. They are meant to be read top to bottom; each
one explains the behavior it pins down in its docstring.

The shape being tested, all in ``loom.config``:

    class LoomError(Exception):
        code: str
        hint: str

    class ProjectNotFound(LoomError): ...

    class Settings(BaseSettings):
        name: str | None = None
        db_path: str | None = None

    class LoomProject:
        root: Path             # the directory containing .loom/
        config_path: Path      # .loom/config.toml
        db_path: Path          # where the SQLite file lives
        settings: Settings

    find_project(start: Path | None = None) -> LoomProject
    load_settings(project: LoomProject) -> Settings
"""

from __future__ import annotations

from pathlib import Path

import pytest

from loom.config import ProjectNotFound, find_project, load_settings

# --- discovery -------------------------------------------------------------


def test_project_dir_is_the_one_containing_dot_loom(loom_project: Path) -> None:
    project = find_project(loom_project)

    assert project.root == loom_project
    assert project.config_path == loom_project / ".loom" / "config.toml"
    assert project.db_path == loom_project / ".loom" / "loom.db"


def test_table_stakes_are_absolute(loom_project: Path) -> None:
    """A relative cwd must not leak into stored paths.

    Every later slice writes or reads a DB path; a relative one would silently
    depend on where the process happened to start.
    """
    project = find_project(loom_project)

    assert project.root.is_absolute()
    assert project.db_path.is_absolute()


def test_discovery_walks_up_to_the_project(loom_project: Path) -> None:
    """Commands run from a subdirectory must find the project root.

    `start` stands in for the current working directory so the test does not
    have to chdir.
    """
    deep = loom_project / "src" / "loom" / "cli"
    deep.mkdir(parents=True)

    project = find_project(deep)

    assert project.root == loom_project


def test_start_defaults_to_the_current_working_directory(
    loom_project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(loom_project)

    assert find_project().root == loom_project


def test_non_project_raises_readable_error(project_root: Path) -> None:
    """D-02: outside a project, tell the user exactly what to run.

    The hint matters: agents read `hint` literally and act on it.

    The directory must be a *sibling* of a project, not a child: a child of a
    project is still inside it, and walking up finds the parent's `.loom/`,
    which is the behavior other tests rely on.
    """
    outside = project_root.parent / "not-a-loom-repo"
    outside.mkdir()

    with pytest.raises(ProjectNotFound) as excinfo:
        find_project(outside)

    assert excinfo.value.code
    assert "loom init" in excinfo.value.hint


def test_non_project_is_not_found_errno_style() -> None:
    """ProjectNotFound is a LoomError, not a bare Exception.

    Every layer above (CLI, API, MCP) maps LoomError to an exit code or an
    HTTP problem document. One base class keeps that mapping in one place.
    """
    from loom.config import LoomError

    assert issubclass(ProjectNotFound, LoomError)


# --- settings --------------------------------------------------------------


def test_settings_defaults_when_no_config_file(loom_project: Path) -> None:
    project = find_project(loom_project)

    settings = load_settings(project)

    assert settings.name is None
    assert settings.db_path is None


def test_settings_read_from_config_toml(loom_project: Path) -> None:
    (loom_project / ".loom" / "config.toml").write_text(
        'name = "auth-service"\n\n[db]\npath = ".loom/loom.db"\n',
        encoding="utf-8",
    )

    settings = load_settings(find_project(loom_project))

    assert settings.name == "auth-service"
    assert settings.db_path == ".loom/loom.db"


def test_db_path_can_be_overridden_per_machine(loom_project: Path) -> None:
    """A developer may point the DB elsewhere (scratch copy, tmpfs) without
    committing a config change: env beats file."""
    (loom_project / ".loom" / "config.toml").write_text(
        'name = "auth-service"\n\n[db]\npath = ".loom/loom.db"\n',
        encoding="utf-8",
    )

    settings = load_settings(
        find_project(loom_project),
        env={"LOOM_DB": "/tmp/scratch-loom.db"},
    )

    assert settings.db_path == "/tmp/scratch-loom.db"


def test_explicit_overrides_beat_env(loom_project: Path) -> None:
    """Order, strongest first: explicit kwargs > env > config.toml.

    This is the order in PLAN.md section 12 ("flags > env > .loom/config.toml").
    """
    (loom_project / ".loom" / "config.toml").write_text(
        '[db]\npath = ".loom/loom.db"\n',
        encoding="utf-8",
    )

    settings = load_settings(
        find_project(loom_project),
        env={"LOOM_DB": "/tmp/scratch-loom.db"},
        overrides={"db_path": "/tmp/explicit.db"},
    )

    assert settings.db_path == "/tmp/explicit.db"


def test_relative_db_override_resolves_against_project_root(loom_project: Path) -> None:
    """`db_path` is documented as relative to the project root, so the
    absolute path is what the engine actually opens."""
    settings = load_settings(find_project(loom_project), overrides={"db_path": "var/x.db"})

    project = find_project(loom_project)

    assert project.resolve_db_path(settings) == loom_project / "var" / "x.db"


def test_absolute_db_override_is_used_as_is(loom_project: Path) -> None:
    project = find_project(loom_project)

    settings = load_settings(project, overrides={"db_path": "/var/lib/loom.db"})

    assert project.resolve_db_path(settings) == Path("/var/lib/loom.db")
