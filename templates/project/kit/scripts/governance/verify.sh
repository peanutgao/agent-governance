#!/usr/bin/env bash
# Cross-platform thin wrapper for project-local verification orchestrator (verify.py).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_python.sh
source "$SCRIPT_DIR/_python.sh"
PY_CMD="$(resolve_gov_python)"

exec "$PY_CMD" "$SCRIPT_DIR/verify.py" "$@"
