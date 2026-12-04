"""CLI acceptance tests: the human loop from PLAN.md section 8.

These drive the real Typer app with a real temp project, so they cover the
wiring as well as the exit codes agents depend on.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from loom.cli.main import app

runner = CliRunner()

EXIT_OK = 0
EXIT_NOT_READY = 3
EXIT_INVALID = 6


def invoke(*args: str) -> object:
    return runner.invoke(app, list(args))


def test_init_creates_project_files(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project_root)

    result = invoke("init", "--name", "auth-service")

    assert result.exit_code == EXIT_OK, result.stdout
    assert (project_root / ".loom" / "loom.db").is_file()
    config = (project_root / ".loom" / "config.toml").read_text()
    assert 'name = "auth-service"' in config
    agents = (project_root / "AGENTS.md").read_text()
    assert "loom:begin" in agents
    assert "loom task claim" in agents


def test_init_is_idempotent(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project_root)
    invoke("init")
    agents_first = (project_root / "AGENTS.md").read_text()

    result = invoke("init")

    assert result.exit_code == EXIT_OK
    assert (project_root / "AGENTS.md").read_text() == agents_first
    assert agents_first.count("loom:begin") == 1


def test_init_preserves_user_agents_md_content(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(project_root)
    (project_root / "AGENTS.md").write_text("# My notes\n\nKeep me.\n")

    invoke("init")

    content = (project_root / "AGENTS.md").read_text()
    assert content.startswith("# My notes")
    assert "Keep me." in content
    assert "loom:begin" in content


def test_outside_a_project_exits_three(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = project_root.parent / "elsewhere"
    outside.mkdir()
    monkeypatch.chdir(outside)

    result = invoke("task", "list")

    assert result.exit_code == EXIT_NOT_READY
    assert "loom init" in result.stdout


@pytest.fixture
def project(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(project_root)
    result = invoke("init", "--name", "t")
    assert result.exit_code == EXIT_OK, result.stdout
    return project_root


def test_task_add_prints_key(project: Path) -> None:
    result = invoke("task", "add", "Fix login", "--milestone", "AUTH")

    assert result.exit_code == EXIT_OK, result.stdout
    assert "AUTH-1" in result.stdout


def test_task_add_json_is_parseable(project: Path) -> None:
    result = invoke("task", "add", "Fix login", "--milestone", "AUTH", "--json")

    payload = json.loads(result.stdout)
    assert payload["key"] == "AUTH-1"
    assert payload["status"] == "todo"
    assert payload["milestone"] == "AUTH"


def test_task_add_with_description_file(project: Path) -> None:
    body = project / "desc.md"
    body.write_text("Long explanation.")

    result = invoke("task", "add", "x", "--description-file", str(body), "--json")

    assert json.loads(result.stdout)["description"] == "Long explanation."


def test_task_list_orders_by_priority(project: Path) -> None:
    invoke("task", "add", "low", "--milestone", "A", "--priority", "3")
    invoke("task", "add", "high", "--milestone", "A", "--priority", "0")

    result = invoke("task", "list", "--json")

    keys = [task["key"] for task in json.loads(result.stdout)]
    assert keys == ["A-2", "A-1"]


def test_task_list_ready_hides_blocked(project: Path) -> None:
    invoke("task", "add", "first", "--milestone", "A")
    invoke("task", "add", "second", "--milestone", "A", "--depends-on", "A-1")

    result = invoke("task", "list", "--ready", "--json")

    assert [task["key"] for task in json.loads(result.stdout)] == ["A-1"]


def test_task_show_includes_dependencies(project: Path) -> None:
    invoke("task", "add", "first", "--milestone", "A")
    invoke("task", "add", "second", "--milestone", "A", "--depends-on", "A-1")

    result = invoke("task", "show", "A-2", "--json")

    payload = json.loads(result.stdout)
    assert payload["blocked_by"] == ["A-1"]


def test_task_edit_changes_fields(project: Path) -> None:
    invoke("task", "add", "first", "--milestone", "A")

    result = invoke("task", "edit", "A-1", "--priority", "0", "--title", "renamed")

    assert result.exit_code == EXIT_OK, result.stdout
    payload = json.loads(invoke("task", "show", "A-1", "--json").stdout)
    assert payload["priority"] == 0
    assert payload["title"] == "renamed"
    assert payload["version"] == 2


def test_cycle_exits_six(project: Path) -> None:
    invoke("task", "add", "a", "--milestone", "A")
    invoke("task", "add", "b", "--milestone", "A", "--depends-on", "A-1")

    result = invoke("task", "edit", "A-1", "--depends-on", "A-2")

    assert result.exit_code == EXIT_INVALID
    assert "cycle" in result.stdout.lower()


def test_invalid_transition_exits_six(project: Path) -> None:
    invoke("task", "add", "a", "--milestone", "A")

    result = invoke("task", "edit", "A-1", "--status", "done")

    assert result.exit_code == EXIT_INVALID
    assert "not a legal transition" in result.stdout


def test_unknown_task_is_reported(project: Path) -> None:
    result = invoke("task", "show", "NOPE-9")

    assert result.exit_code != EXIT_OK
    assert "NOPE-9" in result.stdout


def test_review_gate_requires_the_review_state(project: Path) -> None:
    invoke("task", "add", "risky", "--milestone", "A", "--needs-review")
    invoke("task", "edit", "A-1", "--status", "in_progress")

    result = invoke("task", "edit", "A-1", "--status", "done")

    assert result.exit_code == EXIT_INVALID
    assert "requires review" in result.stdout
