"""Typed errors with a machine ``code`` and an agent-actionable ``hint``.

PLAN.md section 6.3: every error that Loom raises *on purpose* is a
``LoomError`` subclass carrying:

- ``code``: stable identifier agents switch on (``task_not_ready``, ...);
- ``hint``: one sentence telling the caller what to do next.

The CLI maps ``code`` to the documented exit codes (PLAN.md section 8) and the
HTTP API maps it to an RFC 9457 problem document, so neither layer needs to
inspect message strings. Anything *not* a ``LoomError`` is a bug.
"""

from __future__ import annotations

from collections.abc import Mapping

__all__ = [
    "ClaimConflict",
    "DependencyCycle",
    "ForbiddenRole",
    "InvalidTransition",
    "LeaseExpired",
    "LoomError",
    "NotFound",
    "ProjectNotFound",
    "ReviewRequired",
    "TaskNotReady",
    "VersionConflict",
    "exit_code_for",
]


class LoomError(Exception):
    """Base for every error Loom raises on purpose.

    Carries a machine-readable ``code`` and an agent-actionable ``hint``.
    Every layer above (CLI, API, MCP) maps LoomError to an exit code or an
    HTTP problem document, so the mapping lives in one place.
    """

    code: str = "loom_error"

    def __init__(
        self,
        message: str = "",
        *,
        hint: str = "",
        context: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.hint = hint
        self.context: Mapping[str, object] = dict(context or {})

    # ``__str__`` deliberately returns only the message. The hint is rendered
    # separately by the CLI/API so it is not duplicated, and so machine output
    # (``--json``, problem+json) can place it in its own field.


class ProjectNotFound(LoomError):
    """No ``.loom/`` directory was found walking up from the start directory."""

    code = "project_not_found"


class NotFound(LoomError):
    """A referenced entity does not exist."""

    code = "not_found"


class TaskNotReady(LoomError):
    """A task's status or dependencies forbid the requested action."""

    code = "task_not_ready"


class ClaimConflict(LoomError):
    """Another actor holds a live claim."""

    code = "claim_conflict"


class LeaseExpired(LoomError):
    """The caller's claim lease lapsed; the task is no longer theirs."""

    code = "lease_expired"


class InvalidTransition(LoomError):
    """The requested status change is not in the state machine."""

    code = "invalid_transition"


class DependencyCycle(LoomError):
    """Adding the edge would make the dependency graph cyclic."""

    code = "dependency_cycle"


class ReviewRequired(LoomError):
    """The task must pass human review before it can be closed."""

    code = "review_required"


class ForbiddenRole(LoomError):
    """The actor's role may not perform this action."""

    code = "forbidden_role"


class VersionConflict(LoomError):
    """Optimistic concurrency check failed (stale ``version``)."""

    code = "version_conflict"


# PLAN.md section 8: documented, stable exit codes for scripts and agents.
_EXIT_CODES: dict[str, int] = {
    # D-02: "not in a Loom project" is exit 3, the same as "not ready", because
    # both mean "the command cannot proceed in this state".
    "project_not_found": 3,
    "task_not_ready": 3,
    "claim_conflict": 4,
    "lease_expired": 4,
    "forbidden_role": 5,
    "invalid_transition": 6,
    "dependency_cycle": 6,
    "review_required": 6,
    "version_conflict": 6,
}


def exit_code_for(error: LoomError) -> int:
    """Map an error to its documented process exit code (default 1)."""
    return _EXIT_CODES.get(error.code, 1)
