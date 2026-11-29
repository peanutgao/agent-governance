#!/usr/bin/env bash
# 端到端测试：轻量项目治理脚手架（单端 / 多端 Monorepo / --add-app / sync 互操作 / Spec 与归属门禁）。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GOV_SCRIPT="$ROOT_DIR/scripts/gov"

PY_CMD=python3
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) PY_CMD=python; export PYTHONUTF8=1 ;;
esac
export PYTHONDONTWRITEBYTECODE=1

TMP_BASE="${TMPDIR:-/tmp}"
TMP_BASE="${TMP_BASE%/}"
TEST_ROOT="$(mktemp -d "$TMP_BASE/agent-governance-kit-test.XXXXXX")"
VERIFY_STATE_DIR="$TEST_ROOT/verify-state"
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) VERIFY_STATE_DIR="$(cygpath -w "$VERIFY_STATE_DIR")" ;;
esac
export AGENT_GOVERNANCE_VERIFY_STATE_DIR="$VERIFY_STATE_DIR"
cleanup() { rm -rf "$TEST_ROOT"; }
trap cleanup EXIT

failures=0
pass() { printf 'PASS %s\n' "$1"; }
fail() { printf 'FAIL %s: %s\n' "$1" "${2:-}" >&2; failures=$((failures + 1)); }

