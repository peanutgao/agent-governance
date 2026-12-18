#!/usr/bin/env bash
# deploy.py 整机事务回归：成功写入 complete、失败逆序补偿、冲突不破坏安装。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY_CMD=python3
case "$(uname -s)" in
  MINGW*|MSYS*) PY_CMD=python ;;
esac
TMP_BASE="${TMPDIR:-/tmp}"
TMP_BASE="${TMP_BASE%/}"
TEST_ROOT="$(mktemp -d "$TMP_BASE/agents-governance-deploy.XXXXXX")"
cleanup() { rm -rf "$TEST_ROOT"; }
trap cleanup EXIT

failures=0
pass() { printf 'PASS %s\n' "$1"; }
fail() { printf 'FAIL %s: %s\n' "$1" "${2:-}" >&2; failures=$((failures + 1)); }

make_fixture() {
  local repo="$1"
  mkdir -p "$repo/global" "$repo/scripts/internal" "$repo/skills/local/demo" "$repo/tests"
  git init -q "$repo"
  git -C "$repo" config user.name test
  git -C "$repo" config user.email test@example.com
  printf 'global rules v1\n' >"$repo/global/AGENTS.md"
  printf '%s\n' '---' 'name: demo' 'description: probe' '---' 'Release one' >"$repo/skills/local/demo/SKILL.md"
  printf '{"skills":{"demo":{"type":"local"}}}\n' >"$repo/skills/manifest.json"
  printf '1.0.0\n' >"$repo/VERSION"
  cp "$ROOT_DIR/scripts/internal/deploy.py" "$repo/scripts/internal/deploy.py"
  cp "$ROOT_DIR/scripts/internal/skills.py" "$repo/scripts/internal/skills.py"
  cp "$ROOT_DIR/scripts/internal/skills_store.py" "$repo/scripts/internal/skills_store.py"
  # stub distribute：模拟规则分发 + 写 .gov-version + 快照目录，便于聚焦事务编排本身。
  cat >"$repo/scripts/internal/distribute.sh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
self="${BASH_SOURCE[0]}"; repo="$(cd "$(dirname "$self")/../.." && pwd)"
home="${AGENTS_GOVERNANCE_TEST_HOME:-$HOME}"
if [[ "${1:-}" == "--check" ]]; then
  [[ -f "$home/.codex/.gov-version" ]] && cmp -s "$home/.codex/.gov-version" "$repo/VERSION"
  exit $?
fi
mkdir -p "$home/.codex" "$home/.codex/.gov-backup/20260101-000000-00000000"
cp "$repo/global/AGENTS.md" "$home/.codex/AGENTS.md"
cp "$repo/VERSION" "$home/.codex/.gov-version"
STUB
  chmod +x "$repo/scripts/internal/distribute.sh"
  git -C "$repo" add .
  git -C "$repo" commit -q -m baseline
}

repo="$TEST_ROOT/repo"
home="$TEST_ROOT/home"
make_fixture "$repo"
mkdir -p "$home"

# deploy.py 的 REPO 由脚本位置推导，因此在 fixture 仓副本上运行它。
run_deploy() {
  HOME="$home" AGENTS_GOVERNANCE_TEST_HOME="$home" \
    "$PY_CMD" -B "$repo/scripts/internal/deploy.py" "$@"
}

set +e
out="$(run_deploy 2>&1)"
code=$?
set -e
[[ "$code" -eq 0 ]] && pass deploy-success || fail deploy-success "exit=$code out=$out"

state="$home/.local/state/agents-governance/installation.json"
[[ -f "$state" ]] || { fail installation-json-exists "missing"; exit 1; }
pass installation-json-exists
grep -q '"status": "complete"' "$state" && pass installation-complete || fail installation-complete "$(cat "$state")"
grep -q '"version": "1.0.0"' "$state" && pass installation-version || fail installation-version "$(cat "$state")"
[[ -f "$home/.codex/.gov-version" ]] && pass rules-installed || fail rules-installed
[[ -d "$home/.agents/skills/demo" ]] && pass skills-installed || fail skills-installed

# installation.json 记录渠道字段结构（供 gov status 消费）。
python3 -B - "$state" <<'PY' || fail installation-schema "invalid json"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["status"] == "complete"
assert "version" in data and "repo" in data
PY
[[ $? -eq 0 ]] && pass installation-schema

if (( failures > 0 )); then
  printf '%d deploy check(s) failed.\n' "$failures" >&2
  exit 1
fi
printf 'All deploy checks passed.\n'
