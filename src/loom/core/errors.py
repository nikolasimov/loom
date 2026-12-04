from __future__ import annotations


class LoomError(Exception):
    """Base for every error Loom raises on purpose.

    Carries a machine-readable ``code`` and an agent-actionable ``hint``.
    Every layer above (CLI, API, MCP) maps LoomError to an exit code or an
    HTTP problem document, so the mapping lives in one place.
    """

    code: str = "loom_error"

    def __init__(self, message: str = "", *, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class ProjectNotFound(LoomError):
    """No ``.loom/`` directory was found walking up from the start directory."""

    code = "project_not_found"
