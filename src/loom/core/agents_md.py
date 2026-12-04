"""The managed AGENTS.md block (PLAN.md section 8).

`loom init` writes this between markers so that an agent *without* MCP still
learns the coordinate-don't-guess workflow. Everything outside the markers is
user-owned and never touched, which matters because AGENTS.md usually already
has project-specific instructions in it.
"""

from __future__ import annotations

from pathlib import Path

BEGIN = "<!-- loom:begin (managed — edit outside this block) -->"
END = "<!-- loom:end -->"

BLOCK = f"""{BEGIN}
## Task protocol

1. `loom brief` — read state before doing anything.
2. `loom task list --ready` — pick the highest-priority ready task.
3. `loom task claim <key>` — never edit a task you have not claimed.
4. Work. Record decisions with `loom note add --kind decision`.
5. End with `loom task submit <key> --summary ... --files ... --next-step ...`
   or `loom task block <key> --reason ... --next-step ...`.
{END}"""

__all__ = ["BEGIN", "BLOCK", "END", "write_managed_block"]


def write_managed_block(path: Path) -> bool:
    """Insert or replace the managed block. Returns ``True`` if the file changed.

    Adding the block to an existing AGENTS.md preserves everything outside the
    markers; replacing an old block is how protocol updates reach a project
    that was initialized with an older Loom.

    The trailing newline handling is what makes repeated runs byte-identical:
    the block has no trailing newline of its own, so the newline that ends the
    ``END`` line comes from whatever followed the previous block (or from the
    one we add at EOF).
    """
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""

    if BEGIN in existing and END in existing:
        before, _, rest = existing.partition(BEGIN)
        _, _, after = rest.partition(END)
        updated = f"{before}{BLOCK}{after}"
    else:
        base = existing
        if base and not base.endswith("\n"):
            base = f"{base}\n"
        updated = f"{base}{BLOCK}\n"

    if not updated.endswith("\n"):
        updated = f"{updated}\n"

    if updated == existing:
        return False
    path.write_text(updated, encoding="utf-8")
    return True
