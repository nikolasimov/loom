"""Resolve which Loom project a command runs inside, and how to configure it.

Layering, strongest source first: explicit call arguments > environment >
``.loom/config.toml`` > built-in defaults. Anything that needs a DB path goes
through this module rather than duplicating the walk-up logic.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic_settings import BaseSettings

from loom.core.errors import LoomError, ProjectNotFound

__all__ = [
    "LoomError",
    "LoomProject",
    "ProjectNotFound",
    "Settings",
    "find_project",
    "load_settings",
]


class Settings(BaseSettings):
    """Project settings.

    Values come from ``.loom/config.toml`` (``name``, ``[db] path``), the
    environment (``LOOM_NAME``, ``LOOM_DB``), or explicit overrides. Nothing
    is read from the ambient process environment unless it is passed in, so
    tests are not affected by a stray ``LOOM_DB``.
    """

    name: str | None = None
    db_path: str | None = None


@dataclass(frozen=True)
class LoomProject:
    """One project: its root directory, config file, and default DB path."""

    root: Path
    config_path: Path
    db_path: Path

    def resolve_db_path(self, settings: Settings) -> Path:
        """The absolute DB path the engine should open.

        ``settings.db_path`` wins when set; a relative value is interpreted
        against the project root, never the process cwd.
        """
        if settings.db_path is None:
            return self.db_path
        configured = Path(settings.db_path)
        return configured if configured.is_absolute() else self.root / configured


def find_project(start: Path | None = None) -> LoomProject:
    """Walk up from ``start`` (or the cwd) to the nearest ``.loom/`` directory.

    Raises:
        ProjectNotFound: when no ``.loom/`` is found, up to the filesystem root.
    """
    start_path = Path.cwd() if start is None else start
    current = start_path.resolve()

    while True:
        if (current / ".loom").is_dir():
            return LoomProject(
                root=current,
                config_path=current / ".loom" / "config.toml",
                db_path=current / ".loom" / "loom.db",
            )
        if current.parent == current:
            raise ProjectNotFound(
                f"No Loom project found starting from {start_path}",
                hint="Run `loom init` in the repository root to create one.",
            )
        current = current.parent


def _read_config(project: LoomProject) -> dict[str, object]:
    """Read ``.loom/config.toml``, flattening ``[db] path`` onto ``db_path``.

    A missing file is not an error: a project with no config uses defaults.
    """
    if not project.config_path.is_file():
        return {}

    with project.config_path.open("rb") as handle:
        raw = tomllib.load(handle)

    flat: dict[str, object] = {}
    if "name" in raw:
        flat["name"] = raw["name"]
    db_section = raw.get("db")
    if isinstance(db_section, dict) and "path" in db_section:
        flat["db_path"] = db_section["path"]
    return flat


def load_settings(
    project: LoomProject,
    *,
    env: Mapping[str, str] | None = None,
    overrides: Mapping[str, object] | None = None,
) -> Settings:
    """Merge config sources into a :class:`Settings`.

    Precedence, strongest first: ``overrides`` > ``env`` > ``config.toml``.

    ``env`` is the *whole* environment for this call, not a patch on
    ``os.environ``. Passing it explicitly keeps tests hermetic.
    """
    merged: dict[str, object] = _read_config(project)

    environment = {} if env is None else env
    if "LOOM_NAME" in environment:
        merged["name"] = environment["LOOM_NAME"]
    if "LOOM_DB" in environment:
        merged["db_path"] = environment["LOOM_DB"]

    if overrides is not None:
        merged.update(overrides)

    # One narrow ignore: mypy cannot see a dict unpacking land on keyword args.
    return Settings(**merged)  # type: ignore[arg-type]
