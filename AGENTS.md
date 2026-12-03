<!-- loom:begin (managed — edit outside this block) -->
## Task protocol

1. `loom brief` — read state before doing anything.
2. `loom task list --ready` — pick the highest-priority ready task.
3. `loom task claim <key>` — never edit a task you have not claimed.
4. Work. Record decisions with `loom note add --kind decision`.
5. End with `loom task submit <key> --summary ... --files ... --next-step ...`
   or `loom task block <key> --reason ... --next-step ...`.
<!-- loom:end -->

# AGENTS.md

Instructions for AI coding agents working in this repository.

This file is **not authored by hand**. `loom init` generates the managed block above
(`<!-- loom:begin -->` … `<!-- loom:end -->`), so that any agent — with or without MCP —
learns the coordinate-don't-guess workflow. Anything you write should go **outside** that
block; changes inside it are overwritten on the next `loom init`.

## Before doing anything

- Read the project state first: `loom brief` (or the MCP `get_project_brief` tool).
  It is cheap, deterministic, and query-only.
- Pick work from `loom task list --ready`, or the MCP `list_ready_tasks` tool.
  Ready means: unblocked dependencies, no live claim, deterministic priority order.
- Claim before you touch a task (`loom task claim <key>` / `claim_task`).
  A task you have not claimed is not yours to edit — the backend enforces this.
- Need detail on one task? `loom task show <key>` / `get_task_context(key)` gives you
  the task, its blockers and dependents, matching decision notes, recent handoffs,
  and acceptance criteria.

## While working

- Record durable decisions as notes (`loom note add --kind decision "…"`), not in chat.
  Notes survive sessions; chat history does not.
- Heartbeat long-running leases (`loom task heartbeat <key>`) so the claim does not expire.
- Prefer the smallest change that satisfies the task's acceptance criteria.
  Do not widen scope into unclaimed tasks.

## When you stop

Always leave a handoff trail:

- **Finished** → `loom task submit <key> --summary … --files … --next-step …`
  (moves to `needs_review` when the review gate applies, otherwise `loom task done`).
- **Blocked** → `loom task block <key> --reason … --next-step …` with a concrete unblocker.
- **Session ending mid-work** → `loom handoff add <key> --summary … --files … --failed … --next …`.

A handoff should let a cold session (no prior context) continue without re-reading the codebase.
No handoff = the work is not recorded.

## Resuming after a break

Call `loom brief`, then `get_changes_since(<last seq>)` / `loom log --since 2h` to see only
what changed while you were gone. Do not re-read the whole project.

## Hard rules

- Never approve a review — approval is **human-reviewer only** (`reviewer` role).
- Never claim a task to "reserve" it; claims carry leases and expire.
- Never treat exports (`loom export`) as input; the database is canonical.
- Errors carry a machine `code` and an actionable `hint` — read the hint before retrying.
