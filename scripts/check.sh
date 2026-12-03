#!/usr/bin/env bash
# Local quality gate for Loom.
#
#   ./scripts/check.sh          run every check
#   ./scripts/check.sh --fix    apply ruff fixes first, then check
#
# CI is not configured yet (P0 decision: local only), so this script is the
# single definition of "green". A future workflow should call it rather than
# duplicating the commands.
#
# It uses whatever is already installed in .venv and never calls uv, so it
# works when uv is absent from PATH.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

if [[ ! -x .venv/bin/python ]]; then
  echo "error: .venv not found. Run ./scripts/setup.sh first." >&2
  exit 1
fi

FIX=0
if [[ "${1:-}" == "--fix" ]]; then
  FIX=1
fi

run() {
  printf '\n\033[1m==> %s\033[0m\n' "$*"
  "$@"
}

if [[ $FIX -eq 1 ]]; then
  run .venv/bin/ruff check --fix src tests
  run .venv/bin/ruff format src tests
fi

run .venv/bin/ruff check src tests
run .venv/bin/ruff format --check src tests
run .venv/bin/mypy
run .venv/bin/pytest

printf '\n\033[1mAll checks passed.\033[0m\n'
