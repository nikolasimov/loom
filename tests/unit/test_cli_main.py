"""Tests for the P0 entry point: loom --version, loom help, and exit codes."""

from __future__ import annotations

import subprocess
import sys

import pytest
from typer.testing import CliRunner

import loom
from loom.cli.main import app

runner = CliRunner()


def test_version_prints_package_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == f"loom {loom.__version__}"


def test_version_short_flag() -> None:
    result = runner.invoke(app, ["-V"])

    assert result.exit_code == 0
    assert result.stdout.strip() == f"loom {loom.__version__}"


def test_version_is_not_hardcoded() -> None:
    """The version must come from package metadata, not a literal in the CLI."""
    assert loom.__version__
    assert loom.__version__ in runner.invoke(app, ["--version"]).stdout


def test_no_args_prints_help_and_exits_zero() -> None:
    """Bare `loom` is a help request, not a usage error.

    Typer's no_args_is_help raises NoArgsIsHelpError which exits 2. That would
    make `loom` look like a failure to any shell script, so the callback prints
    help instead and exits 0.
    """
    result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert "Usage" in result.stdout


def test_help_command_prints_root_help() -> None:
    result = runner.invoke(app, ["help"])

    assert result.exit_code == 0
    assert "Usage" in result.stdout
    assert "help" in result.stdout


def test_help_for_a_command() -> None:
    result = runner.invoke(app, ["help", "help"])

    assert result.exit_code == 0
    assert "Usage" in result.stdout


def test_help_for_unknown_command_fails() -> None:
    result = runner.invoke(app, ["help", "nope"])

    assert result.exit_code != 0


def test_unknown_command_fails() -> None:
    result = runner.invoke(app, ["nope"])

    assert result.exit_code != 0


def test_module_entry_point_runs() -> None:
    """`python -m loom.cli.main --version` exercises the console script path."""
    proc = subprocess.run(
        [sys.executable, "-m", "loom.cli.main", "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == f"loom {loom.__version__}"


@pytest.mark.parametrize("argv", [["--help"], ["help"]])
def test_help_mentions_purpose(argv: list[str]) -> None:
    result = runner.invoke(app, argv)

    assert result.exit_code == 0
    assert "task graph" in result.stdout
