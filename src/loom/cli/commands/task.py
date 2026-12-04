"""`loom task` — add, list, show, edit.

The human's daily driver and the reference implementation of the workflow.
Output is human-first; every listing command also has ``--json`` for scripts
and agents (PLAN.md section 8).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from loom.cli.deps import console, run_action
from loom.core.service import LoomService, TaskDetail, TaskSummary

__all__ = ["task_app"]

task_app = typer.Typer(
    name="task",
    help="Create, inspect and edit tasks.",
    no_args_is_help=True,
    add_completion=False,
)

_PRIORITY_LABELS = {0: "P0", 1: "P1", 2: "P2", 3: "P3"}


def _summary_dict(task: TaskSummary) -> dict[str, object]:
    return {
        "key": task.key,
        "title": task.title,
        "status": task.status,
        "priority": task.priority,
        "requires_review": task.requires_review,
        "milestone": task.milestone,
        "tags": list(task.tags),
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }


def _detail_dict(task: TaskDetail) -> dict[str, object]:
    data = _summary_dict(task)
    data.update(
        {
            "id": task.id,
            "description": task.description,
            "version": task.version,
            "blocked_by": list(task.blocked_by),
            "blocks": list(task.blocks),
        }
    )
    return data


@task_app.command("add")
def add(
    title: Annotated[str, typer.Argument(help="One-line task title.")],
    milestone: Annotated[
        str, typer.Option("--milestone", "-m", help="Milestone key, e.g. AUTH.")
    ] = "GEN",
    priority: Annotated[
        int, typer.Option("--priority", "-p", min=0, max=3, help="0 (urgent) to 3.")
    ] = 2,
    needs_review: Annotated[
        bool, typer.Option("--needs-review", help="Require a human review before done.")
    ] = False,
    description: Annotated[
        str | None, typer.Option("--description", "-d", help="Longer body text.")
    ] = None,
    description_file: Annotated[
        Path | None,
        typer.Option("--description-file", help="Read the body from a file."),
    ] = None,
    tag: Annotated[
        list[str] | None,
        typer.Option("--tag", "-t", help="Tag; repeat for more than one."),
    ] = None,
    depends_on: Annotated[
        list[str] | None,
        typer.Option("--depends-on", help="Blocking task key; repeatable."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Create a task."""
    if description_file is not None:
        if description is not None:
            raise typer.BadParameter("Use either --description or --description-file.")
        description = description_file.read_text(encoding="utf-8")

    def action(service: LoomService) -> TaskDetail:
        return service.create_task(
            title,
            milestone=milestone,
            priority=priority,
            requires_review=needs_review,
            description=description or "",
            tags=tuple(tag or ()),
            depends_on=tuple(depends_on or ()),
        )

    task = run_action(action)
    assert isinstance(task, TaskDetail)
    if as_json:
        console.print_json(json.dumps(_detail_dict(task)))
        return
    console.print(f"[green]created[/green] [bold]{task.key}[/bold] {task.title}")
    label = _PRIORITY_LABELS.get(task.priority, str(task.priority))
    console.print(f"  status {task.status}   priority {label}")
    if task.milestone:
        console.print(f"  milestone {task.milestone}")
    if task.tags:
        console.print(f"  tags {', '.join(task.tags)}")


