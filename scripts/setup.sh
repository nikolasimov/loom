#!/usr/bin/env bash
# One-command developer setup for Loom.
#
#   ./scripts/setup.sh
#
# Idempotent: safe to re-run. Does four things:
#   1. finds or installs uv (workspace-local if ~/.local is read-only)
#   2. creates .venv on Python 3.12
#   3. installs the package editable with all extras
#   4. links bin/loom so the command works without uv or activation
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
REPO="$PWD"

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mwarning:\033[0m %s\n' "$*" >&2; }

# ---------------------------------------------------------------- 1. find uv
# Some environments mount $HOME read-only, so uv's default cache/config dirs
# fail. Keep everything that must be written inside the repo instead.
export UV_CACHE_DIR="${UV_CACHE_DIR:-$REPO/.tooling/cache}"
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$REPO/.tooling/pythons}"

find_uv() {
  if command -v uv >/dev/null 2>&1; then
    echo "uv"
  elif [[ -x "$REPO/.tooling/uv" ]]; then
    echo "$REPO/.tooling/uv"
  fi
}

UV="$(find_uv)"
if [[ -z "$UV" ]]; then
  say "Installing uv into .tooling/ (not on PATH)"
  mkdir -p "$REPO/.tooling"
  UV_INSTALL_DIR="$REPO/.tooling" UV_NO_MODIFY_PATH=1 \
    sh -c 'curl -LsSf https://astral.sh/uv/install.sh | sh' >/dev/null 2>&1 \
    || { echo "error: could not install uv." >&2; exit 1; }
  # The installer also tries to write a receipt under ~/.config; that failure
  # is harmless and already swallowed. The binary is what matters.
  UV="$REPO/.tooling/uv"
  [[ -x "$UV" ]] || { echo "error: uv binary missing after install." >&2; exit 1; }
fi
say "Using uv: $("$UV" --version)"

# ------------------------------------------------------------- 2. python 3.12
say "Creating .venv on Python 3.12"
"$UV" venv --python 3.12 --allow-existing

# ------------------------------------------------------------- 3. install
say "Installing loom with [server] [mcp] [dev] extras"
"$UV" sync --extra server --extra mcp --extra dev

# ------------------------------------------------------------- 4. bin/loom
say "Linking bin/loom -> .venv/bin/loom"
mkdir -p "$REPO/bin"
ln -sfn ../.venv/bin/loom "$REPO/bin/loom"

# ------------------------------------------------------------- 5. git hooks
# pre-commit keeps its hook environments in ~/.cache by default. Some sandboxes
# mount $HOME read-only, so fall back to a workspace-local dir when that fails.
HOOK_NEEDS_ENV=0
if ! mkdir -p "$HOME/.cache/pre-commit" 2>/dev/null; then
  export PRE_COMMIT_HOME="$REPO/.tooling/pre-commit"
  HOOK_NEEDS_ENV=1
  warn "$HOME/.cache is not writable; using PRE_COMMIT_HOME=$PRE_COMMIT_HOME"
fi

say "Installing the pre-commit git hook"
.venv/bin/pre-commit install >/dev/null

# git runs hooks with its own environment, which does not include the export
# above, so bake it into the generated hook. The marker keeps this idempotent
# across re-runs, and a fresh install regenerates the file and reapplies it.
if [[ $HOOK_NEEDS_ENV -eq 1 ]]; then
  HOOK="$REPO/.git/hooks/pre-commit"
  if ! grep -q 'loom:pre-commit-home' "$HOOK" 2>/dev/null; then
    python3 - "$HOOK" "$PRE_COMMIT_HOME" <<'PATCH'
import sys

path, home = sys.argv[1], sys.argv[2]
with open(path) as fh:
    lines = fh.readlines()

marker = "# loom:pre-commit-home"
insert = f'{marker}\nexport PRE_COMMIT_HOME="{home}"\n'

for i, line in enumerate(lines):
    if line.startswith("# end templated"):
        lines.insert(i + 1, "\n" + insert)
        break
else:
    sys.exit("error: could not find template block in hook")

with open(path, "w") as fh:
    fh.writelines(lines)
PATCH
    say "Pinned PRE_COMMIT_HOME inside the git hook"
  fi
fi

# ------------------------------------------------------------- done
printf '\n'
if "$REPO/bin/loom" --version >/dev/null 2>&1; then
  say "Setup complete: $("$REPO/bin/loom" --version)"
else
  warn "loom --version failed; run ./bin/loom --version to see the error"
fi

printf '\nTo use the bare `loom` command, add bin/ to PATH:\n\n'
printf '    export PATH="%s/bin:$PATH"\n\n' "$REPO"
printf 'Add that line to your shell rc file to make it permanent.\n'
printf 'Without it, run ./bin/loom from the repo root, no activation needed.\n'
printf '\nRun ./scripts/check.sh to execute the full quality gate.\n'
