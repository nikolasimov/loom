from __future__ import annotations

import typer

from loom import __version__

app = typer.Typer(
    name="loom",
    help="Local-first task graph and project memory shared by humans and AI coding agents.",
    # Handled in the callback instead. Typer's no_args_is_help raises
    # NoArgsIsHelpError, which exits 2, and scripts read nonzero as failure.
    no_args_is_help=False,
    add_completion=False,
)


def _version_callback(*, value: bool) -> None:
    if value:
        typer.echo(f"loom {__version__}")
        raise typer.Exit()


def _show_help(ctx: typer.Context) -> None:
    typer.echo(ctx.find_root().get_help())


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
        _show_help(ctx)


@app.command("help")
def help_command(
    ctx: typer.Context,
    command: str | None = typer.Argument(None, help="Show help for one command."),
) -> None:
    """Show help for loom or for a single command."""
    parent = ctx.find_root()
    if command is None:
        _show_help(ctx)
        return
    # The root's command is a click.Group by construction, but Context types it
    # as the base Command; get_command exists only on Group.
    group = parent.command
    get_command = getattr(group, "get_command", None)
    target = get_command(parent, command) if get_command is not None else None
    if target is None:
        raise typer.BadParameter(
            f"No such command: {command!r}. Run 'loom help' to list commands.",
            param_hint="COMMAND",
        )
    typer.echo(target.get_help(parent))


if __name__ == "__main__":
    app()