# 1. 静态语法检查（bash -n + py_compile，不污染源码 __pycache__）
syntax_ok=1
for shf in \
  "$GOV_SCRIPT" \
  "$ROOT_DIR"/templates/project/kit/scripts/governance/*.sh \
  "$ROOT_DIR"/templates/project/kit/.githooks/*; do
  bash -n "$shf" 2>"$TEST_ROOT/sh-err.out" || { cat "$TEST_ROOT/sh-err.out" >&2; syntax_ok=0; }
done
py_targets=(
  "$ROOT_DIR/scripts/internal/init_project_governance.py"
  "$ROOT_DIR/templates/project/kit/scripts/governance/check-spec-sync.py"
)
if [[ -f "$ROOT_DIR/scripts/internal/verify.py" ]]; then
  py_targets+=("$ROOT_DIR/scripts/internal/verify.py")
fi
PYTHONPYCACHEPREFIX="$TEST_ROOT/pycache" "$PY_CMD" -m py_compile "${py_targets[@]}" \
  2>"$TEST_ROOT/py-err.out" || { cat "$TEST_ROOT/py-err.out" >&2; syntax_ok=0; }
[[ "$syntax_ok" == 1 ]] && pass syntax-bash-and-python || fail syntax-bash-and-python

# 2. 拒绝在治理仓自身内部初始化 + dry-run 不写入
if bash "$GOV_SCRIPT" project init --target "$ROOT_DIR" >/dev/null 2>&1; then
  fail refuse-self-target
else
  pass refuse-self-target
fi

DRY_DIR="$TEST_ROOT/dry-app"
if bash "$GOV_SCRIPT" project init --target "$DRY_DIR" --dry-run >/dev/null 2>&1 && [[ ! -e "$DRY_DIR" ]]; then
  pass dry-run-no-writes
else
  fail dry-run-no-writes
fi

# 3. 单端初始化 + 既有文件不覆盖 + 与 scripts/gov project sync 字节一致互操作
WS_ROOT="$TEST_ROOT/workspace"
APP_DIR="$WS_ROOT/demo-app"
mkdir -p "$APP_DIR"
printf '# Keep existing README\n' >"$APP_DIR/AGENTS.md"

if bash "$GOV_SCRIPT" project init --target "$APP_DIR" --project-name "DemoApp" >/dev/null &&
   grep -q "Keep existing README" "$APP_DIR/AGENTS.md" &&
   [[ -f "$APP_DIR/CLAUDE.md" && -f "$APP_DIR/.github/CODEOWNERS" && -f "$APP_DIR/AI-GOVERNANCE.md" &&
      -f "$APP_DIR/governance.verify.json" &&
      -f "$APP_DIR/scripts/governance/check-spec-sync.py" && -f "$APP_DIR/scripts/governance/check-commit-attribution.sh" &&
      -f "$APP_DIR/scripts/governance/verify.py" && -f "$APP_DIR/scripts/governance/verify.sh" ]] &&
   bash "$GOV_SCRIPT" project sync --check --root "$WS_ROOT" --repos "demo-app" >/dev/null; then
  pass single-app-init-preserves-existing-and-sync-interop
else
  fail single-app-init-preserves-existing-and-sync-interop
fi

# 已初始化后禁止重复 init
if bash "$GOV_SCRIPT" project init --target "$APP_DIR" >/dev/null 2>&1; then
  fail refuse-repeat-init
else
  pass refuse-repeat-init
fi

# 4. 本地 commit-msg 钩子、install-hooks 保护 Husky、unborn HEAD、Spec-Exempt、scissors、单测豁免、分叉 merge-base、Todo ready-to-close
git -C "$APP_DIR" init -q
git -C "$APP_DIR" config user.name "Alice Dev"
git -C "$APP_DIR" config user.email "alice@example.com"

git -C "$APP_DIR" config --local core.hooksPath ".husky"
if bash "$APP_DIR/scripts/governance/install-hooks.sh" >/dev/null 2>&1; then
  fail install-hooks-protects-existing
else
  bash "$APP_DIR/scripts/governance/install-hooks.sh" --force >/dev/null
  pass install-hooks-protects-existing
fi

mkdir -p "$APP_DIR/src"
printf 'export const v = 1;\n' >"$APP_DIR/src/app.ts"
git -C "$APP_DIR" add .
if git -C "$APP_DIR" commit -q -m "feat: no spec" >/dev/null 2>&1; then
  fail unborn-head-spec-gate
else
  pass unborn-head-spec-gate
fi

cat >"$TEST_ROOT/scissors.txt" <<'EOF'
feat: try fake exempt in diff
# ------------------------ >8 ------------------------
Spec-Exempt: L1-bug | reason=fake
EOF
if "$PY_CMD" "$APP_DIR/scripts/governance/check-spec-sync.py" --root "$APP_DIR" --staged --message "$TEST_ROOT/scissors.txt" >/dev/null 2>&1; then
  fail scissors-bypass-blocked
else
  pass scissors-bypass-blocked
fi

mkdir -p "$APP_DIR/docs/specs/Core"
printf '# Core\n' >"$APP_DIR/docs/specs/Core/init.md"
git -C "$APP_DIR" add docs/specs/Core/init.md
git -C "$APP_DIR" commit -q -m "feat: bootstrap core" && pass initial-commit-with-spec || fail initial-commit-with-spec

printf 'export const v2 = 2;\n' >>"$APP_DIR/src/app.ts"
git -C "$APP_DIR" add src/app.ts
git -C "$APP_DIR" commit -q -m $'fix: null guard\n\nSpec-Exempt: L1-bug | reason=restore spec' && pass l1-bugfix-spec-exempt || fail l1-bugfix-spec-exempt

printf 'export const t = 1;\n' >"$APP_DIR/src/app.test.ts"
git -C "$APP_DIR" add src/app.test.ts
git -C "$APP_DIR" commit -q -m "test: add unit test" && pass test-file-exempt || fail test-file-exempt

MAIN_BRANCH="$(git -C "$APP_DIR" branch --show-current)"
git -C "$APP_DIR" checkout -q -b feature-doc
printf '# readme\n' >"$APP_DIR/README.md"
git -C "$APP_DIR" add README.md
git -C "$APP_DIR" commit -q -m "docs: readme"

git -C "$APP_DIR" checkout -q "$MAIN_BRANCH"
printf 'export const m = 1;\n' >"$APP_DIR/src/main_only.ts"
git -C "$APP_DIR" add src/main_only.ts
git -C "$APP_DIR" commit -q -m $'fix: main hotfix\n\nSpec-Exempt: L1-bug | reason=hotfix'

if "$PY_CMD" "$APP_DIR/scripts/governance/check-spec-sync.py" --root "$APP_DIR" --range "${MAIN_BRANCH}..feature-doc" >/dev/null; then
  pass diverged-pr-merge-base-range
else
  fail diverged-pr-merge-base-range
fi

cat >"$APP_DIR/docs/todos/001.md" <<'EOF'
# Task
- **Status**: `in-progress`
- [ ] wip
EOF
git -C "$APP_DIR" add docs/todos/001.md
"$PY_CMD" "$APP_DIR/scripts/governance/check-spec-sync.py" --root "$APP_DIR" --staged >/dev/null && pass todo-in-progress-passes || fail todo-in-progress-passes

sed 's/in-progress/ready-to-close/' "$APP_DIR/docs/todos/001.md" >"$APP_DIR/docs/todos/001.tmp"
mv "$APP_DIR/docs/todos/001.tmp" "$APP_DIR/docs/todos/001.md"
git -C "$APP_DIR" add docs/todos/001.md
if "$PY_CMD" "$APP_DIR/scripts/governance/check-spec-sync.py" --root "$APP_DIR" --staged >/dev/null 2>&1; then
  fail todo-ready-to-close-blocks
else
  pass todo-ready-to-close-blocks
fi

# 4.5 项目本地 verify 入口（doctor 退出 0、未配置占位 profile 拒绝假通过、配置真实 V1 sync 后端到端通过）
if (cd "$APP_DIR" && bash "$APP_DIR/scripts/governance/verify.sh" doctor) >/dev/null 2>&1; then
  pass verify-doctor-exits-zero
else
  fail verify-doctor-exits-zero
fi

if (cd "$APP_DIR" && bash "$APP_DIR/scripts/governance/verify.sh" submit --profile fast-check --json) >/dev/null 2>&1; then
  fail verify-unconfigured-profile-fails-closed
else
  pass verify-unconfigured-profile-fails-closed
fi

"$PY_CMD" - "$APP_DIR/governance.verify.json" <<'PY'
import json, sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
cfg["profiles"]["fast-check"]["configured"] = True
cfg["profiles"]["fast-check"]["command"] = [sys.executable, "-c", "print('ok')"]
cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY

if (cd "$APP_DIR" && bash "$APP_DIR/scripts/governance/verify.sh" submit --profile fast-check --json) >"$TEST_ROOT/verify-sync.json" 2>"$TEST_ROOT/verify-sync.err" &&
   "$PY_CMD" - "$TEST_ROOT/verify-sync.json" <<'PY'
import json, sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert isinstance(data, dict), f"expected JSON object, got {type(data)}"
assert data["exit_code"] == 0, f"unexpected exit_code: {data.get('exit_code')}"
assert data["state"] == "passed", f"unexpected state: {data.get('state')}"
assert data["evidence_trust"] == "local_dev", f"unexpected evidence_trust: {data.get('evidence_trust')}"
PY
then
  pass verify-configured-v1-sync-submit
else
  cat "$TEST_ROOT/verify-sync.err" >&2 || true
  cat "$TEST_ROOT/verify-sync.json" >&2 || true
  fail verify-configured-v1-sync-submit
fi

# 5. 多端 Monorepo（--apps、根多端路由表、--add-app、重叠校验、按端 Spec 隔离、共享契约、锁文件与 Markdown 排除）
MONO_DIR="$TEST_ROOT/test-project"
if bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --project-name "test-project" \
     --apps "test-project-backend,test-project-client-ios,test-project-admin" >/dev/null &&
   grep -q 'test-project-client-ios/AGENTS.md' "$MONO_DIR/AGENTS.md" &&
   grep -q 'verify.sh' "$MONO_DIR/test-project-backend/AGENTS.md" &&
   [[ -f "$MONO_DIR/docs/overview.md" && -f "$MONO_DIR/docs/contracts/README.md" &&
      -f "$MONO_DIR/governance.verify.json" &&
      -f "$MONO_DIR/scripts/governance/verify.py" && -f "$MONO_DIR/scripts/governance/verify.sh" &&
      -f "$MONO_DIR/test-project-backend/AGENTS.md" && -f "$MONO_DIR/test-project-client-ios/CLAUDE.md" &&
      -f "$MONO_DIR/test-project-admin/docs/architecture/tech-stack.md" ]] &&
   "$PY_CMD" - "$MONO_DIR/governance.verify.json" <<'PY'
import json, sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
profiles = cfg["profiles"]
assert "fast-check" not in profiles and "heavy-build" not in profiles, profiles.keys()
for app in ("test-project-backend", "test-project-client-ios", "test-project-admin"):
    fast = profiles[f"{app}-fast"]
    heavy = profiles[f"{app}-heavy"]
    assert fast["tier"] == "V1" and fast["mode"] == "sync" and fast["configured"] is False and fast["cwd"] == app
    assert heavy["tier"] == "V3" and heavy["mode"] == "async" and heavy["configured"] is False and heavy["cwd"] == app
    assert heavy["preserveUntrackedPaths"] == [f"{app}/DerivedData", f"{app}/.build", f"{app}/target"]
PY
then
  pass monorepo-init-and-root-routing-table
else
  fail monorepo-init-and-root-routing-table
fi

# 模拟用户自定义已有 profile，确认 --add-app 保留自定义项、正确清洗嵌套路径并拦截 slug 冲突
"$PY_CMD" - "$MONO_DIR/governance.verify.json" <<'PY'
import json, sys
from pathlib import Path

p = Path(sys.argv[1])
cfg = json.loads(p.read_text(encoding="utf-8"))
cfg["profiles"]["test-project-backend-fast"]["configured"] = True
cfg["profiles"]["test-project-backend-fast"]["command"] = ["echo", "custom-backend-fast"]
cfg["profiles"]["custom-smoke"] = {
    "tier": "V1",
    "mode": "sync",
    "configured": True,
    "cwd": ".",
    "command": ["echo", "custom-smoke"],
    "timeoutSeconds": 30,
}
p.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY

if bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --add-app "test-project-frontend,apps/mobile" --dry-run >/dev/null &&
   [[ ! -e "$MONO_DIR/test-project-frontend" && ! -e "$MONO_DIR/apps/mobile" ]] &&
   ! grep -q 'apps-mobile-fast' "$MONO_DIR/governance.verify.json" &&
   bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --add-app "test-project-frontend,apps/mobile" >/dev/null &&
   [[ -f "$MONO_DIR/test-project-frontend/AGENTS.md" && -f "$MONO_DIR/apps/mobile/AGENTS.md" ]] &&
   grep -q 'apps-mobile-fast' "$MONO_DIR/apps/mobile/AGENTS.md" &&
   "$PY_CMD" - "$MONO_DIR/governance.verify.json" <<'PY' &&
import json, sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
profiles = cfg["profiles"]
assert profiles["test-project-backend-fast"]["configured"] is True
assert profiles["test-project-backend-fast"]["command"] == ["echo", "custom-backend-fast"]
assert profiles["custom-smoke"]["command"] == ["echo", "custom-smoke"]
assert profiles["test-project-frontend-fast"]["cwd"] == "test-project-frontend"
assert profiles["test-project-frontend-heavy"]["cwd"] == "test-project-frontend"
assert profiles["apps-mobile-fast"]["cwd"] == "apps/mobile" and profiles["apps-mobile-fast"]["configured"] is False
assert profiles["apps-mobile-heavy"]["cwd"] == "apps/mobile" and profiles["apps-mobile-heavy"]["configured"] is False
assert profiles["apps-mobile-heavy"]["preserveUntrackedPaths"] == [
    "apps/mobile/DerivedData",
    "apps/mobile/.build",
    "apps/mobile/target",
]
PY
   ! bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --add-app "test-project-backend/sub" >/dev/null 2>&1 &&
   ! bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --add-app "test-project-frontend" >/dev/null 2>&1 &&
   ! bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --add-app "apps-mobile" >/dev/null 2>&1; then
  pass monorepo-add-app-and-overlap-guards
else
  fail monorepo-add-app-and-overlap-guards
fi

# 兼容旧版（v3.3.0）仓库：缺失 governance.verify.json / verify.py / verify.sh 时 --add-app 不崩溃且自动补齐（尊重 --dry-run 且不覆盖既有文件）
LEGACY_DIR="$TEST_ROOT/legacy-monorepo"
bash "$GOV_SCRIPT" project init --target "$LEGACY_DIR" --project-name "legacy-mono" --apps "svc-api" >/dev/null
printf '\n<!-- preserve-legacy-svc-api -->\n' >>"$LEGACY_DIR/svc-api/AGENTS.md"
rm -f "$LEGACY_DIR/governance.verify.json" "$LEGACY_DIR/scripts/governance/verify.py" "$LEGACY_DIR/scripts/governance/verify.sh"

if bash "$GOV_SCRIPT" project init --target "$LEGACY_DIR" --add-app "apps/mobile" --dry-run >/dev/null &&
   [[ ! -e "$LEGACY_DIR/governance.verify.json" && ! -e "$LEGACY_DIR/scripts/governance/verify.py" &&
      ! -e "$LEGACY_DIR/scripts/governance/verify.sh" && ! -e "$LEGACY_DIR/apps/mobile" ]] &&
   bash "$GOV_SCRIPT" project init --target "$LEGACY_DIR" --add-app "apps/mobile" >/dev/null &&
   [[ -f "$LEGACY_DIR/governance.verify.json" && -f "$LEGACY_DIR/scripts/governance/verify.py" &&
      -f "$LEGACY_DIR/scripts/governance/verify.sh" && -f "$LEGACY_DIR/apps/mobile/AGENTS.md" ]] &&
   grep -q 'preserve-legacy-svc-api' "$LEGACY_DIR/svc-api/AGENTS.md" &&
   "$PY_CMD" - "$LEGACY_DIR/governance.verify.json" <<'PY'
import json, sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
profiles = cfg["profiles"]
assert "svc-api-fast" in profiles and profiles["svc-api-fast"]["cwd"] == "svc-api"
assert "svc-api-heavy" in profiles and profiles["svc-api-heavy"]["cwd"] == "svc-api"
assert "apps-mobile-fast" in profiles and profiles["apps-mobile-fast"]["cwd"] == "apps/mobile"
assert "apps-mobile-heavy" in profiles and profiles["apps-mobile-heavy"]["cwd"] == "apps/mobile"
PY
then
  pass legacy-repo-add-app-backfills-verify
else
  fail legacy-repo-add-app-backfills-verify
fi

# 现有单端可独立接入验证器，保留项目级文件和团队 CI。
MIGRATION_DIR="$TEST_ROOT/existing app"
mkdir -p "$MIGRATION_DIR/.github/workflows" "$MIGRATION_DIR/src"
git -C "$MIGRATION_DIR" init -q
printf '{"layout":"single","apps":[]}\n' >"$MIGRATION_DIR/governance.config.json"
printf 'name: Existing project CI\n' >"$MIGRATION_DIR/.github/workflows/ci.yml"
cp "$MIGRATION_DIR/governance.config.json" "$TEST_ROOT/original-governance.json"
cp "$MIGRATION_DIR/.github/workflows/ci.yml" "$TEST_ROOT/original-workflow.yml"

if bash "$GOV_SCRIPT" project verify --target "$MIGRATION_DIR" --dry-run >"$TEST_ROOT/verify-plan.out" &&
   grep -Fq '[dry-run] 安装 scripts/governance/verify.py' "$TEST_ROOT/verify-plan.out" &&
   [[ ! -e "$MIGRATION_DIR/governance.verify.json" && ! -e "$MIGRATION_DIR/scripts" ]] &&
   bash "$GOV_SCRIPT" project verify --target "$MIGRATION_DIR" >/dev/null &&
   cmp -s "$MIGRATION_DIR/governance.config.json" "$TEST_ROOT/original-governance.json" &&
   cmp -s "$MIGRATION_DIR/.github/workflows/ci.yml" "$TEST_ROOT/original-workflow.yml" &&
   [[ ! -e "$MIGRATION_DIR/AGENTS.md" ]] &&
   (cd "$MIGRATION_DIR" && bash scripts/governance/verify.sh doctor --json) >"$TEST_ROOT/migration-doctor.json" &&
   "$PY_CMD" - "$MIGRATION_DIR/governance.verify.json" "$TEST_ROOT/migration-doctor.json" <<'PY'
import json, sys
from pathlib import Path

config, doctor = (json.loads(Path(path).read_text(encoding="utf-8")) for path in sys.argv[1:])
assert set(config["profiles"]) == {"fast-check", "heavy-build"}
assert all(profile["configured"] is False for profile in config["profiles"].values())
assert doctor["ok"] is True
PY
then
  pass project-verify-install-existing-single-app
else
  fail project-verify-install-existing-single-app
fi

verify_entry="$MIGRATION_DIR/scripts/governance/verify.py"
verify_launcher="$MIGRATION_DIR/scripts/governance/verify.sh"
printf '\n# Customized project launcher\n' >>"$verify_launcher"
printf '\n# Previous verifier source\n' >>"$verify_entry"
cp "$verify_entry" "$TEST_ROOT/previous-verifier.py"
cp "$verify_launcher" "$TEST_ROOT/custom-launcher.sh"
printf '{"schemaVersion":1,"profiles":{}}\n' >"$MIGRATION_DIR/governance.verify.json"
cp "$MIGRATION_DIR/governance.verify.json" "$TEST_ROOT/custom-verify-config.json"

if ! bash "$GOV_SCRIPT" project verify --target "$MIGRATION_DIR" >"$TEST_ROOT/verify-denied.out" 2>&1 &&
   grep -Fq -- '--replace-verifier' "$TEST_ROOT/verify-denied.out" &&
   cmp -s "$verify_entry" "$TEST_ROOT/previous-verifier.py" &&
   bash "$GOV_SCRIPT" project verify --target "$MIGRATION_DIR" --replace-verifier --dry-run >"$TEST_ROOT/verify-replace-plan.out" &&
   grep -Fq '[dry-run] 替换 scripts/governance/verify.py' "$TEST_ROOT/verify-replace-plan.out" &&
   cmp -s "$verify_entry" "$TEST_ROOT/previous-verifier.py" &&
   bash "$GOV_SCRIPT" project verify --target "$MIGRATION_DIR" --replace-verifier >"$TEST_ROOT/verify-upgrade.out" &&
   cmp -s "$verify_entry" "$ROOT_DIR/scripts/internal/verify.py" &&
   cmp -s "$verify_launcher" "$TEST_ROOT/custom-launcher.sh" &&
   cmp -s "$MIGRATION_DIR/governance.verify.json" "$TEST_ROOT/custom-verify-config.json" &&
   grep -Fq '保留自定义入口 scripts/governance/verify.sh' "$TEST_ROOT/verify-upgrade.out" &&
   bash "$GOV_SCRIPT" project verify --target "$MIGRATION_DIR" | grep -Fq '验证器文件无需更新'; then
  pass project-verify-upgrade-and-preserve-config
else
  fail project-verify-upgrade-and-preserve-config
fi

# 所有目标预检完成后才开始写入，且禁止选中子目录或治理源仓本身。
BLOCKED_DIR="$TEST_ROOT/verify-blocked"
mkdir -p "$BLOCKED_DIR/scripts/governance/verify.sh"
git -C "$BLOCKED_DIR" init -q
if ! bash "$GOV_SCRIPT" project verify --target "$BLOCKED_DIR" --replace-verifier >/dev/null 2>&1 &&
   [[ ! -e "$BLOCKED_DIR/governance.verify.json" && ! -e "$BLOCKED_DIR/scripts/governance/verify.py" ]] &&
   ! bash "$GOV_SCRIPT" project verify --target "$MIGRATION_DIR/src" >/dev/null 2>&1 &&
   ! bash "$GOV_SCRIPT" project verify --target "$ROOT_DIR" >/dev/null 2>&1; then
  pass project-verify-rejects-unsafe-targets-before-writes
else
  fail project-verify-rejects-unsafe-targets-before-writes
fi

MIGRATION_MONO="$TEST_ROOT/existing-monorepo"
mkdir -p "$MIGRATION_MONO/apps/mobile"
git -C "$MIGRATION_MONO" init -q
printf '{"layout":"monorepo","apps":[{"root":"apps/mobile"}]}\n' >"$MIGRATION_MONO/governance.config.json"
if bash "$GOV_SCRIPT" project verify --target "$MIGRATION_MONO" >/dev/null &&
   "$PY_CMD" - "$MIGRATION_MONO/governance.verify.json" <<'PY'
import json, sys
from pathlib import Path

profiles = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["profiles"]
assert set(profiles) == {"apps-mobile-fast", "apps-mobile-heavy"}
assert all(profile["cwd"] == "apps/mobile" and not profile["configured"] for profile in profiles.values())
PY
then
  pass project-verify-preserves-monorepo-profile-layout
else
  fail project-verify-preserves-monorepo-profile-layout
fi

git -C "$MONO_DIR" init -q
git -C "$MONO_DIR" config user.name "Alice Dev"
git -C "$MONO_DIR" config user.email "alice@example.com"
mkdir -p "$MONO_DIR/docs/specs/Core"
printf '# Shared\n' >"$MONO_DIR/docs/specs/Core/init.md"
git -C "$MONO_DIR" add .
git -C "$MONO_DIR" commit -q -m "feat: init monorepo"

# 锁文件与子端 README 不触发 Spec 门禁
printf '{}\n' >"$MONO_DIR/test-project-admin/package-lock.json"
printf '# Admin\n' >"$MONO_DIR/test-project-admin/README.md"
git -C "$MONO_DIR" add test-project-admin/package-lock.json test-project-admin/README.md
"$PY_CMD" "$MONO_DIR/scripts/governance/check-spec-sync.py" --root "$MONO_DIR" --staged >/dev/null && pass monorepo-lockfile-and-readme-excluded || fail monorepo-lockfile-and-readme-excluded
git -C "$MONO_DIR" reset -q HEAD

# 双端同时改代码：仅改 backend 端内 Spec 应拦截 ios；改顶层 docs/contracts/ 放行
mkdir -p "$MONO_DIR/test-project-backend/src" "$MONO_DIR/test-project-client-ios/Sources" "$MONO_DIR/test-project-backend/docs/specs/Order"
printf 'public class Order {}\n' >"$MONO_DIR/test-project-backend/src/Order.java"
printf 'public struct Home {}\n' >"$MONO_DIR/test-project-client-ios/Sources/Home.swift"
printf '# Backend Order\n' >"$MONO_DIR/test-project-backend/docs/specs/Order/o.md"
git -C "$MONO_DIR" add test-project-backend/src/Order.java test-project-client-ios/Sources/Home.swift test-project-backend/docs/specs/Order/o.md
if "$PY_CMD" "$MONO_DIR/scripts/governance/check-spec-sync.py" --root "$MONO_DIR" --staged >/dev/null 2>&1; then
  fail monorepo-per-scope-spec-isolation
else
  printf '{"openapi":"3.1.0"}\n' >"$MONO_DIR/docs/contracts/openapi.json"
  git -C "$MONO_DIR" add docs/contracts/openapi.json
  "$PY_CMD" "$MONO_DIR/scripts/governance/check-spec-sync.py" --root "$MONO_DIR" --staged >/dev/null && pass monorepo-per-scope-spec-isolation-and-shared-contract || fail monorepo-per-scope-spec-isolation-and-shared-contract
fi

if (( failures > 0 )); then
  printf '%d init-project-governance test(s) failed.\n' "$failures" >&2
  exit 1
fi
printf 'All init-project-governance tests passed.\n'