@task_app.command("list")
def list_tasks(
    ready: Annotated[
        bool, typer.Option("--ready", help="Only tasks that can be started now.")
    ] = False,
    status: Annotated[str | None, typer.Option("--status", "-s", help="Filter by status.")] = None,
    milestone: Annotated[
        str | None, typer.Option("--milestone", "-m", help="Filter by milestone key.")
    ] = None,
    all_tasks: Annotated[
        bool, typer.Option("--all", "-a", help="Include cancelled tasks.")
    ] = False,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Maximum rows.")] = 50,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """List tasks in priority order (ready tasks first)."""

    def action(service: LoomService) -> list[TaskSummary]:
        return service.list_tasks(
            ready=ready,
            status=status,
            milestone=milestone,
            include_cancelled=all_tasks,
            limit=limit,
        )

    tasks = run_action(action)
    assert isinstance(tasks, list)

    if as_json:
        console.print_json(json.dumps([_summary_dict(task) for task in tasks]))
        return

    if not tasks:
        console.print("[dim]No tasks match.[/dim]")
        return

    table = Table(show_header=True, header_style="bold", box=None)
    table.add_column("KEY", style="bold")
    table.add_column("PRI")
    table.add_column("STATUS")
    table.add_column("TITLE")
    table.add_column("MILESTONE", style="dim")
    for task in tasks:
        table.add_row(
            task.key,
            _PRIORITY_LABELS.get(task.priority, str(task.priority)),
            task.status,
            task.title if not task.requires_review else f"{task.title} [yellow](review)[/yellow]",
            task.milestone or "-",
        )
    console.print(table)


@task_app.command("show")
def show(
    key: Annotated[str, typer.Argument(help="Task key, e.g. AUTH-3.")],
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Show one task with its dependency edges."""

    def action(service: LoomService) -> TaskDetail:
        return service.get_task(key)

    task = run_action(action)
    assert isinstance(task, TaskDetail)

    if as_json:
        console.print_json(json.dumps(_detail_dict(task)))
        return

    console.print(f"[bold]{task.key}[/bold]  {task.title}")
    console.print(f"  status      {task.status}")
    console.print(f"  priority    {_PRIORITY_LABELS.get(task.priority, task.priority)}")
    console.print(f"  milestone   {task.milestone or '-'}")
    console.print(f"  review      {'yes' if task.requires_review else 'no'}")
    console.print(f"  version     {task.version}")
    console.print(f"  created     {task.created_at}")
    if task.tags:
        console.print(f"  tags        {', '.join(task.tags)}")
    if task.description:
        console.print(f"\n{task.description}")
    if task.blocked_by:
        console.print(f"\n[bold]blocked by[/bold] {', '.join(task.blocked_by)}")
    if task.blocks:
        console.print(f"[bold]blocks[/bold]     {', '.join(task.blocks)}")


@task_app.command("edit")
def edit(
    key: Annotated[str, typer.Argument(help="Task key, e.g. AUTH-3.")],
    title: Annotated[str | None, typer.Option("--title", help="New title.")] = None,
    description: Annotated[
        str | None, typer.Option("--description", "-d", help="New body text.")
    ] = None,
    priority: Annotated[
        int | None, typer.Option("--priority", "-p", min=0, max=3, help="New priority.")
    ] = None,
    needs_review: Annotated[
        bool | None,
        typer.Option("--needs-review/--no-needs-review", help="Change the review gate."),
    ] = None,
    tag: Annotated[
        list[str] | None,
        typer.Option("--tag", "-t", help="Replace tags; repeatable."),
    ] = None,
    status: Annotated[
        str | None,
        typer.Option("--status", help="New status (validated by the state machine)."),
    ] = None,
    depends_on: Annotated[
        list[str] | None,
        typer.Option("--depends-on", help="Add a blocking task key; repeatable."),
    ] = None,
    version: Annotated[
        int | None,
        typer.Option("--version", help="Expected current version (optimistic locking)."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Edit task fields."""

    def action(service: LoomService) -> TaskDetail:
        updated = service.edit_task(
            key,
            title=title,
            description=description,
            priority=priority,
            requires_review=needs_review,
            tags=tag,
            status=status,
            expected_version=version,
        )
        for blocker in depends_on or ():
            updated = service.add_dependency(key, blocker)
        return updated

    task = run_action(action)
    assert isinstance(task, TaskDetail)
    if as_json:
        console.print_json(json.dumps(_detail_dict(task)))
        return
    console.print(f"[green]updated[/green] [bold]{task.key}[/bold] (version {task.version})")
