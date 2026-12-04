# Loom — Build Plan

**One-liner:** a local-first, structured task graph and project memory that a human and AI coding agents operate through the same backend — CLI for the human, HTTP/MCP for the agents.

**Status:** plan v1 · all key decisions confirmed (section 0) · P0 and P1 done · see section 15 for current phase.

> **Working from this plan:** Section 0 is the authoritative list of confirmed decisions. When a decision is confirmed, changed, or deferred, edit section 0 **in the same commit** as the work that depends on it — and wherever possible record the *why* as a decision note in Loom itself (`loom note add --kind decision …`) once the core is dogfooding. Section 18 holds open questions only; candidates live in section 18.1.

---

## 0. Confirmed decisions

Binding for v1. Each one is reflected elsewhere in this plan; if you change a decision, update every reference listed in its "Where enforced" column.

| # | Decision | Where enforced |
|---|---|---|
| **D-01 Naming** | The product is **Loom**. Package `loom`, CLI `loom`, MCP server name `loom`. | pyproject, entry point `loom.cli.main:app` |
| **D-02 Project scope** | **One project per directory.** Each repo has its own `.loom/` (config + DB); no multi-project database or dashboard in v1. Behavior outside any project: clear "not in a Loom project, run `loom init`" error (exit 3). | Location resolution (section 8), section 17 |
| **D-03 Storage model** | **`loom.db` is gitignored.** Durability comes from a **committed JSONL export** (`loom export --format jsonl`) that is read-only, stamped with generation time and a content hash. Loom never imports automatically; `loom import` is explicit and destructive-warn. | section 12 layout, `.gitignore`, `export`/`import` commands, section 16 |
| **D-04 MCP in v1** | MCP is **core scope, not an extra** — it is how agents use Loom. Any MCP/Core trade-off resolves in favor of MCP. **Planned order: after the CLI.** Context bundles (section 11), leases (section 6), and handoffs are load-bearing for MCP and land in P1–P2 for that reason. | section 10, section 15 |
| **D-05 Exposure** | **Localhost only.** Bind `127.0.0.1` always; no `--host` flag in v1. Team servers, remote access, per-user accounts are out of scope. | section 7, section 9, section 17 |
| **D-06 Interface order** | **CLI first, then MCP, then web.** Build order: Core → CLI → HTTP API (thin — MCP runs on it, so whoever needs it pulls it forward) → MCP → Web. The CLI is the human's interface and the fastest way to exercise the core. The web client is deliberately last and its stack is undecided (section 18.1). | section 15 roadmap |

### 0.1 Sequencing note (D-04 vs D-06)

MCP ships in v1 and it is the priority interface for agents — but the plan *orders* the CLI before it. That is not a contradiction: the HTTP API from P3 is the backend MCP needs, so MCP can be pulled forward to **directly after P3** (ahead of finishing the CLI) if you want agent sessions working as early as possible. Decision to make when we reach P3; default until then is the roadmap in section 15.

---

## 1. What we are building (and what "done" means)

Loom is a small local service that owns the *coordination state* of a project:

- tasks with status, priority, dependencies, and an optional human review gate;
- architecture/decision notes that survive sessions;
- atomic task claiming with leases, so two agents never work the same thing;
- structured handoffs (files touched, what failed, next step) when a session ends;
- one append-only activity log so any session can ask "what changed since I left?"

Three interfaces over **one service layer**: a REST API, a Typer CLI, an MCP server, plus a browser UI.

**v1 acceptance scenario (automated end-to-end test):**

1. Human runs `loom init`, creates milestone `AUTH` and tasks `AUTH-1..3` (schema → login → middleware), with `AUTH-2` depending on `AUTH-1`, and `AUTH-1` flagged `requires_review`.
2. Agent session 1 (MCP only, fresh process, no extra prompt) calls `get_project_brief`, sees only `AUTH-1` is ready, claims it, writes a file, submits for review with a handoff.
3. Human opens `loom status`, runs `loom review AUTH-1 --approve`. This flips `AUTH-2` to ready automatically.
4. Agent session 2 starts cold, calls `get_project_brief`, sees `AUTH-2` ready plus the decision note "auth tokens live in HttpOnly cookies", claims it and completes it. Nobody re-explains the codebase.
5. The board, event feed, and `loom log` all reflect the full trail; a concurrent-claim test proves exactly one writer wins.

That scenario is the definition of success for v1.

---

## 2. Design principles

1. **The database is the only source of truth.** Markdown exports are views, never the canonical store.
2. **Every mutation is auditable.** One append-only `event` row per change, written in the same transaction.
3. **Interfaces are thin.** CLI, web, MCP, and REST all call the same `LoomService`; no business logic in routers or commands.
4. **Agent output is budgeted.** Every agent-facing response has a token target and a test asserting its size.
5. **The server never trusts the agent.** State transitions, dependencies, review rights, and claims are enforced server-side; errors carry an actionable hint.
6. **Local-first by default.** Bind `127.0.0.1`, SQLite file in the repo, no cloud, no account system.
7. **Boring technology.** SQLite + SQLAlchemy 2, FastAPI, Pydantic v2, Typer, Jinja/HTMX. Nothing exotic in the critical path.

