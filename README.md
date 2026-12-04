# Loom

**A local-first, structured task graph and project memory that a human and AI coding agents operate through the same backend** — CLI for the human, HTTP/MCP for the agents.

> Status: **P0 done.** The project installs, the `loom` command runs, and the
> quality gate passes. No product functionality yet; P1 adds the database,
> models and task commands. See [PLAN.md](PLAN.md) for the full build plan.

---

## What Loom is

Loom is a small local service that owns the *coordination state* of a project:

- tasks with status, priority, dependencies, and an optional human review gate;
- architecture/decision notes that survive sessions;
- atomic task claiming with leases, so two agents never work the same thing;
- structured handoffs (files touched, what failed, next step) when a session ends;
- one append-only activity log so any session can ask *"what changed since I left?"*

Three interfaces over **one service layer**: a REST API, a Typer CLI, an MCP server, plus a browser UI.

## Design principles

1. **The database is the only source of truth.** Markdown exports are views, never the canonical store.
2. **Every mutation is auditable.** One append-only `event` row per change, written in the same transaction.
3. **Interfaces are thin.** CLI, web, MCP, and REST all call the same `LoomService`.
4. **Agent output is budgeted.** Every agent-facing response has a token target and a test asserting its size.
5. **The server never trusts the agent.** State transitions, dependencies, review rights, and claims are enforced server-side.
6. **Local-first by default.** Bind `127.0.0.1`, SQLite file in the repo, no cloud, no accounts.
7. **Boring technology.** SQLite + SQLAlchemy 2, FastAPI, Pydantic v2, Typer, Jinja/HTMX.

## Status

| Phase | Scope | State |
|---|---|---|
| P0 | Foundation: project layout, tooling, ADRs | done |
| P1 | Core & DB: engine, models, migrations, state machine, ready query | next |
| P2 | Claims, handoffs, reviews | not started |
| P3 | HTTP API | not started |
| P4 | CLI | not started |
| P5 | MCP server | not started |
| P6 | Web UI | not started |
| P7 | Hardening & release | not started |

The MVP cut line is **P0–P5**. Full roadmap, acceptance scenario, data model, and API surface: [PLAN.md](PLAN.md).

## Repository layout

```text
loom/
├── pyproject.toml              # uv/hatchling, extras: [server] [mcp] [dev]
├── uv.lock                     # committed lockfile
├── README.md
├── AGENTS.md                   # managed block written by `loom init`
├── PLAN.md
├── scripts/
│   ├── setup.sh                # one-command dev setup
│   └── check.sh                # local quality gate
├── src/loom/
│   ├── __init__.py             # package metadata, __version__
│   └── cli/
│       ├── __init__.py
│       └── main.py             # Typer application
├── tests/
│   ├── __init__.py
│   └── unit/
│       └── test_cli_main.py
└── docs/                       # ADRs, agent protocol
```

Directories are created by the phase that needs them, not ahead of time. The
target layout for later phases is in [PLAN.md section 12](PLAN.md); `config.py`, `db/`,
`core/`, `api/`, `mcp/`, and `web/` arrive with P1 through P6.

## Getting started

P0 ships on tooling only: the `loom` command exists and reports its version, and
the quality gate is wired up. Task, note, and serve commands arrive in later
phases.

### Setup

One command sets up everything (creates `.venv`, installs dependencies, links
`bin/loom`, installs the git hook):

```sh
./scripts/setup.sh
```

Then make the command available in your shell:

```sh
export PATH="$PWD/bin:$PATH"     # add to your shell rc to make it permanent
loom --version
```

You do not need `uv` to run `loom`; setup only uses it to install dependencies.
From the repo root, `./bin/loom` works without touching PATH.

### Commands available today

```sh
loom                # list commands
loom --help         # same output
loom <command> --help   # flags for one command
loom --version      # print the version
```

### Quality gate

```sh
./scripts/check.sh          # ruff check, ruff format --check, mypy, pytest
./scripts/check.sh --fix    # apply ruff fixes first
```

The same checks run on every commit through the pre-commit hook installed by
setup. CI is intentionally not configured yet.

## Confirmed decisions

The authoritative list is [PLAN.md section 0](PLAN.md). Short version:

- **Loom**, one project per directory (`.loom/` in each repo).
- `loom.db` is gitignored; a committed JSONL export (`loom export --format jsonl`) provides durable history.
- **MCP is in v1** — it is how agents use Loom.
- **CLI first**; HTTP API next (MCP runs on it); web client last, stack undecided.
- **Localhost only** — `127.0.0.1`, no remote access.

## Documents

- [PLAN.md](PLAN.md) — architecture, data model, API, roadmap, risks
- [docs/agent-protocol.md](docs/agent-protocol.md) — the workflow agents follow
- [docs/adr/](docs/adr/) — architecture decision records

## License

MIT.
