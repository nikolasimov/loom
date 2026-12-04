"""Shared helpers for CLI commands: project resolution, service construction,
and uniform error presentation.

Interfaces are thin (PLAN.md design principle 3): everything here either finds
a project or prints an error. No business rules.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import typer
from rich.console import Console

from loom.config import LoomProject, find_project, load_settings
from loom.core.errors import LoomError, exit_code_for
from loom.core.service import LoomService
from loom.db.engine import create_engine_for

__all__ = ["console", "open_service", "require_project", "run_action"]

console = Console()


def require_project(start: Path | None = None) -> LoomProject:
    """Find the enclosing project or exit 3 (D-02, PLAN.md section 8)."""
    try:
        return find_project(start)
    except LoomError as error:
        print_error(error)
        raise typer.Exit(exit_code_for(error)) from error


def open_service(project: LoomProject) -> LoomService:
    """Build a service bound to the project's database.

    The engine lazily creates and migrates the file, so a command in a fresh
    checkout works without a separate migration step (decision recorded in
    :mod:`loom.db.migrate`).
    """
    settings = load_settings(project)
    engine = create_engine_for(project.resolve_db_path(settings))
    return LoomService(engine)


def print_error(error: LoomError) -> None:
    console.print(f"[bold red]error:[/bold red] {error}")
    if error.hint:
        console.print(f"[dim]{error.hint}[/dim]")


def run_action(action: Callable[[LoomService], object]) -> object:
    """Run ``action`` with a service, mapping LoomError to the documented exit code.

    A plain function rather than a decorator: Typer reflects on decorated
    signatures, and ``functools.wraps`` wrappers confuse its argument parsing.
    """
    project = require_project()
    service = open_service(project)
    try:
        return action(service)
    except LoomError as error:
        print_error(error)
        raise typer.Exit(exit_code_for(error)) from error