---

## 3. Domain model

### 3.1 Concepts

| Entity | Purpose | Key fields |
|---|---|---|
| `milestone` | Grouping / phase, gives tasks their key prefix (`AUTH-1`) | key, title, status |
| `task` | Unit of work | key, status, priority, requires_review, claimed_by, lease, version |
| `task_dependency` | Finish-to-start edge | task → depends_on |
| `note` | Decision / architecture / constraint / gotcha | kind, title, body, status, tags, superseded_by |
| `handoff` | End-of-session or blocker report | summary, files_touched, what_failed, next_step, commit |
| `actor` | Human or agent identity | name, kind, role, token hash |
| `event` | Append-only audit + change feed | entity, action, actor, payload, seq |

### 3.2 Task statuses and transitions

`todo → in_progress → blocked | needs_review | done`

| From | To | Who | Guard |
|---|---|---|---|
| todo | in_progress | any worker | ready (deps done), unclaimed, lease acquired |
| in_progress | blocked | claim holder | blocker reason recorded |
| in_progress | needs_review | claim holder | review required by flag **or** configured tag policy |
| in_progress | done | claim holder | `requires_review = false` |
| in_progress | todo | claim holder | release claim |
| blocked | todo | worker / human | unblock note optional |
| needs_review | done | **human reviewer only** | review decision recorded |
| needs_review | in_progress | human reviewer | changes requested (handoff required) |
| done | todo | human | reopen |
| todo / blocked / needs_review | cancelled | human | — |

Everything else is an invalid transition → `422` with the legal next states.

`requires_review` is set per task, and can also be forced at submit time by config (`review.require_tags = ["db-migration", "api-change"]`) so risky work can't skip the gate just because the agent forgot to tick a box.

### 3.3 Ready-task rule

A task is **ready** iff:

- `status = 'todo'`, not cancelled, milestone not archived;
- every `depends_on` task is `done` (or `cancelled`, treated as resolved);
- it has no live claim (expired leases are reaped first).

Ordering: `priority ASC`, `created_at ASC`, so the answer is deterministic and the top item is the one to pick.

### 3.4 IDs

- Internal PK: ULID (sortable, URL-safe).
- Public, human/agent-facing key: `AUTH-3` (milestone key prefix + per-milestone counter), immutable, unique per project.
- API and CLI accept either; responses show the key. Short keys save agent tokens and make CLI ergonomics tolerable.

---

## 4. Architecture

```
                     ┌─────────────────────────────────────────┐
   human ───────────►│  CLI (Typer + Rich)                     │
                     │  web UI (Jinja + HTMX, same process)    │──┐
                     └─────────────────────────────────────────┘  │
                     ┌─────────────────────────────────────────┐  │  in-process
   agent (MCP) ─────►│  MCP server (FastMCP, stdio)            │──┤  service
                     │  └─ httpx ASGITransport → FastAPI app   │  │  calls
                     └─────────────────────────────────────────┘  │
                     ┌─────────────────────────────────────────┐  │
   script/agent ────►│  FastAPI /api/v1 (auth, errors, OpenAPI)│──┤
                     └─────────────────────────────────────────┘  │
                                       │                          │
                                       ▼                          ▼
                     ┌──────────────────────────────────────────────┐
                     │  LoomService  (the one true façade)          │
                     │  state machine · claims · ready query ·      │
                     │  reviews · context bundles · event log       │
                     └──────────────────────────────────────────────┘
                                       │
                     ┌──────────────────────────────────────────────┐
                     │  SQLAlchemy 2 + SQLite (WAL, BEGIN IMMEDIATE)│
                     │  Alembic migrations · FTS5 search            │
                     └──────────────────────────────────────────────┘
```

**Why one service layer:** the claim algorithm, review rules, and dependency checks must behave identically whether invoked from `loom task claim`, `POST /tasks/AUTH-1/claim`, or an MCP tool. Duplicating them is how "file & task drift" happens.

**MCP transport choice:** run the FastAPI app in-process through `httpx.ASGITransport`, so `loom mcp serve` needs no running server and yet goes through the exact same auth + routing + service path. Passing `--api-url` switches it to a remote instance. This is the lowest-friction option for a coding agent started inside a repo.

**CLI transport:** direct `LoomService` calls (fast, works offline). Because the SSE feed polls the `event` table rather than holding in-memory state, CLI writes show up live in the web UI anyway.

**Process model:** one optional long-lived `loom serve` process (web + API + sweeper), plus any number of short-lived CLI/MCP processes. SQLite WAL supports concurrent readers with one writer; transactions are kept short (milliseconds) and writes retry on `SQLITE_BUSY`.

---

## 5. Data model

SQLite, all timestamps ISO-8601 UTC (`Z`), all JSON columns validated by Pydantic on write.

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
PRAGMA synchronous = NORMAL;

CREATE TABLE project (
  id              TEXT PRIMARY KEY,
  name            TEXT NOT NULL,
  created_at      TEXT NOT NULL
);

CREATE TABLE milestone (
  id              TEXT PRIMARY KEY,
  key             TEXT NOT NULL UNIQUE,          -- AUTH
  title           TEXT NOT NULL,
  description     TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL DEFAULT 'active'
                  CHECK (status IN ('active','done','archived')),
  position        INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT NOT NULL
);

