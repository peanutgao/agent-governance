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
TEST_ROOT="$(mktemp -d "$TMP_BASE/agents-governance-kit-test.XXXXXX")"
VERIFY_STATE_DIR="$TEST_ROOT/verify-state"
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) VERIFY_STATE_DIR="$(cygpath -w "$VERIFY_STATE_DIR")" ;;
esac
export AGENTS_GOVERNANCE_VERIFY_STATE_DIR="$VERIFY_STATE_DIR"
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
  "$ROOT_DIR/templates/project/kit/scripts/governance/check-doc-links.py"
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
   grep -Fxq '@AGENTS.md' "$APP_DIR/CLAUDE.md" &&
   [[ -f "$APP_DIR/.github/CODEOWNERS" && -f "$APP_DIR/AI-GOVERNANCE.md" &&
      -f "$APP_DIR/.claude/settings.json" && -f "$APP_DIR/governance.verify.json" &&
      -f "$APP_DIR/scripts/governance/check-spec-sync.py" && -f "$APP_DIR/scripts/governance/check-doc-links.py" &&
      -f "$APP_DIR/scripts/governance/check-commit-attribution.sh" && -f "$APP_DIR/scripts/governance/run-ci-gate.sh" &&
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

# 项目名必须可从 JSON 原样读回，单端与多端采用相同编码。
quoted_name='Demo "Pro" \ Lab'
for layout in single multi; do
  named_dir="$TEST_ROOT/quoted-$layout"
  apps=""
  [[ "$layout" == single ]] || apps="api"
  if bash "$GOV_SCRIPT" project init --target "$named_dir" --project-name "$quoted_name" --apps "$apps" >/dev/null &&
    "$PY_CMD" -c 'import json, sys; assert json.load(open(sys.argv[1], encoding="utf-8"))["projectName"] == sys.argv[2]' \
      "$named_dir/governance.config.json" "$quoted_name"; then
    pass "project-name-json-$layout"
  else
    fail "project-name-json-$layout"
  fi
done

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

# install-hooks 不得静默让 .git/hooks 中已生效的钩子失效，也不得把未暂存内容带进索引。
hooks_repo="$TEST_ROOT/hooks-repo"
mkdir -p "$hooks_repo/.githooks" "$hooks_repo/scripts/governance"
cp "$ROOT_DIR/templates/project/kit/.githooks/commit-msg" "$hooks_repo/.githooks/"
cp "$ROOT_DIR/templates/project/kit/scripts/governance/install-hooks.sh" \
  "$ROOT_DIR/templates/project/kit/scripts/governance/verify.sh" "$hooks_repo/scripts/governance/"
chmod -x "$hooks_repo/.githooks/commit-msg" "$hooks_repo/scripts/governance/"*.sh
hooks_git() { GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 git -C "$hooks_repo" "$@"; }
hooks_install() { GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 bash "$hooks_repo/scripts/governance/install-hooks.sh" "$@"; }
hooks_git init -q
mkdir -p "$hooks_repo/nested/scripts/governance"
cp "$hooks_repo/scripts/governance/install-hooks.sh" "$hooks_repo/nested/scripts/governance/"
if bash "$hooks_repo/nested/scripts/governance/install-hooks.sh" --force >/dev/null 2>&1 ||
   [[ -n "$(hooks_git config --local --get core.hooksPath || true)" ]]; then
  fail install-hooks-refuses-parent-repo
else
  pass install-hooks-refuses-parent-repo
fi
mv "$hooks_repo/.githooks/commit-msg" "$hooks_repo/.githooks/other"
if hooks_install --force >/dev/null 2>&1 || [[ -n "$(hooks_git config --local --get core.hooksPath || true)" ]]; then
  fail install-hooks-refuses-missing-hook
else
  pass install-hooks-refuses-missing-hook
fi
mv "$hooks_repo/.githooks/other" "$hooks_repo/.githooks/commit-msg"
hooks_git config user.name "Alice Dev"
hooks_git config user.email "alice@example.com"
hooks_git add -A
hooks_git -c core.hooksPath=/dev/null commit -q -m "chore: init"
printf '# staged\n' >>"$hooks_repo/scripts/governance/verify.sh"
hooks_git add scripts/governance/verify.sh
staged_blob="$(hooks_git rev-parse :scripts/governance/verify.sh)"
printf '# unstaged\n' >>"$hooks_repo/scripts/governance/verify.sh"

hooks_dir="$(hooks_git rev-parse --git-path hooks)"
[[ "$hooks_dir" == /* ]] || hooks_dir="$hooks_repo/$hooks_dir"
mkdir -p "$hooks_dir"
printf '#!/bin/sh\nexit 0\n' >"$hooks_dir/pre-commit"
chmod +x "$hooks_dir/pre-commit"
if hooks_install >/dev/null 2>&1 || [[ -n "$(hooks_git config --get core.hooksPath || true)" ]]; then
  fail install-hooks-protects-active-git-hooks
else
  pass install-hooks-protects-active-git-hooks
fi

rm -f "$hooks_dir/pre-commit"
hooks_install >/dev/null
read -r idx_mode idx_blob _ < <(hooks_git ls-files -s -- scripts/governance/verify.sh)
if [[ "$(hooks_git config --get core.hooksPath)" == ".githooks" && "$idx_blob" == "$staged_blob" && "$idx_mode" == 100755 ]]; then
  pass install-hooks-preserves-staged-content
else
  fail install-hooks-preserves-staged-content "mode=$idx_mode blob=$idx_blob expected=$staged_blob"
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
cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY

if ! (cd "$APP_DIR" && bash scripts/governance/verify.sh submit --profile fast-check --json) >"$TEST_ROOT/empty-command.out" 2>&1 &&
   grep -Fq 'profiles.fast-check.command' "$TEST_ROOT/empty-command.out"; then
  pass verify-configured-without-real-command
else
  fail verify-configured-without-real-command
fi

"$PY_CMD" - "$APP_DIR/governance.verify.json" <<'PY'
import json, sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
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
   grep -Fxq '@AGENTS.md' "$MONO_DIR/CLAUDE.md" &&
   grep -Fxq '@AGENTS.md' "$MONO_DIR/test-project-client-ios/CLAUDE.md" &&
   [[ -f "$MONO_DIR/docs/overview.md" && -f "$MONO_DIR/docs/contracts/README.md" &&
      -f "$MONO_DIR/governance.verify.json" &&
      -f "$MONO_DIR/scripts/governance/verify.py" && -f "$MONO_DIR/scripts/governance/verify.sh" &&
      -f "$MONO_DIR/test-project-backend/AGENTS.md" && -f "$MONO_DIR/test-project-client-ios/AGENTS.md" &&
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
    assert fast["command"] == heavy["command"] == []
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
cfg["profiles"]["web-fast"] = {"cwd": "api", "tier": "V1", "command": ["echo", "wrong-app"]}
cfg["profiles"]["ios-heavy"] = {"cwd": "ios", "tier": "V1", "command": ["echo", "wrong-tier"]}
cfg["profiles"]["test-project-frontend-fast"] = {
    "cwd": "./test-project-frontend/", "tier": "V1", "mode": "sync", "configured": True,
    "command": ["echo", "custom-frontend-fast"],
}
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

cp "$MONO_DIR/governance.verify.json" "$TEST_ROOT/before-verify.json"
cp "$MONO_DIR/governance.config.json" "$TEST_ROOT/before-config.json"
for app in web ios; do
  if ! bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --add-app "$app" >"$TEST_ROOT/profile-conflict" 2>&1 &&
     grep -q "$app-" "$TEST_ROOT/profile-conflict" && [[ ! -e "$MONO_DIR/$app" ]] &&
     cmp -s "$MONO_DIR/governance.verify.json" "$TEST_ROOT/before-verify.json" &&
     cmp -s "$MONO_DIR/governance.config.json" "$TEST_ROOT/before-config.json"; then
    pass "monorepo-profile-conflict-$app"
  else
    fail "monorepo-profile-conflict-$app"
  fi
done

if bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --add-app "test-project-frontend,apps/mobile" --dry-run >/dev/null &&
   [[ ! -e "$MONO_DIR/test-project-frontend" && ! -e "$MONO_DIR/apps/mobile" ]] &&
   ! grep -q 'apps-mobile-fast' "$MONO_DIR/governance.verify.json" &&
   cmp -s "$MONO_DIR/governance.verify.json" "$TEST_ROOT/before-verify.json" &&
   bash "$GOV_SCRIPT" project init --target "$MONO_DIR" --add-app "test-project-frontend,apps/mobile" >/dev/null &&
   [[ -f "$MONO_DIR/test-project-frontend/AGENTS.md" && -f "$MONO_DIR/apps/mobile/AGENTS.md" ]] &&
   grep -q 'apps-mobile-fast' "$MONO_DIR/apps/mobile/AGENTS.md" &&
   grep -Fxq '@AGENTS.md' "$MONO_DIR/apps/mobile/CLAUDE.md" &&
   "$PY_CMD" - "$MONO_DIR/governance.verify.json" <<'PY' &&
import json, sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
profiles = cfg["profiles"]
assert profiles["test-project-backend-fast"]["configured"] is True
assert profiles["test-project-backend-fast"]["command"] == ["echo", "custom-backend-fast"]
assert profiles["custom-smoke"]["command"] == ["echo", "custom-smoke"]
assert profiles["test-project-frontend-fast"]["cwd"] == "./test-project-frontend/"
assert profiles["test-project-frontend-fast"]["command"] == ["echo", "custom-frontend-fast"]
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

# 5. 项目 CI 新分支首推：检查相对默认分支新增的全部提交，而非只看末尾提交。
if command -v python3 >/dev/null 2>&1; then
  CI_DIR="$TEST_ROOT/ci-app"
  CI_ORIGIN="$TEST_ROOT/ci-origin.git"
  bash "$GOV_SCRIPT" project init --target "$CI_DIR" --project-name "CiApp" >/dev/null
  "$PY_CMD" - "$CI_DIR/.github/workflows/ai-governance.yml" >"$TEST_ROOT/ci-step.sh" <<'PY'
import re, sys
lines = open(sys.argv[1], encoding="utf-8").read().split("\n")
i = next(k for k, l in enumerate(lines) if "name: Verify spec sync & commit attribution" in l)
j = next(k for k in range(i, len(lines)) if re.match(r"\s+run: \|\s*$", lines[k]))
key_indent = len(lines[j]) - len(lines[j].lstrip())
body = []
for line in lines[j + 1:]:
    if line.strip() and len(line) - len(line.lstrip()) <= key_indent:
        break
    body.append(line)
indent = min(len(l) - len(l.lstrip()) for l in body if l.strip())
print("\n".join(l[indent:] for l in body))
PY
  ci_git() { git -C "$CI_DIR" -c core.hooksPath=/dev/null "$@"; }
  ci_push_check() {
    (cd "$CI_DIR" && EVENT_NAME=push PUSH_BEFORE_SHA=0000000000000000000000000000000000000000 \
      PUSH_AFTER_SHA="$(git rev-parse HEAD)" PUSH_DELETED=false PUSH_REF_NAME="$1" DEFAULT_BRANCH=main \
      GITHUB_REPOSITORY= bash "$TEST_ROOT/ci-step.sh") >/dev/null 2>&1
  }
  git init -q --bare "$CI_ORIGIN"
  git -C "$CI_DIR" init -q -b main
  ci_git config user.name "Alice Dev"
  ci_git config user.email "alice@example.com"
  ci_git add -A
  ci_git commit -q -m "chore: scaffold"
  ci_git remote add origin "$CI_ORIGIN"
  ci_git push -q origin main

  ci_git checkout -q -b attribution-in-first-commit main
  mkdir -p "$CI_DIR/docs/notes"
  printf 'note\n' >"$CI_DIR/docs/notes/a.md"
  ci_git add -A
  ci_git commit -q -m $'docs: add note\n\nCo-Authored-By: Helper Bot <bot@example.com>'
  printf '\nmore\n' >>"$CI_DIR/README.md" 2>/dev/null || printf 'more\n' >"$CI_DIR/README.md"
  ci_git add -A
  ci_git commit -q -m "docs: touch readme"
  ci_push_check attribution-in-first-commit && fail ci-new-branch-checks-all-commits-attribution ||
    pass ci-new-branch-checks-all-commits-attribution

  ci_git checkout -q -b spec-in-first-commit main
  mkdir -p "$CI_DIR/src"
  printf 'export const v = 1;\n' >"$CI_DIR/src/app.ts"
  ci_git add -A
  ci_git commit -q -m "feat: add app without spec"
  printf '\nmore\n' >>"$CI_DIR/README.md" 2>/dev/null || printf 'more\n' >"$CI_DIR/README.md"
  ci_git add -A
  ci_git commit -q -m "docs: touch readme"
  ci_push_check spec-in-first-commit && fail ci-new-branch-checks-all-commits-spec ||
    pass ci-new-branch-checks-all-commits-spec

  ci_git checkout -q -b clean-two-commits main
  mkdir -p "$CI_DIR/docs/notes"
  printf 'clean\n' >"$CI_DIR/docs/notes/b.md"
  ci_git add -A
  ci_git commit -q -m "docs: add clean note"
  printf '\nclean\n' >>"$CI_DIR/README.md" 2>/dev/null || printf 'clean\n' >"$CI_DIR/README.md"
  ci_git add -A
  ci_git commit -q -m "docs: touch readme"
  ci_push_check clean-two-commits && pass ci-new-branch-clean-range-passes ||
    fail ci-new-branch-clean-range-passes

  ci_git checkout -q -b no-new-commits main
  ci_push_check no-new-commits && pass ci-new-branch-without-new-commits-passes ||
    fail ci-new-branch-without-new-commits-passes

  # 合并后的 push 检查读取引入该提交的 PR 正文：PR 正文里的豁免在默认分支上同样生效。
  fake_gh_dir="$TEST_ROOT/fake-gh"
  mkdir -p "$fake_gh_dir"
  cat >"$fake_gh_dir/gh" <<'GH'
#!/usr/bin/env bash
[[ "$1" == api && "$2" == "repos/acme/app/commits/$FAKE_GH_SHA/pulls" ]] || exit 1
printf '%s\n' '[{"merged_at":"2026-01-01T00:00:00Z","base":{"repo":{"full_name":"acme/app"},"ref":"main"},"body":"Spec-Exempt: L1-bug | reason=restore approved behavior"}]'
GH
  chmod +x "$fake_gh_dir/gh"
  # 新建项目的默认分支首推：根提交即接入提交，先查根提交，再查其后的范围。
  ci_git checkout -q main
  mkdir -p "$CI_DIR/docs/notes"
  printf 'main note\n' >"$CI_DIR/docs/notes/main.md"
  ci_git add -A
  ci_git commit -q -m "docs: add main note"
  ci_push_check main && pass ci-default-branch-first-push-from-root-adoption ||
    fail ci-default-branch-first-push-from-root-adoption
  merge_before="$(ci_git rev-parse HEAD)"
  ci_git checkout -q -b exempt-in-pr-body main
  mkdir -p "$CI_DIR/src"
  printf 'export const fix = 1;\n' >"$CI_DIR/src/fix.ts"
  ci_git add -A
  ci_git commit -q -m "fix: restore approved behavior"
  ci_git checkout -q main
  ci_git merge -q --no-ff -m "Merge pull request #7 from exempt-in-pr-body" exempt-in-pr-body
  merge_after="$(ci_git rev-parse HEAD)"
  merged_push_check() {
    (cd "$CI_DIR" && EVENT_NAME=push PUSH_BEFORE_SHA="$merge_before" PUSH_AFTER_SHA="$(ci_git rev-parse HEAD)" \
      PUSH_DELETED=false PUSH_REF_NAME=main DEFAULT_BRANCH=main FAKE_GH_SHA="$merge_after" \
      PATH="$fake_gh_dir:$PATH" "$@" bash "$TEST_ROOT/ci-step.sh") >"$TEST_ROOT/ci-merged.out" 2>&1
  }
  merged_push_check env GITHUB_REPOSITORY=acme/app && pass ci-merged-push-reads-pr-body-exempt ||
    fail ci-merged-push-reads-pr-body-exempt
  if ! merged_push_check env GITHUB_REPOSITORY= && grep -q 'src/fix.ts' "$TEST_ROOT/ci-merged.out"; then
    pass ci-merged-push-without-exempt-fails
  else
    fail ci-merged-push-without-exempt-fails
  fi

  # 同次 push 中的另一条提交修改新文件或同一文件时，都不能继承已合并 PR 的正文。
  printf 'export const extra = 2;\n' >"$CI_DIR/src/extra.ts"
  ci_git add src/extra.ts
  ci_git commit -q -m "feat: independent feature"
  if ! merged_push_check env GITHUB_REPOSITORY=acme/app &&
     grep -q 'src/extra.ts' "$TEST_ROOT/ci-merged.out" && ! grep -q 'src/fix.ts' "$TEST_ROOT/ci-merged.out"; then
    pass ci-merged-pr-exemption-scoped-to-pr
  else
    fail ci-merged-pr-exemption-scoped-to-pr
  fi
  printf 'export const fix = 3;\n' >"$CI_DIR/src/fix.ts"
  ci_git add src/fix.ts
  ci_git commit -q -m "feat: new behavior in previously exempt file"
  if ! merged_push_check env GITHUB_REPOSITORY=acme/app && grep -q 'src/fix.ts' "$TEST_ROOT/ci-merged.out"; then
    pass ci-merged-pr-exemption-does-not-follow-file
  else
    fail ci-merged-pr-exemption-does-not-follow-file
  fi

  # 默认分支首推或无共同祖先：接入治理前的历史不受门禁约束，接入后的提交逐个检查。
  LEGACY_DIR="$TEST_ROOT/ci-legacy"
  mkdir -p "$LEGACY_DIR/src"
  legacy_git() { git -C "$LEGACY_DIR" -c core.hooksPath=/dev/null "$@"; }
  legacy_push_check() {
    (cd "$LEGACY_DIR" && EVENT_NAME=push PUSH_BEFORE_SHA=0000000000000000000000000000000000000000 \
      PUSH_AFTER_SHA="$(git rev-parse HEAD)" PUSH_DELETED=false PUSH_REF_NAME=main DEFAULT_BRANCH=main \
      GITHUB_REPOSITORY= bash "$TEST_ROOT/ci-step.sh") >"$TEST_ROOT/ci-legacy.out" 2>&1
  }
  legacy_git init -q -b main
  legacy_git config user.name "Alice Dev"
  legacy_git config user.email "alice@example.com"
  printf 'export const legacy = 1;\n' >"$LEGACY_DIR/src/legacy.ts"
  legacy_git add -A
  legacy_git commit -q -m $'feat: legacy feature before governance\n\nCo-Authored-By: Helper Bot <bot@example.com>'
  bash "$GOV_SCRIPT" project init --target "$LEGACY_DIR" --project-name "Legacy" >/dev/null
  legacy_git add -A
  legacy_git commit -q -m "chore: adopt governance"
  legacy_push_check && pass ci-first-push-skips-pre-governance-history ||
    fail ci-first-push-skips-pre-governance-history
  printf 'export const late = 1;\n' >"$LEGACY_DIR/src/late.ts"
  legacy_git add -A
  legacy_git commit -q -m "feat: governed change without spec"
  if ! legacy_push_check && grep -q 'src/late.ts' "$TEST_ROOT/ci-legacy.out" &&
    ! grep -q 'src/legacy.ts' "$TEST_ROOT/ci-legacy.out"; then
    pass ci-first-push-checks-governed-commits
  else
    fail ci-first-push-checks-governed-commits
  fi
  # 与常规 push 相同的范围语义：同一次推送里后续提交补上的 Spec 覆盖前面的源码改动。
  mkdir -p "$LEGACY_DIR/docs/specs/Late"
  printf '# Late\n' >"$LEGACY_DIR/docs/specs/Late/late.md"
  legacy_git add -A
  legacy_git commit -q -m "docs(spec): describe late"
  legacy_push_check && pass ci-first-push-uses-range-semantics || fail ci-first-push-uses-range-semantics
fi

# 6. Spec 门禁：配置取自被检查改动之前的快照（改动不能关闭自己的门禁）；移出源码目录的重命名仍算源码改动。
SPEC_DIR="$TEST_ROOT/spec-app"
bash "$GOV_SCRIPT" project init --target "$SPEC_DIR" --project-name "SpecApp" >/dev/null
spec_git() { git -C "$SPEC_DIR" -c core.hooksPath=/dev/null "$@"; }
spec_check() { "$PY_CMD" "$SPEC_DIR/scripts/governance/check-spec-sync.py" --root "$SPEC_DIR" "$@" >/dev/null 2>&1; }
disable_spec_gate() {
  "$PY_CMD" - "$SPEC_DIR/governance.config.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p, encoding="utf-8"))
cfg.setdefault("specSync", {})["enabled"] = False
open(p, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
}
git -C "$SPEC_DIR" init -q -b main
spec_git config user.name "Alice Dev"
spec_git config user.email "alice@example.com"
spec_git add -A
spec_git commit -q -m "chore: scaffold"

mkdir -p "$SPEC_DIR/src" "$SPEC_DIR/docs/specs/Mod"
printf 'export const a = 1;\n' >"$SPEC_DIR/src/a.ts"
disable_spec_gate
spec_git add src/a.ts
spec_check --staged && fail spec-gate-ignores-unstaged-config-disable || pass spec-gate-ignores-unstaged-config-disable
spec_git checkout -q -- governance.config.json

disable_spec_gate
spec_git add -A
spec_git commit -q -m "feat: disable gate and add source"
spec_check --range HEAD~1..HEAD && fail spec-gate-change-cannot-disable-itself || pass spec-gate-change-cannot-disable-itself
spec_git revert --no-edit HEAD >/dev/null

mkdir -p "$SPEC_DIR/src" "$SPEC_DIR/docs/specs/Mod"
printf 'export const b = 1;\n' >"$SPEC_DIR/src/b.ts"
printf '# Mod\n' >"$SPEC_DIR/docs/specs/Mod/b.md"
spec_git add -A
spec_git commit -q -m "feat: add b with spec"
spec_check --range HEAD~1..HEAD && pass spec-gate-control-source-with-spec-passes || fail spec-gate-control-source-with-spec-passes

mkdir -p "$SPEC_DIR/tools"
spec_git mv src/b.ts tools/b.ts
spec_git commit -q -m "chore: move b out of src"
spec_check --range HEAD~1..HEAD && fail spec-gate-rename-out-of-source-checked || pass spec-gate-rename-out-of-source-checked

# 删除 Spec 只在源码改动也全是删除时算覆盖。
mkdir -p "$SPEC_DIR/src" "$SPEC_DIR/docs/specs/Mod"
printf 'export const c = 1;\n' >"$SPEC_DIR/src/c.ts"
printf '# C\n' >"$SPEC_DIR/docs/specs/Mod/c.md"
spec_git add -A
spec_git commit -q -m "feat: add c with spec"
printf 'export const c = 2;\n' >"$SPEC_DIR/src/c.ts"
spec_git rm -q docs/specs/Mod/b.md
spec_git commit -q -am "feat: change c and drop an unrelated spec"
spec_check --range HEAD~1..HEAD && fail spec-gate-spec-deletion-not-coverage || pass spec-gate-spec-deletion-not-coverage
spec_git rm -q src/c.ts docs/specs/Mod/c.md
spec_git commit -q -m "feat: remove c together with its spec"
spec_check --range HEAD~1..HEAD && pass spec-gate-feature-removal-with-spec-passes || fail spec-gate-feature-removal-with-spec-passes

# 提交说明里的豁免只覆盖该提交自己的改动。
mkdir -p "$SPEC_DIR/src"
printf 'export const d = 1;\n' >"$SPEC_DIR/src/d.ts"
spec_git add -A
spec_git commit -q -m "feat: add d without spec"
printf 'export const e = 1;\n' >"$SPEC_DIR/src/e.ts"
spec_git add -A
spec_git commit -q -m $'fix: e\n\nSpec-Exempt: L1-bug | reason=restore approved behavior'
spec_check --range HEAD~2..HEAD && fail spec-gate-commit-exempt-scoped-to-commit || pass spec-gate-commit-exempt-scoped-to-commit
spec_check --range HEAD~1..HEAD && pass spec-gate-commit-exempt-covers-own-changes || fail spec-gate-commit-exempt-covers-own-changes
PR_BODY='Spec-Exempt: L1-bug | reason=whole PR is a bug fix' spec_check --range HEAD~2..HEAD &&
  pass spec-gate-pr-body-exempt-covers-range || fail spec-gate-pr-body-exempt-covers-range

# 7. 新增强化：moduleMappings 模块级绑定、archive/ Todo 豁免、--audit-exempt 豁免热点审计、check-doc-links.py 文档与锚点检查。
"$PY_CMD" - "$SPEC_DIR/governance.config.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p, encoding="utf-8"))
cfg.setdefault("specSync", {})["moduleMappings"] = [
    {"source": "src/billing/**", "specs": ["docs/specs/billing", "docs/contracts"]}
]
open(p, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
spec_git add governance.config.json
spec_git commit -q -m "chore: configure billing moduleMappings"

mkdir -p "$SPEC_DIR/src/billing" "$SPEC_DIR/docs/specs/billing" "$SPEC_DIR/docs/specs/other"
printf 'export const fee = 1;\n' >"$SPEC_DIR/src/billing/fee.ts"
printf '# Other\n' >"$SPEC_DIR/docs/specs/other/misc.md"
spec_git add src/billing/fee.ts docs/specs/other/misc.md
spec_check --staged && fail module-mapping-rejects-unrelated-spec || pass module-mapping-rejects-unrelated-spec

# 不能在同一次提交里删掉 moduleMappings 放宽自己的门禁
"$PY_CMD" - "$SPEC_DIR/governance.config.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p, encoding="utf-8"))
cfg["specSync"]["moduleMappings"] = []
open(p, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
spec_git add governance.config.json
spec_check --staged && fail module-mapping-cannot-self-weaken || pass module-mapping-cannot-self-weaken
spec_git checkout -q HEAD -- governance.config.json

spec_git commit -q -m "feat: add billing fee with unrelated spec"
if ! "$PY_CMD" "$SPEC_DIR/scripts/governance/check-spec-sync.py" --root "$SPEC_DIR" --range HEAD~2..HEAD >"$TEST_ROOT/new-mapping.out" 2>&1 &&
   grep -q 'src/billing/fee.ts' "$TEST_ROOT/new-mapping.out"; then
  pass module-mapping-applies-after-config-commit
else
  fail module-mapping-applies-after-config-commit
fi
printf '# Billing\n' >"$SPEC_DIR/docs/specs/billing/fee.md"
spec_git add docs/specs/billing/fee.md
printf 'export const tax = 0;\n' >>"$SPEC_DIR/src/billing/fee.ts"
spec_git add src/billing/fee.ts
spec_check --staged && pass module-mapping-passes-with-matching-spec || fail module-mapping-passes-with-matching-spec
spec_git commit -q -m "feat: complete billing fee with mapped spec"
spec_check --range HEAD~3..HEAD && pass module-mapping-accepts-later-spec || fail module-mapping-accepts-later-spec

printf 'export const fee = 2;\n' >"$SPEC_DIR/src/billing/fee.ts"
spec_git add src/billing/fee.ts
spec_git commit -q -m $'fix: billing rounding\n\nSpec-Exempt: L1-bug | reason=restore rounding rule'
spec_check --range HEAD~1..HEAD && pass module-mapping-allows-valid-exempt || fail module-mapping-allows-valid-exempt

# Todo active/ vs archive/ 生命周期校验
mkdir -p "$SPEC_DIR/docs/todos/active" "$SPEC_DIR/docs/todos/archive"
cat >"$SPEC_DIR/docs/todos/active/task.md" <<'EOF'
# Active Task
- **Status**: `ready-to-close`
- [ ] unfinished item
EOF
spec_git add docs/todos/active/task.md
spec_check --staged && fail todo-active-ready-to-close-blocks || pass todo-active-ready-to-close-blocks
spec_git reset -q HEAD -- docs/todos/active/task.md
rm -f "$SPEC_DIR/docs/todos/active/task.md"

cat >"$SPEC_DIR/docs/todos/archive/old.md" <<'EOF'
# Archived Task
- **Status**: `ready-to-close`
- [ ] historical note
EOF
spec_git add docs/todos/archive/old.md
spec_check --staged && pass todo-archive-skipped || fail todo-archive-skipped
spec_git commit -q -m "docs(todos): archive historical task"

# --audit-exempt 热点统计
if "$PY_CMD" "$SPEC_DIR/scripts/governance/check-spec-sync.py" --root "$SPEC_DIR" --audit-exempt --json >"$TEST_ROOT/audit.json" &&
   "$PY_CMD" - "$TEST_ROOT/audit.json" <<'PY'
import json, sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert data["exemptCommits"] >= 2, data
assert data["byType"].get("L1-bug", 0) >= 2, data
dirs = {h["directory"] for h in data["hotspots"]}
assert "src/billing" in dirs, dirs
PY
then
  pass spec-audit-exempt-reports-hotspots
else
  cat "$TEST_ROOT/audit.json" >&2 || true
  fail spec-audit-exempt-reports-hotspots
fi

# check-doc-links.py：新初始化单端与多端默认通过、校验真实链接/锚点、拦断链/坏锚点、跳过 archive/
DOC_CHECK_SINGLE="$TEST_ROOT/doc-single"
bash "$GOV_SCRIPT" project init --target "$DOC_CHECK_SINGLE" --project-name "DocSingle" >/dev/null
if "$PY_CMD" "$DOC_CHECK_SINGLE/scripts/governance/check-doc-links.py" --root "$DOC_CHECK_SINGLE" --json >"$TEST_ROOT/doc-single.json" &&
   "$PY_CMD" "$MONO_DIR/scripts/governance/check-doc-links.py" --root "$MONO_DIR" --json >"$TEST_ROOT/doc-mono.json" &&
   "$PY_CMD" - "$TEST_ROOT/doc-single.json" "$TEST_ROOT/doc-mono.json" <<'PY'
import json, sys
from pathlib import Path

single = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
mono = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
assert single["ok"] is True and single["refsChecked"] >= 8, single
assert mono["ok"] is True and mono["refsChecked"] >= 20, mono
PY
then
  pass doc-links-fresh-single-and-monorepo-pass
else
  cat "$TEST_ROOT/doc-single.json" >&2 || true
  cat "$TEST_ROOT/doc-mono.json" >&2 || true
  fail doc-links-fresh-single-and-monorepo-pass
fi

mkdir -p "$DOC_CHECK_SINGLE/src/order" "$DOC_CHECK_SINGLE/docs/specs/order" "$DOC_CHECK_SINGLE/docs/todos/archive"
printf 'export const order = 1;\n' >"$DOC_CHECK_SINGLE/src/order/service.ts"
printf 'export const test = 1;\n' >"$DOC_CHECK_SINGLE/src/order/service.test.ts"
cat >"$DOC_CHECK_SINGLE/docs/specs/order/checkout.md" <<'EOF'
# Checkout Spec
- **Status**: `active`
- **Code-Anchors**: `src/order/service.ts`
- **Test-Anchors**: `src/order/service.test.ts`

See [Overview](../../overview.md).
EOF
cat >"$DOC_CHECK_SINGLE/docs/todos/archive/old-link.md" <<'EOF'
# Old Todo
See [Deleted](../../deleted-file.md).
EOF
"$PY_CMD" "$DOC_CHECK_SINGLE/scripts/governance/check-doc-links.py" --root "$DOC_CHECK_SINGLE" >/dev/null &&
  pass doc-links-valid-anchors-and-archive-skip || fail doc-links-valid-anchors-and-archive-skip

cat >>"$DOC_CHECK_SINGLE/docs/specs/order/checkout.md" <<'EOF'
- **Code-Anchors**: `src/order/missing.ts`
See [Broken](../../does-not-exist.md).
EOF
if ! "$PY_CMD" "$DOC_CHECK_SINGLE/scripts/governance/check-doc-links.py" --root "$DOC_CHECK_SINGLE" >"$TEST_ROOT/doc-broken.out" 2>&1 &&
   grep -q 'src/order/missing.ts' "$TEST_ROOT/doc-broken.out" &&
   grep -q 'does-not-exist.md' "$TEST_ROOT/doc-broken.out" &&
   "$PY_CMD" "$DOC_CHECK_SINGLE/scripts/governance/check-doc-links.py" --root "$DOC_CHECK_SINGLE" --list >"$TEST_ROOT/doc-list.out" 2>&1 &&
   grep -q 'MISSING' "$TEST_ROOT/doc-list.out"; then
  pass doc-links-catches-broken-link-and-anchor
else
  cat "$TEST_ROOT/doc-broken.out" >&2 || true
  fail doc-links-catches-broken-link-and-anchor
fi

# 8. 对抗边界回归：占位符防误跳、复杂 Markdown/锚点语法、派生/三方/node_modules 跳过、软链、Monorepo 遮蔽、畸形配置、合并提交绕过、删除+豁免混用、首推自禁用。
ADV_DOC="$TEST_ROOT/adv-doc"
bash "$GOV_SCRIPT" project init --target "$ADV_DOC" --project-name "AdvDoc" --apps "apps/web" >/dev/null
mkdir -p "$ADV_DOC/src/app/(auth)" "$ADV_DOC/src/pkg" "$ADV_DOC/src/order/__tests__" \
  "$ADV_DOC/docs/references" "$ADV_DOC/docs/generated" "$ADV_DOC/docs/node_modules/fake-pkg" \
  "$ADV_DOC/docs/specs/order" "$ADV_DOC/apps/web/src" "$ADV_DOC/apps/web/custom-specs"
printf 'export default 1;\n' >"$ADV_DOC/src/app/(auth)/page.tsx"
printf 'x = 1\n' >"$ADV_DOC/src/pkg/__init__.py"
printf 'test\n' >"$ADV_DOC/src/order/__tests__/ok.test.ts"
printf 'root\n' >"$ADV_DOC/src/index.ts"
printf 'See [Charges](./api/charges.md).\n' >"$ADV_DOC/docs/references/stripe-llms.md"
printf 'See [Generated](./raw.sql).\n' >"$ADV_DOC/docs/generated/schema.md"
printf 'See [Contributing](CONTRIBUTING.md).\n' >"$ADV_DOC/docs/node_modules/fake-pkg/README.md"

cat >"$ADV_DOC/docs/c#-guide.md" <<'EOF'
# C# Guide
EOF
cat >"$ADV_DOC/docs/specs/order/rich.md" <<'EOF'
# Rich Valid Spec
- **Status**: `active`
- **Code-Anchors:** `src/pkg/__init__.py, src/app/(auth)/page.tsx`（核心入口 `calculateFee`） (calls `calculateFee()`)
- **Test-Anchors**: `/src/order/__tests__/ok.test.ts:1:1`, `src/pkg/__init__.py::fn`, `UNVERIFIED`
- **Related Spec**: `../../overview.md`, [Index](../README.md "Spec Index")

See [Auth](../../../src/app/(auth)/page.tsx "Auth Page"), [C#](../../c%23-guide.md#intro), and ``a`b [fake](not-real-inline.md)``.
See [Deep Link](myapp://auth/callback), [WS](wss://api.example.com/ws), and press [Enter](or click Submit).
See [![badge](https://img.shields.io/badge.svg)](../../overview.md).

[^1]: Footnote explaining why idempotency keys expire after 24h.
[Note]: Do not bypass the billing wrapper.
[P0]: Fix rounding edge case before release.

````markdown
```python
[inside-fence](not-real-fence.md)
```
````
EOF

# 仅在真正支持符号链接的 POSIX 环境下测试仓外软链、archive 软链与循环软链（Windows MSYS2 的 ln -s 会退化为普通文件复制）。
OUTSIDE_MD="$TEST_ROOT/outside-doc.md"
printf 'See [Nope](definitely-missing.md).\n' >"$OUTSIDE_MD"
mkdir -p "$ADV_DOC/docs/todos/archive"
printf 'See [ArchivedMissing](missing-archived.md).\n' >"$ADV_DOC/docs/todos/archive/old.md"
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) ;;
  *)
    ln -s "$OUTSIDE_MD" "$ADV_DOC/docs/external-link.md" 2>/dev/null || true
    [[ -L "$ADV_DOC/docs/external-link.md" ]] || rm -f "$ADV_DOC/docs/external-link.md"
    ln -s "$ADV_DOC/docs/todos/archive/old.md" "$ADV_DOC/docs/archived-symlink.md" 2>/dev/null || true
    [[ -L "$ADV_DOC/docs/archived-symlink.md" ]] || rm -f "$ADV_DOC/docs/archived-symlink.md"
    ln -s "loop-b.md" "$ADV_DOC/docs/loop-a.md" 2>/dev/null || true
    ln -s "loop-a.md" "$ADV_DOC/docs/loop-b.md" 2>/dev/null || true
    [[ -L "$ADV_DOC/docs/loop-a.md" && -L "$ADV_DOC/docs/loop-b.md" ]] || rm -f "$ADV_DOC/docs/loop-a.md" "$ADV_DOC/docs/loop-b.md"
    ;;
esac

if "$PY_CMD" "$ADV_DOC/scripts/governance/check-doc-links.py" --root "$ADV_DOC" >"$TEST_ROOT/adv-doc-ok.out" 2>&1; then
  pass doc-links-adversarial-valid-syntax-and-ignores
else
  cat "$TEST_ROOT/adv-doc-ok.out" >&2 || true
  fail doc-links-adversarial-valid-syntax-and-ignores
fi

# 单层 ignoreGlobs（legacy/*.md）不得误剪子目录 legacy/sub/active.md；同时校验 [...slug] 捕获与循环软链不崩 traceback
mkdir -p "$ADV_DOC/docs/specs/legacy/sub"
printf 'See [IgnoredTop](top-missing.md).\n' >"$ADV_DOC/docs/specs/legacy/top.md"
printf 'See [MustCatchSub](sub-missing.md).\n' >"$ADV_DOC/docs/specs/legacy/sub/active.md"
"$PY_CMD" - "$ADV_DOC/governance.config.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p, encoding="utf-8"))
cfg["apps"][0]["specRoots"] = ["apps/web/custom-specs"]
cfg["docLinks"] = {"extraFiles": [], "ignoreGlobs": ["docs/specs/legacy/*.md"]}
open(p, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
cat >"$ADV_DOC/apps/web/custom-specs/web.md" <<'EOF'
# Web Spec
- **Code-Anchors:** `src/bold-colon-missing.ts`
- **Code-Anchors**: `src/index.ts`, src/missing-unbackticked.ts, `src/app/docs/[...slug]/DELETED_PAGE.tsx`
- **Test-Anchors**: `src/order/__tests__/DELETED.test.ts`, `src/routes/$id.tsx`, `src/routes/{id}.tsx`

See [Angle](<../../docs/DELETED ANGLE.md>) and [![badge](https://img.shields.io/badge.svg)](../../docs/DELETED_BADGE.md).
[ref-spec]: ../../docs/DELETED_REF.md
EOF
if ! "$PY_CMD" "$ADV_DOC/scripts/governance/check-doc-links.py" --root "$ADV_DOC" >"$TEST_ROOT/adv-doc-fail.out" 2>&1 &&
   ! grep -q 'Traceback' "$TEST_ROOT/adv-doc-fail.out" &&
   ! grep -q 'top-missing.md' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'sub-missing.md' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'src/bold-colon-missing.ts' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'src/index.ts' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'src/missing-unbackticked.ts' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'DELETED_PAGE.tsx' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'DELETED.test.ts' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q '\$id.tsx' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q '{id}.tsx' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'DELETED ANGLE.md' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'DELETED_BADGE.md' "$TEST_ROOT/adv-doc-fail.out" &&
   grep -q 'DELETED_REF.md' "$TEST_ROOT/adv-doc-fail.out"; then
  pass doc-links-catches-dunder-special-nested-ref-and-shadowing
else
  cat "$TEST_ROOT/adv-doc-fail.out" >&2 || true
  fail doc-links-catches-dunder-special-nested-ref-and-shadowing
fi

# 畸形 docLinks 配置失败关闭（退出 2，无 traceback）
printf '{"docLinks":{"ignoreGlobs":"docs/**"}}\n' >"$ADV_DOC/governance.config.json"
set +e
"$PY_CMD" "$ADV_DOC/scripts/governance/check-doc-links.py" --root "$ADV_DOC" >"$TEST_ROOT/adv-doc-badcfg.out" 2>&1
bad_doc_rc=$?
set -e
if [[ "$bad_doc_rc" -eq 2 ]] && ! grep -q 'Traceback' "$TEST_ROOT/adv-doc-badcfg.out"; then
  pass doc-links-rejects-malformed-config-cleanly
else
  cat "$TEST_ROOT/adv-doc-badcfg.out" >&2 || true
  fail doc-links-rejects-malformed-config-cleanly "rc=$bad_doc_rc"
fi

# check-spec-sync.py 对抗回归：sourceRoots 外映射、显式 README.md 目标、Todo 模板 ready-to-close、正文提及 ready-to-close 不误报、删除+豁免混用、合并提交夹带修改、首推自禁用、Monorepo 审计口径、畸形配置/range
ADV_SPEC="$TEST_ROOT/adv-spec"
bash "$GOV_SCRIPT" project init --target "$ADV_SPEC" --project-name "AdvSpec" --apps "apps/web" >/dev/null
adv_git() { git -C "$ADV_SPEC" -c core.hooksPath=/dev/null "$@"; }
adv_check() { "$PY_CMD" "$ADV_SPEC/scripts/governance/check-spec-sync.py" --root "$ADV_SPEC" "$@" >/dev/null 2>&1; }
"$PY_CMD" - "$ADV_SPEC/governance.config.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p, encoding="utf-8"))
cfg["specSync"]["moduleMappings"] = [
    {"source": "services/pay/**", "specs": ["docs/specs/pay/README.md"]},
    {"source": "src/billing/**", "specs": ["docs/specs/billing"]}
]
open(p, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
git -C "$ADV_SPEC" init -q -b main
adv_git config user.name "Alice Dev"
adv_git config user.email "alice@example.com"
mkdir -p "$ADV_SPEC/src/billing" "$ADV_SPEC/docs/specs/billing" "$ADV_SPEC/docs/specs/pay" "$ADV_SPEC/services/pay" "$ADV_SPEC/apps/web/specs"
printf 'export const old = 1;\n' >"$ADV_SPEC/src/billing/old.ts"
printf 'export const keep = 1;\n' >"$ADV_SPEC/src/billing/keep.ts"
printf '# Old\n' >"$ADV_SPEC/docs/specs/billing/old.md"
printf '# Pay\n' >"$ADV_SPEC/docs/specs/pay/README.md"
adv_git add -A
adv_git commit -q -m "chore: init"

# 1) moduleMappings 超出默认 sourceRoots 依然拦截；显式映射到 README.md 更新后放行
printf 'package pay\n' >"$ADV_SPEC/services/pay/charge.go"
adv_git add services/pay/charge.go
adv_check --staged && fail module-mapping-outside-source-roots-enforced || pass module-mapping-outside-source-roots-enforced
printf 'Updated pay rules\n' >>"$ADV_SPEC/docs/specs/pay/README.md"
adv_git add docs/specs/pay/README.md
adv_check --staged && pass module-mapping-explicit-readme-target-passes || fail module-mapping-explicit-readme-target-passes
adv_git commit -q -m "feat: add pay service with README spec"

# 2) Todo 模板勾选完改 ready-to-close 不自死锁；in-progress 正文提及 ready-to-close 不误报
sed -e 's/in-progress/ready-to-close/' -e 's/- \[ \]/- [x]/g' "$ADV_SPEC/docs/todos/_template.md" >"$ADV_SPEC/docs/todos/real.md"
adv_git add docs/todos/real.md
adv_check --staged && pass todo-template-ready-to-close-no-deadlock || fail todo-template-ready-to-close-no-deadlock
cat >"$ADV_SPEC/docs/todos/prose.md" <<'EOF'
# WIP
- **Status**: `in-progress`
Note: change to `Status: ready-to-close` when finished.
- [ ] still working
EOF
adv_git add docs/todos/prose.md
adv_check --staged && pass todo-prose-ready-to-close-no-false-positive || fail todo-prose-ready-to-close-no-false-positive
adv_git reset -q HEAD -- docs/todos/real.md docs/todos/prose.md
rm -f "$ADV_SPEC/docs/todos/real.md" "$ADV_SPEC/docs/todos/prose.md"

# 3) 删除旧功能+Spec 与同域另一文件走 Commit Spec-Exempt 混在同一 PR 必须通过
base_del="$(adv_git rev-parse HEAD)"
adv_git rm -q src/billing/old.ts docs/specs/billing/old.md
adv_git commit -q -m "feat: remove old billing flow"
printf 'export const keep = 2;\n' >"$ADV_SPEC/src/billing/keep.ts"
adv_git add src/billing/keep.ts
adv_git commit -q -m $'fix: rounding\n\nSpec-Exempt: L1-bug | reason=restore rounding'
adv_check --range "${base_del}..HEAD" && pass spec-delete-plus-commit-exempt-passes || fail spec-delete-plus-commit-exempt-passes

# 4) 合并提交夹带修改已豁免文件不得绕过门禁
base_merge="$(adv_git rev-parse HEAD)"
adv_git checkout -q -b side-exempt
printf 'export const keep = 3;\n' >"$ADV_SPEC/src/billing/keep.ts"
adv_git add src/billing/keep.ts
adv_git commit -q -m $'fix: side fix\n\nSpec-Exempt: L1-bug | reason=side fix'
adv_git checkout -q main
printf 'export const keep = 4;\n' >"$ADV_SPEC/src/billing/keep.ts"
adv_git add src/billing/keep.ts
adv_git commit -q -m $'fix: main fix\n\nSpec-Exempt: L1-bug | reason=main fix'
adv_git merge --no-ff --no-commit side-exempt >/dev/null 2>&1 || true
printf 'export const keep = 999;\n' >"$ADV_SPEC/src/billing/keep.ts"
adv_git add src/billing/keep.ts
adv_git commit -q -m "Merge side-exempt with unexempted edit"
adv_check --range "${base_merge}..HEAD" && fail merge-commit-edit-cannot-inherit-exempt || pass merge-commit-edit-cannot-inherit-exempt

# 5) Monorepo --audit-exempt：排除 apps/web/specs/*.json，文件名不误报为目录，含说明 note
printf '{"openapi":"3.1.0"}\n' >"$ADV_SPEC/apps/web/specs/openapi.json"
printf 'export const web = 1;\n' >"$ADV_SPEC/apps/web/index.ts"
adv_git add apps/web/specs/openapi.json apps/web/index.ts
adv_git commit -q -m $'fix: web entry\n\nSpec-Exempt: L1-bug | reason=entry fix'
if "$PY_CMD" "$ADV_SPEC/scripts/governance/check-spec-sync.py" --root "$ADV_SPEC" --audit-exempt --json >"$TEST_ROOT/adv-audit.json" &&
   "$PY_CMD" - "$TEST_ROOT/adv-audit.json" <<'PY'
import json, sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
dirs = {h["directory"] for h in data["hotspots"]}
assert "apps/web" in dirs, dirs
assert "apps/web/index.ts" not in dirs, dirs
assert "apps/web/specs" not in dirs, dirs
assert "PR" in data.get("note", ""), data
PY
then
  pass audit-exempt-monorepo-bucket-and-spec-exclusion
else
  cat "$TEST_ROOT/adv-audit.json" >&2 || true
  fail audit-exempt-monorepo-bucket-and-spec-exclusion
fi

# 6) 首推接入治理时，同推送后续提交不得自关 enabled=false 绕过门禁
ADOPT_DIR="$TEST_ROOT/adopt-bypass"
mkdir -p "$ADOPT_DIR/src"
git -C "$ADOPT_DIR" init -q -b main
git -C "$ADOPT_DIR" config user.name "Alice Dev"
git -C "$ADOPT_DIR" config user.email "alice@example.com"
printf 'export const pre = 1;\n' >"$ADOPT_DIR/src/pre.ts"
git -C "$ADOPT_DIR" add -A
git -C "$ADOPT_DIR" commit -q -m "feat: pre-governance"
pre_sha="$(git -C "$ADOPT_DIR" rev-parse HEAD)"
bash "$GOV_SCRIPT" project init --target "$ADOPT_DIR" --project-name "Adopt" >/dev/null
git -C "$ADOPT_DIR" add -A
git -C "$ADOPT_DIR" commit -q -m "chore: adopt governance"
"$PY_CMD" - "$ADOPT_DIR/governance.config.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p, encoding="utf-8"))
cfg["specSync"]["enabled"] = False
open(p, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
printf 'export const evil = 1;\n' >"$ADOPT_DIR/src/evil.ts"
git -C "$ADOPT_DIR" add -A
git -C "$ADOPT_DIR" commit -q -m "feat: disable gate in same first push"
if "$PY_CMD" "$ADOPT_DIR/scripts/governance/check-spec-sync.py" --root "$ADOPT_DIR" --range "${pre_sha}..HEAD" >/dev/null 2>&1; then
  fail first-push-cannot-self-disable-governance
else
  pass first-push-cannot-self-disable-governance
fi

# 7) 畸形 --range 与非对象 JSON 干净退出 2
set +e
"$PY_CMD" "$ADV_SPEC/scripts/governance/check-spec-sync.py" --root "$ADV_SPEC" --range "HEAD" >"$TEST_ROOT/bad-range.out" 2>&1
bad_range_rc=$?
set -e
if [[ "$bad_range_rc" -eq 2 ]] && ! grep -q 'Traceback' "$TEST_ROOT/bad-range.out"; then
  pass spec-sync-rejects-bad-range-cleanly
else
  cat "$TEST_ROOT/bad-range.out" >&2 || true
  fail spec-sync-rejects-bad-range-cleanly "rc=$bad_range_rc"
fi

# 8) solo / team 模式初始化、doctor 校验与 CI 防自放宽归属白名单
TEAM_DIR="$TEST_ROOT/team-app"
bash "$GOV_SCRIPT" project init --target "$TEAM_DIR" --project-name "TeamApp" --mode team >/dev/null
git -C "$TEAM_DIR" init -q -b main
git -C "$TEAM_DIR" config user.name "Alice Dev"
git -C "$TEAM_DIR" config user.email "alice@example.com"
git -C "$TEAM_DIR" add -A
git -C "$TEAM_DIR" commit -q -m "chore: init team app"
if "$PY_CMD" "$TEAM_DIR/scripts/governance/verify.py" doctor --repo "$TEAM_DIR" --json >"$TEST_ROOT/team-doctor.json" &&
   "$PY_CMD" - "$TEST_ROOT/team-doctor.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
assert d["ok"] is True, d
g = d["governance"]
assert g["mode"] == "team", g
assert g["required_reviewers"] == 1 and g["allow_self_approval"] is False and g["require_codeowners"] is True, g
assert any("@team-leads" in w for w in d["warnings"]), d["warnings"]
PY
then
  pass team-mode-init-and-doctor-placeholder-warning
else
  cat "$TEST_ROOT/team-doctor.json" >&2 || true
  fail team-mode-init-and-doctor-placeholder-warning
fi

# PR 放宽 commitCheck.allowedBots 并以 AI 身份提交时，run-ci-gate.sh 必须仍拦截；官方 dependabot 提交应放行。
base_team_sha="$(git -C "$TEAM_DIR" rev-parse HEAD)"
git -C "$TEAM_DIR" checkout -q -b dependabot-pr main
printf '# bump\n' >>"$TEAM_DIR/docs/overview.md"
git -C "$TEAM_DIR" add docs/overview.md
git -C "$TEAM_DIR" commit -q --author='dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>' -m "chore(deps): bump foo"
dep_head="$(git -C "$TEAM_DIR" rev-parse HEAD)"
if (cd "$TEAM_DIR" && EVENT_NAME=pull_request PR_BASE_SHA="$base_team_sha" PR_HEAD_SHA="$dep_head" \
    bash scripts/governance/run-ci-gate.sh) >/dev/null 2>&1; then
  pass ci-gate-allows-official-dependabot-pr
else
  fail ci-gate-allows-official-dependabot-pr
fi

git -C "$TEAM_DIR" checkout -q -b self-weaken-attr main
"$PY_CMD" - "$TEAM_DIR/governance.config.json" <<'PY'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p, encoding="utf-8"))
cfg["governance"]["commitCheck"]["allowedBots"].append("noreply@anthropic.com")
open(p, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
git -C "$TEAM_DIR" add governance.config.json
git -C "$TEAM_DIR" commit -q --author='Claude <noreply@anthropic.com>' -m "chore: try self-weakening allowlist"
weaken_head="$(git -C "$TEAM_DIR" rev-parse HEAD)"
if (cd "$TEAM_DIR" && EVENT_NAME=pull_request PR_BASE_SHA="$base_team_sha" PR_HEAD_SHA="$weaken_head" \
    bash scripts/governance/run-ci-gate.sh) >/dev/null 2>&1; then
  fail ci-gate-blocks-self-weakening-attribution-allowlist
else
  pass ci-gate-blocks-self-weakening-attribution-allowlist
fi

if (( failures > 0 )); then
  printf '%d init-project-governance test(s) failed.\n' "$failures" >&2
  exit 1
fi
printf 'All init-project-governance tests passed.\n'
