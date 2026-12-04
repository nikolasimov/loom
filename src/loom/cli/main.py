from __future__ import annotations

import typer

from loom import __version__
from loom.cli.commands.init import init_command
from loom.cli.commands.task import task_app

app = typer.Typer(
    name="loom",
    help="Local-first task graph and project memory shared by humans and AI coding agents.",
    # Handled in the callback instead. Typer's no_args_is_help raises
    # NoArgsIsHelpError, which exits 2, and scripts read nonzero as failure.
    no_args_is_help=False,
    add_completion=False,
)

app.add_typer(task_app, name="task")
app.command("init")(init_command)


def _version_callback(*, value: bool) -> None:
    if value:
        typer.echo(f"loom {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show the installed Loom version and exit.",
        is_eager=True,
        callback=_version_callback,
    ),
) -> None:
    """Root command. With no sub-command, prints help and exits 0."""
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


if __name__ == "__main__":
    app()