CREATE TABLE task (
  id              TEXT PRIMARY KEY,              -- ULID
  key             TEXT NOT NULL UNIQUE,          -- AUTH-3
  milestone_id    TEXT REFERENCES milestone(id) ON DELETE SET NULL,
  title           TEXT NOT NULL,
  description     TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL DEFAULT 'todo'
                  CHECK (status IN ('todo','in_progress','blocked',
                                    'needs_review','done','cancelled')),
  priority        INTEGER NOT NULL DEFAULT 2 CHECK (priority BETWEEN 0 AND 3),
  requires_review INTEGER NOT NULL DEFAULT 0 CHECK (requires_review IN (0,1)),
  tags            TEXT NOT NULL DEFAULT '[]',    -- JSON array
  claimed_by      TEXT REFERENCES actor(id),
  claim_token     TEXT,
  claim_expires_at TEXT,
  version         INTEGER NOT NULL DEFAULT 1,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL,
  completed_at    TEXT,
  CHECK ((claimed_by IS NULL) = (claim_token IS NULL))
);

CREATE INDEX ix_task_ready     ON task(status, priority, created_at);
CREATE INDEX ix_task_milestone ON task(milestone_id, status);

CREATE TABLE task_dependency (
  task_id            TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
  depends_on_task_id TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
  created_at         TEXT NOT NULL,
  PRIMARY KEY (task_id, depends_on_task_id),
  CHECK (task_id <> depends_on_task_id)
);
CREATE INDEX ix_dep_blocker ON task_dependency(depends_on_task_id);

CREATE TABLE actor (
  id            TEXT PRIMARY KEY,
  name          TEXT NOT NULL UNIQUE,
  kind          TEXT NOT NULL CHECK (kind IN ('human','agent')),
  role          TEXT NOT NULL DEFAULT 'worker'
                CHECK (role IN ('owner','reviewer','worker','reader')),
  token_hash    TEXT UNIQUE,                     -- sha256 of opaque token
  token_prefix  TEXT,                            -- for display only
  created_at    TEXT NOT NULL,
  last_seen_at  TEXT
);

