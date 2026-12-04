"""`loom init` — create `.loom/`, config, the AGENTS.md block, and the schema.

Deliberately idempotent: re-running updates the managed block and leaves the
database untouched. `--force` is only needed to overwrite a config file whose
`schema_version` predates this build (there is nothing to migrate yet).
"""

from __future__ import annotations

from pathlib import Path

import typer

from loom.cli.deps import console, print_error
from loom.config import find_project, load_settings
from loom.core.agents_md import write_managed_block
from loom.core.errors import LoomError, exit_code_for
from loom.core.service import LoomService
from loom.db.engine import create_engine_for

__all__ = ["init_command"]

CONFIG_TEMPLATE = """\
# Loom project configuration (D-02: one project per directory).
# `loom` resolves this file from the nearest parent containing `.loom/`.
# Precedence: CLI flags > LOOM_* environment variables > this file.

name = "{name}"

[db]
# Relative to the project root. The file is gitignored (D-03); durability
# comes from `loom export --format jsonl`, which is committed.
path = ".loom/loom.db"
"""


def init_command(
    name: str | None = typer.Option(
        None, "--name", "-n", help="Project name shown in briefs and exports."
    ),
    force: bool = typer.Option(
        False, "--force", help="Rewrite .loom/config.toml even if it already exists."
    ),
) -> None:
    """Initialize a Loom project in the current directory."""
    root = Path.cwd()
    loom_dir = root / ".loom"

    try:
        loom_dir.mkdir(parents=True, exist_ok=True)
        project_name = name or root.name or "loom"
        config_path = loom_dir / "config.toml"

        created_config = False
        if force or not config_path.exists():
            config_path.write_text(CONFIG_TEMPLATE.format(name=project_name), encoding="utf-8")
            created_config = True

        project = find_project(root)
        settings = load_settings(project)
        engine = create_engine_for(project.resolve_db_path(settings))
        service = LoomService(engine)
        service.initialize(name=project_name)

        agents_changed = write_managed_block(root / "AGENTS.md")

        console.print(f"[green]initialized[/green] {project_name} at {root}")
        console.print(f"  database  {project.resolve_db_path(settings)}")
        if created_config:
            console.print(f"  config    {config_path}")
        if agents_changed:
            console.print(f"  agents    {root / 'AGENTS.md'} (managed block written)")
        console.print('\nNext: [bold]loom task add[/bold] "Your first task" --milestone AUTH')
    except LoomError as error:
        print_error(error)
        raise typer.Exit(exit_code_for(error)) from error