CREATE TABLE note (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL
                CHECK (kind IN ('decision','architecture','constraint',
                                'convention','gotcha')),
  title         TEXT NOT NULL,
  body          TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'accepted'
                CHECK (status IN ('proposed','accepted','rejected','superseded')),
  superseded_by TEXT REFERENCES note(id),
  task_id       TEXT REFERENCES task(id) ON DELETE SET NULL,
  tags          TEXT NOT NULL DEFAULT '[]',
  created_by    TEXT REFERENCES actor(id),
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

CREATE TABLE handoff (
  id            TEXT PRIMARY KEY,
  task_id       TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
  actor_id      TEXT NOT NULL REFERENCES actor(id),
  reason        TEXT NOT NULL
                CHECK (reason IN ('session_end','blocked','review_submitted',
                                  'changes_requested','abandoned')),
  summary       TEXT NOT NULL,
  files_touched TEXT NOT NULL DEFAULT '[]',
  what_failed   TEXT,
  next_step     TEXT,
  commit_sha    TEXT,
  created_at    TEXT NOT NULL
);
CREATE INDEX ix_handoff_task ON handoff(task_id, created_at DESC);

CREATE TABLE event (
  seq           INTEGER PRIMARY KEY AUTOINCREMENT,
  entity_type   TEXT NOT NULL,
  entity_id     TEXT NOT NULL,
  action        TEXT NOT NULL,
  actor_id      TEXT REFERENCES actor(id),
  task_id       TEXT,                            -- denormalized for cheap feeds
  payload       TEXT NOT NULL DEFAULT '{}',
  created_at    TEXT NOT NULL
);
CREATE INDEX ix_event_entity ON event(entity_type, entity_id, seq);
CREATE INDEX ix_event_task   ON event(task_id, seq);
```

**Search:** FTS5 external-content tables over `note(title, body, tags)` and `handoff(summary, what_failed, next_step)`, maintained by triggers; `task.title/description` searched via FTS too. One `search(q)` endpoint returns typed hits with `snippet()` highlights.

**Invariants enforced in the service (and covered by tests):**

- dependency graph is acyclic (recursive CTE check inside the write transaction);
- a task cannot depend on itself;
- no state transition outside the table in section 3.2;
- a claim token can only be used by the actor that owns it;
- `version` increments on every task mutation;
- every task mutation emits exactly one event.

---

## 6. Concurrency and correctness

### 6.1 Atomic claim

SQLite allows one writer; `BEGIN IMMEDIATE` takes the write lock up front so read-verify-write cannot interleave.

```
with write_tx() as tx:                       # BEGIN IMMEDIATE
    reap_expired_claims(now)                 # cheap conditional UPDATE
    task = SELECT ... WHERE key = :key
    assert task.status == 'todo'             # else 409 task_not_ready + hint
    assert no unfinished deps                # else 409 blocked_by + list
    rowcount = UPDATE task
                  SET status='in_progress', claimed_by=:actor,
                      claim_token=:uuid, claim_expires_at=:now+lease,
                      version=version+1, updated_at=:now
                WHERE id=:id AND status='todo'
    assert rowcount == 1                     # else 409 claim_conflict
    INSERT event('task.claimed', payload={lease_seconds})
# COMMIT
```

Properties:

- **Exactly one winner** under N concurrent claimers — proven by a multiprocessing test (32 processes, one success, 31 clean `409`s).
- **Idempotent retry:** the same actor re-calling with the same `Idempotency-Key` (or its live `claim_token`) gets `200` and the existing lease, not a conflict.
- **Lease expiry:** default 30 min, heartbeat extends, max 4 h per lease. Reaped lazily before reads and by the server's sweeper; emits `claim_expired` and shows in the "needs attention" panel.
- **No long-held locks:** no network or filesystem work inside a transaction.

### 6.2 Optimistic concurrency for edits

Generic `PATCH /tasks/{key}` requires the current `version` (`If-Match`). Mismatch → `409` with the current snapshot plus a diff hint. Dedicated action endpoints (`claim`, `submit-review`, `approve`) rely on their state preconditions instead of versions, so agents don't need a read-modify-write dance for the common path.

### 6.3 Validation and errors

RFC 9457 `application/problem+json`, with a stable machine code and an agent-actionable hint:

```json
{
  "type": "urn:loom:error:task-not-ready",
  "title": "Task not ready",
  "status": 409,
  "code": "task_not_ready",
  "detail": "AUTH-2 is blocked by AUTH-1 (needs_review).",
  "context": {"task": "AUTH-2", "blocking": ["AUTH-1"]},
  "hint": "AUTH-1 is awaiting human review. Pick AUTH-4 instead."
}
```

Error codes: `task_not_ready`, `claim_conflict`, `lease_expired`, `invalid_transition`, `dependency_cycle`, `review_required`, `forbidden_role`, `version_conflict`, `not_found`.

---

## 7. HTTP API (FastAPI)

Base: `/api/v1`. **Localhost only** (D-05): the server binds `127.0.0.1` with no override. Bearer token auth (`Authorization: Bearer …`); web uses a signed HttpOnly session cookie.

| Method & path | Purpose |
|---|---|
| `GET /brief` | Compact project bootstrap: counts, ready list, review queue, decisions, attention items |
| `GET /tasks` | Filter by `status`, `milestone`, `ready`, `assignee`, `tag`; cursor pagination |
| `POST /tasks` | Create (optionally with `depends_on`) |
| `GET /tasks/{key}` | Detail + deps + claims + handoffs summary |
| `PATCH /tasks/{key}` | Edit fields, requires `If-Match` version |
| `POST /tasks/{key}/claim` | Atomic claim (`lease_seconds`) |
| `POST /tasks/{key}/heartbeat` | Extend lease |
| `POST /tasks/{key}/release` | Drop claim |
| `POST /tasks/{key}/block` | Reason + next step |
| `POST /tasks/{key}/submit-review` | Handoff + move to `needs_review` |
| `POST /tasks/{key}/approve` | Human/reviewer only → `done` |
| `POST /tasks/{key}/request-changes` | Reviewer → `in_progress` |
| `POST /tasks/{key}/complete` | Direct done when review not required |
| `POST /tasks/{key}/reopen` | Human only |
| `GET/POST /tasks/{key}/handoffs` | Session handoff trail |
| `GET /tasks/{key}/context` | Token-budgeted context pack (see section 10) |
| `GET/POST /notes`, `PATCH /notes/{key}` | Decisions; `POST /notes/{key}/supersede` |
| `GET /search?q=` | FTS across tasks, notes, handoffs |
| `GET /events?since=` | Change feed for incremental session context |
| `GET /events/stream` | SSE live feed (polls `event.seq`, ~1 s) |
| `GET /export?format=md\|jsonl` | Read-only snapshot for humans/git |
| `GET /healthz`, `GET /api/docs` | Ops + OpenAPI UI |

Details that matter:

- **Pagination:** keyset (`?after=<cursor>&limit=`), default 50, max 200 — no offsets that drift.
- **Idempotency:** `Idempotency-Key` on `claim` and `submit-review`; stored with TTL in a small table (or reuse `event` payload lookup).
- **Caching:** `ETag: "<version>"` on task resources, `304` on match.
- **Contract tests:** response models are Pydantic; CI validates the generated OpenAPI schema, and a typed client can be generated later for a React SPA without API changes. The API exists in v1 primarily because the MCP server (D-04) calls it.
- **Docs:** `docs/api.md` generated from the spec; `loom api schema > openapi.json` for tooling.

---

## 8. CLI (Typer + Rich)

The CLI is the human's daily driver and the reference implementation of the workflow. Output is human-first with `--json`/`--quiet` for scripting and agents.

```text
loom init [--name] [--force]        # .loom/loom.db, config.toml, AGENTS.md managed block
loom status                          # dashboard: ready / in progress / review / attention
loom brief                           # the same token-budgeted brief agents get
loom board                           # optional Textual kanban TUI (phase 7)

loom task add "Title" --milestone AUTH --priority 1 --needs-review \
             --depends-on AUTH-2 --tag db-migration --description-file desc.md
loom task list [--ready] [--status] [--mine] [--milestone] [--all]
loom task show AUTH-3                # detail, deps graph, handoffs, related notes
loom task edit AUTH-3 --priority 0 --title ...
loom task claim AUTH-3 [--lease 30m]
loom task heartbeat AUTH-3
loom task release AUTH-3
loom task block AUTH-3 --reason "..." --next-step "..."
loom task submit AUTH-3 --summary "..." --files a.py,b.py --next-step "..."
loom task done AUTH-3 [--summary]
loom task reopen AUTH-3

loom review                          # queue of needs_review tasks
loom review AUTH-3 [--approve | --request-changes --note "..."]
loom review AUTH-3 --diff            # shows git diff --stat + handoff since claim

loom note add --kind decision "Use raw SQLite, no ORM" --tag persistence
loom note list --kind decision --tag auth
loom note supersede <id> --by <id>
loom handoff add AUTH-3 --summary "..." --files ... --failed ... --next "..."

loom log [--task AUTH-3] [--since 2h] [--follow]
loom search "http-only cookies"
loom export --format jsonl              # durable, committable snapshot (D-03) — into .loom/exports/
loom export --format md > TASKS.md      # human-readable snapshot, read-only, never the source of truth
loom import --format jsonl file.jsonl   # explicit, warns before touching a non-empty DB
loom db backup|upgrade|vacuum

loom serve [--port 8765] [--open]           # always binds 127.0.0.1 (D-05)
loom mcp serve [--api-url URL]              # stdio MCP, no server required
loom auth token create --name claude-1 --role worker
loom auth token list|revoke
```

**Exit codes** (documented, stable, for agents in shell):

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | generic failure |
| 2 | usage error (Typer) |
| 3 | task not ready / blocked |
| 4 | claim conflict or lease expired |
| 5 | auth / forbidden role |
| 6 | validation or version conflict |

`loom init` writes a managed block into `AGENTS.md` (and offers `CLAUDE.md`), so even an agent without MCP learns the protocol:

```markdown
<!-- loom:begin (managed — edit outside this block) -->
## Task protocol
1. `loom brief` — read state before doing anything.
2. `loom task list --ready` — pick the highest-priority ready task.
3. `loom task claim <key>` — never edit a task you have not claimed.
4. Work. Record decisions with `loom note add --kind decision`.
5. End with `loom task submit <key> --summary ... --files ... --next-step ...`
   or `loom task block <key> --reason ... --next-step ...`.
<!-- loom:end -->
```

---

## 9. Web client

**Stack: undecided — deferred per D-06 (web is last, CLI first). Working assumption: server-rendered HTMX + Jinja2 in the same FastAPI process, Tailwind via a built CSS file, SortableJS for drag-and-drop, SSE for live updates.** One language, no Node build pipeline, no SPA state duplication, and the API stays fully usable for a future React client. A React/TanStack SPA is the alternative if the UI becomes the product's centerpiece — estimate +2 weeks and a Node toolchain. Decide at P6 (section 18.1 #1); nothing in P0–P5 depends on the choice beyond keeping the REST API clean.

## 9. Web client (P6, stack TBD)

Web is the **last** interface (D-06) and its stack is undecided (section 18.1 #1). What is fixed regardless of stack: it is a thin client over the same API as everything else, localhost only (D-05), and the human review queue is its first job. The pages below describe intended scope.

Pages:

| Page | Contents |
|---|---|
| `/` Dashboard | Counts, ready queue, in-progress with lease countdown, review queue, recent activity, attention banner |
| `/board` | Kanban by status; drag to change status with server-side validation; filter by milestone/tag |
| `/tasks/{key}` | Editable detail, dependency chips, handoff timeline, linked notes, claim/release actions |
| `/review` | Queue + side-by-side handoff summary and `git diff --stat`; approve / request changes |
| `/notes` | Decision log with search, kind/tag filters, supersede flow |
| `/activity` | Full event feed, task filter |
| `/settings` | Project meta, agent tokens (create/revoke, plaintext shown once), review policy |

- **Auth:** `loom serve` prints a one-time login URL; the session is an HttpOnly, SameSite=Lax signed cookie; CSRF double-submit token on forms. All actions re-check roles server-side.
- **Live updates:** `EventSource` on `/events/stream`; htmx swaps dashboard/board fragments on new events. Works for CLI-originated writes because the stream reads the `event` table.
- **Accessibility/responsive:** keyboard-navigable board, works down to a phone width — review approvals from a phone is a real use case.
- **Testing:** Playwright smoke: login → create task → drag to needs_review → approve → dashboard updates.

---

## 10. Agent interface: MCP tools + token budgets

`loom mcp serve` exposes a FastMCP stdio server. Tool descriptions encode the workflow, and the server's `instructions` field repeats it once, so a fresh agent needs no prompt engineering.

| Tool | Returns | Budget |
|---|---|---|
| `get_project_brief()` | counts, ready keys+titles, review queue, decision titles, attention | ≤ 500 tokens |
| `list_ready_tasks(limit=20, milestone=?)` | `{key,title,priority,requires_review}` only | ≤ 25 tokens/task |
| `get_task(key, detail="brief")` | task summary or full description | ≤ 300 / 1500 |
| `get_task_context(key)` | task + 1-level deps + matched notes + last 3 handoffs + acceptance criteria | ≤ 1200 tokens |
| `claim_task(key, lease_seconds=1800)` | claim token + expiry, or structured conflict hint | ≤ 100 |
| `heartbeat_task(key, claim_token)` | new expiry | ≤ 40 |
| `submit_for_review(key, summary, files_touched, next_step, commit_sha?)` | new status + what unblocked | ≤ 150 |
| `complete_task(key, summary?)` | new status + what unblocked | ≤ 120 |
| `block_task(key, reason, next_step)` | new status | ≤ 80 |
| `log_handoff(key, summary, files_touched, what_failed, next_step)` | ack | ≤ 60 |
| `log_decision(title, body, kind, tags, status="accepted")` | note key | ≤ 80 |
| `search_notes(query, limit=5)` | snippets | ≤ 40/result |
| `add_task(title, milestone?, priority?, depends_on?, requires_review?)` | key | ≤ 80 |
| `link_dependency(task, depends_on)` | ack or cycle error | ≤ 60 |
| `get_changes_since(seq_or_iso)` | changed tasks/notes since a cursor | ≤ 800 |

Plus resources: `loom://brief`, `loom://tasks/{key}`, `loom://notes/{key}`.

**Token discipline is enforced, not aspirational:**

- every tool takes a `detail` / `limit` parameter and truncates bodies with an explicit `…` and an id for follow-up;
- default responses contain keys and titles, never full descriptions;
- `get_task_context` scores notes by tag overlap and recency, caps at 5, and reports `omitted` counts so the agent knows more exists;
- a CI test serializes each tool's typical response and asserts it stays under the byte cap;
- `get_changes_since` exists so a resumed session pays only for the delta.

**Bootstrap:** `loom mcp serve` requires `LOOM_TOKEN` (or resolves the local owner token from config in single-user mode). Registration in a coding agent:

```json
{
  "mcpServers": {
    "loom": {
      "command": "loom",
      "args": ["mcp", "serve"],
      "env": {"LOOM_DB": "/path/to/repo/.loom/loom.db"}
    }
  }
}
```

---

## 11. Context bundles (the thing that actually kills session blindness)

Three read shapes, each with a purpose:

1. **`brief`** — "where am I?" Counts, ready top-N, review queue, key decisions by title, stale leases, and one hint line. Cheap enough to call every session, small enough to keep in context.
2. **`task context`** — "what do I need to do this one thing?" The task, its blockers/dependents, matched decisions, recent handoffs (files + next step), acceptance criteria, and git branch/commit if available. Notes are selected by tag overlap → milestone link → recency, with a hard cap.
3. **`changes since`** — "what happened while I was gone?" Event feed delta by `seq`, grouped by entity, so a resumed agent doesn't re-read everything.

Every read is deterministic and query-only, so agents can call it freely without side effects. `brief` and `context` are also exposed to the human via `loom brief` / `loom task show`, keeping one explanation for both audiences.

---

## 12. Repository layout

```
loom/
├── pyproject.toml              # uv/hatchling, extras: [server] [mcp] [dev]
├── README.md
├── AGENTS.md                   # generated managed block after `loom init`
├── PLAN.md
├── src/loom/
│   ├── config.py               # pydantic-settings; flags > env > .loom/config.toml
│   ├── db/
│   │   ├── engine.py           # pragmas, write_tx (BEGIN IMMEDIATE), retries
│   │   ├── models.py           # SQLAlchemy 2 declarative
│   │   ├── queries.py          # ready tasks, search, feeds (raw SQL where clearer)
│   │   └── migrations/         # Alembic env + versions
│   ├── core/
│   │   ├── schemas.py          # Pydantic DTOs
│   │   ├── errors.py           # LoomError hierarchy → problem+json
│   │   ├── state_machine.py    # transition table, single source of truth
│   │   ├── service.py          # LoomService: every use case
│   │   ├── claims.py           # lease math, reap logic
│   │   └── context.py          # brief / context pack / changes-since builders
│   ├── api/
│   │   ├── app.py              # factory, middleware, static, SSE
│   │   ├── auth.py             # token hashing, cookie sessions, role deps
│   │   ├── errors.py           # problem+json handlers
│   │   └── routers/            # tasks, notes, handoffs, events, project, search, auth
│   ├── cli/
│   │   ├── main.py             # Typer root, global flags, exit-code mapping
│   │   └── commands/           # init, task, review, note, handoff, log, serve, mcp, auth, export
│   ├── mcp/server.py           # FastMCP tools, budgets, instructions
│   └── web/
│       ├── routes.py
│       ├── templates/
│       └── static/             # app.css, app.js, vendor
├── tests/
│   ├── unit/                   # state machine, deps, leases, budgets, context ranking
│   ├── integration/            # service against temp SQLite
│   ├── concurrency/            # multiprocessing claim races, CLI+server writes
│   ├── api/                    # httpx ASGI, auth, problem+json, OpenAPI validity
│   ├── cli/                    # CliRunner, exit codes, JSON mode
│   └── e2e/                    # the section 1 acceptance scenario, Playwright smoke
└── docs/
    ├── adr/0001-sqlite.md      # + 0002-shared-service-layer, 0003-htmx
    └── agent-protocol.md
```

---

## 13. Stack and tooling

| Concern | Choice | Why |
|---|---|---|
| Runtime | Python 3.12+ | Available here (3.12), modern typing |
| Package manager | `uv` | Fast, lockfile, `uvx loom` distribution |
| Web | FastAPI + Uvicorn | Async API, autodocs, thin |
| Validation | Pydantic v2 | Same models for API, MCP, config |
| DB | SQLite (WAL) + SQLAlchemy 2 + Alembic | Local-first, zero ops, transactional claims |
| Migrations | Alembic from commit 1 | Schema will churn; never hand-edit production DBs |
| CLI | Typer + Rich | Type-hint commands, good help, tables/colors |
| Web UI | Jinja2 + HTMX + Tailwind + SortableJS | No Node build, server-rendered, SSE-friendly |
| MCP | `mcp` Python SDK (FastMCP) | Standard stdio server, minimal glue |
| HTTP client | httpx (+ ASGITransport) | MCP in-process, tests |
| Logging | structlog, JSON in server mode | Debuggable agent behavior |
| Quality | ruff, mypy (strict-ish), pre-commit, pytest, hypothesis, schemathesis, Playwright | — |
| CI | GitHub Actions: lint, types, tests (3.12/3.13), OpenAPI check | — |

No Redis, no Postgres, no Docker requirement, no background queue. The whole thing is one process and one file.

---

## 14. Testing and quality gates

**Must pass before v1 tag:**

1. **State machine** — parametrized matrix of every (from, to, actor role, review flag) combination, expected allow/deny.
2. **Dependency graph** — cycle rejection (direct, indirect, diamond), self-dependency, ready computation with mixed `done`/`cancelled`/`blocked`.
3. **Claim race** — 32 processes, one winner, 31 typed `409`s, exactly one claim event; repeat 20×.
4. **Lease lifecycle** — expiry reaps to `todo`, heartbeat extends, stale token rejected, expired holder cannot mutate.
5. **Review gate** — agent cannot approve; approving unblocks dependents atomically; request-changes returns to `in_progress` with handoff.
6. **Concurrent writers** — CLI process + uvicorn process mutating different tasks simultaneously; no `database is locked` escapes retry logic.
7. **API contract** — responses validate against Pydantic models; OpenAPI schema is valid; unknown fields rejected.
8. **Token budgets** — byte-size assertions per MCP tool and `brief`/`context`.
9. **Migrations** — `upgrade head` from empty, `downgrade` one step, `upgrade` again.
10. **E2E** — the section 1 scenario driven through the API with two distinct agent tokens and a human token, asserting the exact status/ready/event trail.

Coverage target: 85% on `core/`, 70% overall. Performance smoke: 5,000 tasks / 20,000 events → `brief` < 50 ms, `ready` < 15 ms, search < 30 ms.

---

## 15. Roadmap

Assumes one developer, part-time ~4 h/day, familiar with the stack. Ranges are focused working days; add ~20% buffer.

| Phase | Scope | Days | Exit criteria | State |
|---|---|---|---|---|
| **P0 Foundation** | uv project, src layout, ruff/mypy/pytest/pre-commit, ADR-0001/0002, `loom --version` | 1–2 | CI green on an empty app | **done** |
| **P1 Core & DB** | engine + `write_tx`, models, Alembic 0001, state machine, deps + cycle check, ready query, events, `loom init`, `task add/list/show/edit`, unit tests | 4–5 | `loom init && loom task add` works; ready ordering correct; cycles rejected | **done** |
| **P2 Claims, handoffs, reviews** | claim/heartbeat/release/expiry, handoff log, submit/approve/request-changes, review policy, concurrency suite | 3–4 | 32-way race passes; expiry re-queues; human-only approval enforced | next |
| **P3 HTTP API** | FastAPI factory, token auth + roles, problem+json, all v1 routes, OpenAPI, SSE, ASGI tests | 3–4 | Full flow via curl; contract tests green | not started |
| **P4 CLI** | all commands, Rich dashboards, exit codes, `--json`, `brief`, review UX, completions; **start dogfooding** | 4–5 | Human + one agent run the auth scenario through CLI/HTTP only | not started |
| **P5 MCP** *(core scope, D-04 — may move ahead of finishing P4)* | FastMCP server, 15 tools, budgets, `AGENTS.md` template, client configs, budget tests | 2–3 | Cold agent session completes a task via MCP with no extra prompt | not started |
| **P6 Web UI** | HTMX dashboard/board/detail/review/notes/activity, SSE, login, Playwright smoke | 6–8 | Whole human loop in the browser, phone-width usable | not started |
| **P7 Hardening & release** | packaging (`uvx loom`), Docker (optional), backup/export/import, perf pass, docs, shell completions, Textual board if time | 3–4 | `pipx install` → working in a fresh repo; v1.0 tag | not started |

**Total:** ~26–35 focused days (≈ 6–7 weeks part-time, ~3 weeks full-time).

**Critical path:** P1 → P2 → P3 → P4 → P5. P6 can start once P3 is stable and run in parallel. The MVP cut line is **P0–P5**: at that point the agent workflow is fully usable and the web client is a convenience. MCP is core scope (D-04) and the interface agents actually use — if P3 finishes early, take P5 before polishing P4 (section 18.1 #2). Web stack is undecided and not on the critical path (D-06).

**Dogfooding:** from P4, Loom tracks its own build (milestones per phase, tasks as acceptance criteria above), and `loom export --format md` regenerates a progress snapshot for the README.

---

## 16. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Web UI scope creep | Delays the core agent value | Web last (D-06), stack undecided until P6; MVP cut line at P5; web is a view over the API, nothing special |
| SQLite writer contention with many agents | `database is locked` flakiness | WAL + `busy_timeout` + `BEGIN IMMEDIATE` + bounded retry w/ jitter; transactions in ms; documented concurrency ceiling (~10 active agents) |
| Agents ignore the protocol | Drift returns | Server-enforced transitions, actionable error hints, MCP `instructions`, managed `AGENTS.md` block, `claim` required before mutating |
| Two sources of truth (exports) | Staleness, the original problem | DB canonical; exports stamped read-only with generation time + content hash; Loom never imports automatically |
| Review bottleneck (human is the constraint) | Queue grows, agents idle | Batch review page with diffs, risk-based `require_tags`, `blocked` tasks don't consume agent attention |
| Token bloat in tool output | Defeats the purpose | Hard caps + `detail` params + CI size tests + `get_changes_since` |
| Schema churn | Data loss during development | Alembic from day 1, `loom db backup` before upgrade (VACUUM INTO), migrations tested |
| Binary DB in git | Merge conflicts, repo bloat | **Settled (D-03):** `loom.db` is gitignored; a committed JSONL export provides durable history. Losing the DB costs live lease/claim state only, recoverable from the export |
| JSONL export becomes the de-facto source of truth | The original drift problem returns | Export is stamped read-only + hash; `loom import` is explicit and never automatic; README states the DB is canonical |
| Binding beyond localhost | Local creds exposed | **Settled (D-05):** bind hardcoded to `127.0.0.1`, no host flag; token auth still enforced on every route |
| Building all interfaces at once | Nothing finishes | Vertical slice order P0–P5; Web last; every phase ends with a working artifact |

---

## 17. Out of scope for v1 (deliberately)

- Multi-user accounts, teams, SSO, hosted SaaS.
- Remote access / binding beyond `127.0.0.1`, per-user accounts (D-05).
- Multiple projects in one database / cross-project dashboard (D-02).
- Agent orchestration (Loom does not spawn or schedule agents; it coordinates them).
- Vector/embedding search, LLM summarization of handoffs (regex/FTS + tags only).
- Git sync automation, branch management, PR integration (v1.1: capture commit sha only).
- Custom workflows/statuses, time tracking, estimates, Gantt charts, notifications/email.
- Postgres backend (schema stays portable; swap later if needed).
- Real-time collaborative editing (single writer per task is the whole point).

---

## 18. Open questions

Everything below was resolved in the first review round; see section 0 for the answers. Section 18.1 lists decisions that are still genuinely open.

### 18.1 Still open (decide at the phase in brackets)

1. **Web client stack** — HTMX + Jinja (assumed, one language) vs. React SPA (+~2 weeks, Node toolchain). *(P6 — CLI and MCP come first, so this doesn't block anything now.)*
2. **MCP timing** — ship MCP right after P3 (ahead of the full CLI) or at its roadmap slot in P5. *(Decision at P3, see section 0.1.)*

### 18.2 Resolved

| # | Question | Outcome |
|---|---|---|
| 1 | Project scope | One project per `.loom/` directory → **D-02** |
| 2 | Web stack | Deferred; CLI first → **D-06**, section 18.1 |
| 3 | MCP in v1 | Yes, core scope → **D-04** |
| 4 | Git storage | Gitignore `loom.db` + committed JSONL export → **D-03** |
| 5 | Exposure | Localhost only → **D-05** |
| 6 | Naming | **Loom** → **D-01** |

---

## 19. Immediate next steps

1. ~~Confirm section 18~~ → done: D-01…D-06 in section 0.
2. ~~Scaffold P0~~ → done. The project installs, `loom --version` works, and `scripts/check.sh` runs ruff, mypy and pytest. Engine, models and Alembic 0001 belong to P1, per the section 15 table.
3. ~~P1 core~~ → done: engine + pragmas, models, Alembic 0001, state machine, `LoomService`, `loom init`, `loom task add/list/show/edit`, dependency cycle check and ready query, 128 tests. Decisions recorded in P1: the engine lazily migrates (D-03 means a fresh clone has no DB), administrative transitions are any-human (the plan says "human", not "owner"), and the migration runner lives inside the package so an installed Loom can migrate itself.
4. P2 next: claims with leases, the handoff log, and the review endpoints, plus the 32-process claim race and the lease-expiry sweep. `write_tx` and the state machine already provide the primitives; P2 adds the lease math and the actors that hold claims.
5. Later: the dogfood loop — create the `AUTH` milestone in Loom itself, let an agent claim a task via MCP, review it, and see whether the workflow feels right before starting the web UI.
