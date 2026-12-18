#!/usr/bin/env bash
set -euo pipefail

# 隔离宿主机环境变量，避免外部工具目录配置或保留策略污染测试夹具。
unset CLAUDE_CONFIG_DIR PI_CODING_AGENT_DIR XDG_CONFIG_HOME OPENCODE_CONFIG_DIR \
  DSH_HOME WORKBUDDY_CONFIG_DIR ZCODE_HOME OMP_PROFILE PI_PROFILE PI_CONFIG_DIR \
  AGENTS_GOVERNANCE_ALLOW_EXTERNAL_TARGETS AGENTS_GOVERNANCE_BACKUP_KEEP \
  AGENTS_GOVERNANCE_PINNED_TAG AGENTS_GOVERNANCE_MODE AGENTS_GOVERNANCE_VERSION

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_BASE="${TMPDIR:-/tmp}"
TMP_BASE="${TMP_BASE%/}"
TEST_ROOT="$(mktemp -d "$TMP_BASE/agents-governance-distribute.XXXXXX")"
native_windows=0
case "$(uname -s)" in
  MINGW*|MSYS*)
    native_windows=1
    TEST_ROOT="$(cygpath -u "$(cygpath -w "$TEST_ROOT")")"
    ;;
esac

cleanup() {
  rm -rf "$TEST_ROOT"
}
trap cleanup EXIT

failures=0

with_home() {
  local home="$1"
  shift
  if [[ "$native_windows" == 1 ]]; then
    local win_home
    win_home="$(cygpath -w "$home")"
    HOME="$home" USERPROFILE="$win_home" "$@"
  else
    HOME="$home" "$@"
  fi
}

make_fixture() {
  local name="$1"
  local repo="$TEST_ROOT/$name/repo"

  mkdir -p "$repo/global" "$repo/.github" "$repo/.githooks" "$repo/scripts/internal" "$repo/tests" "$repo/templates/project" "$repo/skills/local/ys-ai-change-flow/references"
  git init -q "$repo"
  git -C "$repo" config user.name "Joseph Koh"
  git -C "$repo" config user.email "joseph@example.com"
  git -C "$repo" config commit.gpgsign false
  mkdir -p "$TEST_ROOT/empty-hooks"
  git -C "$repo" config core.hooksPath "$TEST_ROOT/empty-hooks"

  printf 'global rules v1\n' >"$repo/global/AGENTS.md"
  printf 'skill flow v1\n' >"$repo/skills/local/ys-ai-change-flow/references/full-flow.md"
  printf 'owners\n' >"$repo/.github/CODEOWNERS"
  printf 'hook\n' >"$repo/.githooks/commit-msg"
  printf 'readme\n' >"$repo/README.md"
  printf 'onboarding\n' >"$repo/onboarding.md"
  printf 'attribution checker\n' >"$repo/scripts/check-commit-attribution.sh"
  printf '#!/usr/bin/env python3\nprint("verify v1")\n' >"$repo/scripts/internal/verify.py"
  printf 'project template\n' >"$repo/templates/project/AI-GOVERNANCE.md"
  printf 'project sync\n' >"$repo/scripts/internal/sync-project-governance.sh"
  cp "$ROOT_DIR/scripts/gov" "$repo/scripts/gov"
  cp "$ROOT_DIR/scripts/internal/check-version-bump.sh" "$repo/scripts/internal/check-version-bump.sh"
  cp "$ROOT_DIR/scripts/internal/check-rule-paths.sh" "$repo/scripts/internal/check-rule-paths.sh"
  cp "$ROOT_DIR/scripts/internal/distribute.sh" "$repo/scripts/internal/distribute.sh"
  printf 'baseline tests\n' >"$repo/tests/placeholder.sh"
  printf '1.0.0\n' >"$repo/VERSION"
  printf '* text=auto eol=lf\n' >"$repo/.gitattributes"
  printf '# pointer\nSee `global/AGENTS.md`.\n' >"$repo/AGENTS.md"

  git -C "$repo" add .
  git -C "$repo" commit -q -m "chore: baseline"
  printf '%s\n' "$repo"
}

run_distribution() {
  local repo="$1"
  local home="$2"
  mkdir -p "$home"
  with_home "$home" bash "$repo/scripts/gov" distribute >"$home/distribute.out" 2>&1
}

expect_failure() {
  local label="$1"
  shift
  local actual_code

  set +e
  "$@" >"$TEST_ROOT/$label.out" 2>&1
  actual_code=$?
  set -e

  if [[ "$actual_code" -ne 0 ]]; then
    printf 'PASS %s\n' "$label"
  else
    printf 'FAIL %s (expected failure)\n' "$label" >&2
    cat "$TEST_ROOT/$label.out" >&2
    failures=$((failures + 1))
  fi
}

expect_same_content() {
  local label="$1"
  local expected_file="$2"
  local actual_file="$3"

  if [[ -f "$actual_file" ]] && cmp -s "$expected_file" "$actual_file"; then
    printf 'PASS %s\n' "$label"
  else
    printf 'FAIL %s\n' "$label" >&2
    failures=$((failures + 1))
  fi
}

expect_symlink_or_copy() {
  local label="$1"
  local expected_target="$2"
  local link_path="$3"

  if [[ "$native_windows" == 1 ]]; then
    expect_same_content "$label" "$expected_target" "$link_path"
  elif [[ -L "$link_path" && "$(readlink "$link_path")" == "$expected_target" ]]; then
    printf 'PASS %s\n' "$label"
  else
    printf 'FAIL %s\n' "$label" >&2
    failures=$((failures + 1))
  fi
}

# 1. 远端 fetch 失败必须失败关闭，不安装旧规则。
remote_failure_repo="$(make_fixture remote-failure)"
remote_failure_home="$TEST_ROOT/remote-failure/home"
git -C "$remote_failure_repo" remote add origin "$TEST_ROOT/remote-failure/missing-remote"
expect_failure remote-fetch-fails-closed run_distribution "$remote_failure_repo" "$remote_failure_home"
if [[ -e "$remote_failure_home/.codex/AGENTS.md" ]]; then
  printf 'FAIL remote-fetch-does-not-install (stale rules were installed)\n' >&2
  failures=$((failures + 1))
else
  printf 'PASS remote-fetch-does-not-install\n'
fi

# 2. POSIX 软链目标防护。
if [[ "$native_windows" == 0 ]]; then
  symlink_repo="$(make_fixture symlink-target)"
  symlink_home="$TEST_ROOT/symlink-target/home"
  mkdir -p "$symlink_home/.codex"
  printf 'sensitive sentinel\n' >"$symlink_home/outside.txt"
  ln -s "$symlink_home/outside.txt" "$symlink_home/.codex/AGENTS.md"
  expect_failure managed-symlink-rejected run_distribution "$symlink_repo" "$symlink_home"
  if [[ "$(<"$symlink_home/outside.txt")" == 'sensitive sentinel' ]]; then
    printf 'PASS managed-symlink-target-unchanged\n'
  else
    printf 'FAIL managed-symlink-target-unchanged\n' >&2
    failures=$((failures + 1))
  fi
else
  printf 'SKIP managed-symlink-rejected (windows)\n'
fi

# 3. 整组快照回滚 + 历史旧快照（较少目标）回滚 + 篡改快照拒绝。
rollback_repo="$(make_fixture rollback)"
rollback_home="$TEST_ROOT/rollback/home"
run_distribution "$rollback_repo" "$rollback_home"

printf 'global rules v2\n' >"$rollback_repo/global/AGENTS.md"
printf '1.1.0\n' >"$rollback_repo/VERSION"
git -C "$rollback_repo" add global/AGENTS.md VERSION
git -C "$rollback_repo" commit -q -m "chore: release 1.1.0"
run_distribution "$rollback_repo" "$rollback_home"
expected_agents="$(<"$rollback_home/.codex/AGENTS.md")"
expected_checker="$(<"$rollback_home/.codex/check-commit-attribution.sh")"
expected_verify="$(<"$rollback_home/.codex/gov-verify.py")"
expected_version="$(<"$rollback_home/.codex/.gov-version")"

printf 'attribution checker v2\n' >"$rollback_repo/scripts/check-commit-attribution.sh"
printf '#!/usr/bin/env python3\nprint("verify v2")\n' >"$rollback_repo/scripts/internal/verify.py"
printf '1.2.0\n' >"$rollback_repo/VERSION"
git -C "$rollback_repo" add scripts/check-commit-attribution.sh scripts/internal/verify.py VERSION
git -C "$rollback_repo" commit -q -m "chore: release 1.2.0"
run_distribution "$rollback_repo" "$rollback_home"
with_home "$rollback_home" bash "$rollback_repo/scripts/gov" distribute --rollback >"$rollback_home/rollback.out" 2>&1

if [[ "$(<"$rollback_home/.codex/AGENTS.md")" == "$expected_agents" ]]; then
  printf 'PASS rollback-restores-agents-as-group\n'
else
  printf 'FAIL rollback-restores-agents-as-group\n' >&2
  failures=$((failures + 1))
fi
if [[ "$(<"$rollback_home/.codex/check-commit-attribution.sh")" == "$expected_checker" ]]; then
  printf 'PASS rollback-restores-checker-as-group\n'
else
  printf 'FAIL rollback-restores-checker-as-group\n' >&2
  failures=$((failures + 1))
fi
if [[ "$(<"$rollback_home/.codex/gov-verify.py")" == "$expected_verify" ]]; then
  printf 'PASS rollback-restores-verify-as-group\n'
else
  printf 'FAIL rollback-restores-verify-as-group\n' >&2
  failures=$((failures + 1))
fi
if [[ "$(<"$rollback_home/.codex/.gov-version")" == "$expected_version" ]]; then
  printf 'PASS rollback-restores-version-as-group\n'
else
  printf 'FAIL rollback-restores-version-as-group\n' >&2
  failures=$((failures + 1))
fi

# 不完整或旧子集快照清单必须被拒绝，且不得半回滚既有文件。
subset_snap="$rollback_home/.codex/.gov-backup/99990101-000000-00000000"
mkdir -p "$subset_snap"
printf 'from older schema\n' >"$subset_snap/0"
printf '1.0.5\n' >"$subset_snap/1"
printf '0\t%s\tpresent\n1\t%s\tpresent\n' \
  "$rollback_home/.codex/AGENTS.md" "$rollback_home/.codex/.gov-version" >"$subset_snap/manifest"
expect_failure rollback-rejects-incomplete-manifest \
  with_home "$rollback_home" bash "$rollback_repo/scripts/gov" distribute --rollback
if [[ "$(<"$rollback_home/.codex/AGENTS.md")" == "$expected_agents" ]]; then
  printf 'PASS rollback-incomplete-manifest-preserves-agents\n'
else
  printf 'FAIL rollback-incomplete-manifest-preserves-agents\n' >&2
  failures=$((failures + 1))
fi

# 篡改 manifest 加入非受管路径（如 settings.json）必须被白名单拒绝。
printf '0\t%s\tabsent\n' "$rollback_home/.claude/settings.json" >"$subset_snap/manifest"
mkdir -p "$rollback_home/.claude"
printf '{"keep":true}\n' >"$rollback_home/.claude/settings.json"
expect_failure rollback-rejects-unmanaged-path \
  with_home "$rollback_home" bash "$rollback_repo/scripts/gov" distribute --rollback
if [[ "$(<"$rollback_home/.claude/settings.json")" == '{"keep":true}' ]]; then
  printf 'PASS rollback-preserves-unmanaged-settings\n'
else
  printf 'FAIL rollback-preserves-unmanaged-settings\n' >&2
  failures=$((failures + 1))
fi
rm -rf "$subset_snap"

# 预检原子性：完整快照中后续受管普通文件若被替换成软链，必须在写前整组拒绝，不得半回滚前项。
if [[ "$native_windows" == 0 ]]; then
  printf 'atomic sentinel\n' >"$rollback_home/.codex/AGENTS.md"
  rm -f "$rollback_home/.codex/check-commit-attribution.sh"
  ln -s "$rollback_home/.claude/settings.json" "$rollback_home/.codex/check-commit-attribution.sh"
  expect_failure rollback-prechecks-later-target-symlink \
    with_home "$rollback_home" bash "$rollback_repo/scripts/gov" distribute --rollback
  rm -f "$rollback_home/.codex/check-commit-attribution.sh"
  printf '%s\n' "$expected_checker" >"$rollback_home/.codex/check-commit-attribution.sh"
  if [[ "$(<"$rollback_home/.codex/AGENTS.md")" == 'atomic sentinel' ]]; then
    printf 'PASS rollback-no-partial-write-on-later-target-symlink\n'
  else
    printf 'FAIL rollback-no-partial-write-on-later-target-symlink\n' >&2
    failures=$((failures + 1))
  fi
fi

# 4. 治理仓自身的工作区级入口：根 AGENTS.md 必须是指针，不能是软链或真源副本。
if [[ -f "$ROOT_DIR/AGENTS.md" && ! -L "$ROOT_DIR/AGENTS.md" ]] &&
  grep -q 'global/AGENTS.md' "$ROOT_DIR/AGENTS.md" &&
  ! grep -q '^## 变更分级' "$ROOT_DIR/AGENTS.md"; then
  printf 'PASS repo-root-agents-pointer\n'
else
  printf 'FAIL repo-root-agents-pointer（根 AGENTS.md 必须是指针文件，不能是软链或真源副本）\n' >&2
  failures=$((failures + 1))
fi

# 5. 全部分发目标落地检查（含 Antigravity、Zed、Amp、Copilot）。
targets_repo="$(make_fixture targets)"
targets_home="$TEST_ROOT/targets/home"
run_distribution "$targets_repo" "$targets_home"

canonical="$targets_home/.codex/AGENTS.md"
expect_same_content canonical-agents "$targets_repo/global/AGENTS.md" "$canonical"
expect_same_content canonical-checker \
  "$targets_repo/scripts/check-commit-attribution.sh" \
  "$targets_home/.codex/check-commit-attribution.sh"
expect_same_content canonical-verify \
  "$targets_repo/scripts/internal/verify.py" \
  "$targets_home/.codex/gov-verify.py"
if [[ ! -e "$targets_home/Documents/work/CLAUDE.md" ]]; then
  printf 'PASS shared-work-claude-off-by-default\n'
else
  printf 'FAIL shared-work-claude-off-by-default（默认不得在宿主机写共享目录副本，会与 ~/.claude/CLAUDE.md 重复加载）\n' >&2
  failures=$((failures + 1))
fi
expect_same_content copy-copilot "$targets_repo/global/AGENTS.md" "$targets_home/.copilot/copilot-instructions.md"

expect_symlink_or_copy link-claude-code "$canonical" "$targets_home/.claude/CLAUDE.md"
expect_symlink_or_copy link-pi "$canonical" "$targets_home/.pi/agent/AGENTS.md"
expect_symlink_or_copy link-opencode "$canonical" "$targets_home/.config/opencode/AGENTS.md"
expect_symlink_or_copy link-dsh "$canonical" "$targets_home/.dsh/AGENTS.md"
expect_symlink_or_copy link-commandcode "$canonical" "$targets_home/.commandcode/AGENTS.md"
expect_symlink_or_copy link-omp "$canonical" "$targets_home/.omp/agent/AGENTS.md"
expect_symlink_or_copy link-zed "$canonical" "$targets_home/.config/zed/AGENTS.md"
expect_symlink_or_copy link-amp "$canonical" "$targets_home/.config/amp/AGENTS.md"
expect_symlink_or_copy link-antigravity "$canonical" "$targets_home/.gemini/AGENTS.md"
expect_symlink_or_copy link-zcode "$canonical" "$targets_home/.zcode/AGENTS.md"

workbuddy_rule="$targets_home/.workbuddy-ai/rules/agents-governance.md"
if [[ -f "$workbuddy_rule" ]] && grep -q '^alwaysApply: true$' "$workbuddy_rule"; then
  printf 'PASS workbuddy-rule-frontmatter\n'
else
  printf 'FAIL workbuddy-rule-frontmatter\n' >&2
  failures=$((failures + 1))
fi

workbuddy_body="$TEST_ROOT/workbuddy-body.md"
awk '/^---$/ { n++; next } n == 2 { if (!started) { if ($0 == "") next; started = 1 } print }' \
  "$workbuddy_rule" >"$workbuddy_body" 2>/dev/null || true
expect_same_content workbuddy-rule-body-matches-agents "$targets_repo/global/AGENTS.md" "$workbuddy_body"

if [[ -L "$workbuddy_rule" ]]; then
  printf 'FAIL workbuddy-rule-is-generated-file (unexpected symlink)\n' >&2
  failures=$((failures + 1))
else
  printf 'PASS workbuddy-rule-is-generated-file\n'
fi

if with_home "$targets_home" bash "$ROOT_DIR/scripts/gov" check paths --installed >"$TEST_ROOT/installed-paths.out" 2>&1; then
  printf 'PASS real-repo-installed-paths-reachable\n'
else
  printf 'FAIL real-repo-installed-paths-reachable\n' >&2
  cat "$TEST_ROOT/installed-paths.out" >&2 || true
  failures=$((failures + 1))
fi

# 6. 幂等重跑不新建快照。
snapshots_before="$(ls -1d "$targets_home/.codex/.gov-backup"/[0-9]*/ 2>/dev/null | wc -l | tr -d ' ')"
run_distribution "$targets_repo" "$targets_home"
snapshots_after="$(ls -1d "$targets_home/.codex/.gov-backup"/[0-9]*/ 2>/dev/null | wc -l | tr -d ' ')"
if [[ "$snapshots_before" == "$snapshots_after" && "$snapshots_before" -gt 0 ]]; then
  printf 'PASS idempotent-rerun-creates-no-snapshot\n'
else
  printf 'FAIL idempotent-rerun-creates-no-snapshot (before=%s after=%s)\n' "$snapshots_before" "$snapshots_after" >&2
  failures=$((failures + 1))
fi

# 7. --check 一致性、手工修改和旧版本号检测。
with_home "$targets_home" bash "$targets_repo/scripts/gov" distribute --check >"$TEST_ROOT/check-clean.out" 2>&1
check_clean_code=$?
if [[ "$check_clean_code" -eq 0 ]]; then
  printf 'PASS check-reports-clean-install\n'
else
  printf 'FAIL check-reports-clean-install (exit %s)\n' "$check_clean_code" >&2
  cat "$TEST_ROOT/check-clean.out" >&2
  failures=$((failures + 1))
fi

printf '# hand edited\n' >>"$targets_home/.codex/AGENTS.md"
set +e
with_home "$targets_home" bash "$targets_repo/scripts/gov" distribute --check >"$TEST_ROOT/check-drift.out" 2>&1
check_drift_code=$?
set -e
if [[ "$check_drift_code" -ne 0 ]] && grep -q '不一致' "$TEST_ROOT/check-drift.out"; then
  printf 'PASS check-detects-hand-edited-copy\n'
else
  printf 'FAIL check-detects-hand-edited-copy (exit %s)\n' "$check_drift_code" >&2
  cat "$TEST_ROOT/check-drift.out" >&2
  failures=$((failures + 1))
fi

printf '0.9.0\n' >"$targets_home/.codex/.gov-version"
set +e
with_home "$targets_home" bash "$targets_repo/scripts/gov" distribute --check >"$TEST_ROOT/check-version.out" 2>&1
check_version_code=$?
set -e
if [[ "$check_version_code" -ne 0 ]] && grep -q '版本' "$TEST_ROOT/check-version.out"; then
  printf 'PASS check-detects-stale-version\n'
else
  printf 'FAIL check-detects-stale-version (exit %s)\n' "$check_version_code" >&2
  cat "$TEST_ROOT/check-version.out" >&2
  failures=$((failures + 1))
fi

# 8. --check 比对挂载工作区入口（VM 内本仓父目录的 CLAUDE.md），忽略非治理副本。
mounted_repo="$(make_fixture mounted)"
mounted_home="$TEST_ROOT/mounted/home"
mounted_entry="$TEST_ROOT/mounted/CLAUDE.md"
run_distribution "$mounted_repo" "$mounted_home"

printf '# project-owned rules\n' >"$mounted_entry"
if with_home "$mounted_home" bash "$mounted_repo/scripts/gov" distribute --check >"$TEST_ROOT/check-mounted-foreign.out" 2>&1; then
  printf 'PASS check-ignores-foreign-mounted-claude\n'
else
  printf 'FAIL check-ignores-foreign-mounted-claude\n' >&2
  cat "$TEST_ROOT/check-mounted-foreign.out" >&2
  failures=$((failures + 1))
fi

cp "$mounted_repo/global/AGENTS.md" "$mounted_entry"
if with_home "$mounted_home" bash "$mounted_repo/scripts/gov" distribute --check >"$TEST_ROOT/check-mounted-clean.out" 2>&1 &&
  grep -q "^一致  $mounted_entry" "$TEST_ROOT/check-mounted-clean.out"; then
  printf 'PASS check-reports-current-mounted-claude\n'
else
  printf 'FAIL check-reports-current-mounted-claude\n' >&2
  cat "$TEST_ROOT/check-mounted-clean.out" >&2
  failures=$((failures + 1))
fi

printf 'stale line\n' >>"$mounted_entry"
set +e
with_home "$mounted_home" bash "$mounted_repo/scripts/gov" distribute --check >"$TEST_ROOT/check-mounted-stale.out" 2>&1
check_mounted_code=$?
set -e
if [[ "$check_mounted_code" -ne 0 ]] && grep -q "不一致 $mounted_entry" "$TEST_ROOT/check-mounted-stale.out"; then
  printf 'PASS check-detects-stale-mounted-claude\n'
else
  printf 'FAIL check-detects-stale-mounted-claude (exit %s)\n' "$check_mounted_code" >&2
  cat "$TEST_ROOT/check-mounted-stale.out" >&2
  failures=$((failures + 1))
fi

# 8b. 共享工作目录入口按 AGENTS_GOVERNANCE_SHARED_WORK_DIR 显式开启；未开启时 --check 报出旧版遗留副本。
shared_repo="$(make_fixture shared/work)"
shared_home="$TEST_ROOT/shared"
shared_dir="$shared_home/work"
AGENTS_GOVERNANCE_SHARED_WORK_DIR="$shared_dir" run_distribution "$shared_repo" "$shared_home"
expect_same_content copy-shared-work-claude "$shared_repo/global/AGENTS.md" "$shared_dir/CLAUDE.md"
if AGENTS_GOVERNANCE_SHARED_WORK_DIR="$shared_dir" with_home "$shared_home" \
  bash "$shared_repo/scripts/gov" distribute --check >"$TEST_ROOT/check-shared-clean.out" 2>&1; then
  printf 'PASS check-shared-work-claude-clean\n'
else
  printf 'FAIL check-shared-work-claude-clean\n' >&2
  cat "$TEST_ROOT/check-shared-clean.out" >&2
  failures=$((failures + 1))
fi
set +e
with_home "$shared_home" bash "$shared_repo/scripts/gov" distribute --check >"$TEST_ROOT/check-shared-leftover.out" 2>&1
check_leftover_code=$?
set -e
if [[ "$check_leftover_code" -ne 0 ]] && grep -q "多余  $shared_dir/CLAUDE.md" "$TEST_ROOT/check-shared-leftover.out"; then
  printf 'PASS check-detects-leftover-shared-work-claude\n'
else
  printf 'FAIL check-detects-leftover-shared-work-claude (exit %s)\n' "$check_leftover_code" >&2
  cat "$TEST_ROOT/check-shared-leftover.out" >&2
  failures=$((failures + 1))
fi

# 9. 字节长度门禁拒绝超过 24000 字节的 AGENTS.md。
oversize_repo="$(make_fixture oversize)"
oversize_home="$TEST_ROOT/oversize/home"
head -c 25000 /dev/zero | tr '\0' 'a' >"$oversize_repo/global/AGENTS.md"
printf '1.0.1\n' >"$oversize_repo/VERSION"
git -C "$oversize_repo" add global/AGENTS.md VERSION
git -C "$oversize_repo" commit -q -m "chore: oversize rules"
expect_failure reject-oversize-agents-bytes run_distribution "$oversize_repo" "$oversize_home"

# 9. 快照保留上限裁剪旧快照。
retain_repo="$(make_fixture retain)"
retain_home="$TEST_ROOT/retain/home"
for step in 1 2 3 4; do
  printf 'global rules step %s\n' "$step" >"$retain_repo/global/AGENTS.md"
  printf '1.0.%s\n' "$step" >"$retain_repo/VERSION"
  git -C "$retain_repo" add global/AGENTS.md VERSION
  git -C "$retain_repo" commit -q -m "chore: step $step"
  AGENTS_GOVERNANCE_BACKUP_KEEP=2 run_distribution "$retain_repo" "$retain_home"
done
kept_count="$(ls -1d "$retain_home/.codex/.gov-backup"/[0-9]*/ 2>/dev/null | wc -l | tr -d ' ')"
if [[ "$kept_count" -eq 2 ]]; then
  printf 'PASS backup-retention-prunes-old\n'
else
  printf 'FAIL backup-retention-prunes-old (kept=%s)\n' "$kept_count" >&2
  failures=$((failures + 1))
fi

# 11. 路径安全边界 + 自定义工具配置目录（CLAUDE_CONFIG_DIR / OPENCODE_CONFIG_DIR）。
mkdir -p "$TEST_ROOT/unsafe-home"
unsafe_home="$TEST_ROOT/unsafe-home"
expect_failure reject-parent-traversal with_home "$unsafe_home" env DSH_HOME="$unsafe_home/../outside" \
  bash "$targets_repo/scripts/gov" distribute --list-targets
expect_failure reject-copy-link-collision with_home "$unsafe_home" env DSH_HOME="$unsafe_home/.CODEX" \
  bash "$targets_repo/scripts/gov" distribute --list-targets
expect_failure reject-nested-target with_home "$unsafe_home" env DSH_HOME="$unsafe_home/.codex/AGENTS.md" \
  bash "$targets_repo/scripts/gov" distribute --list-targets

custom_env_home="$TEST_ROOT/custom-env-home"
mkdir -p "$custom_env_home"
if with_home "$custom_env_home" env CLAUDE_CONFIG_DIR="$custom_env_home/.custom-claude" \
  OPENCODE_CONFIG_DIR="$custom_env_home/.custom-opencode" \
  ZCODE_HOME="$custom_env_home/.custom-zcode" \
  bash "$targets_repo/scripts/gov" distribute --list-targets >"$TEST_ROOT/custom-env.out" 2>&1 &&
  grep -q "$custom_env_home/.custom-claude/CLAUDE.md" "$TEST_ROOT/custom-env.out" &&
  grep -q "$custom_env_home/.custom-opencode/AGENTS.md" "$TEST_ROOT/custom-env.out" &&
  grep -q "$custom_env_home/.custom-zcode/AGENTS.md" "$TEST_ROOT/custom-env.out"; then
  printf 'PASS honors-custom-tool-config-dirs\n'
else
  printf 'FAIL honors-custom-tool-config-dirs\n' >&2
  cat "$TEST_ROOT/custom-env.out" >&2 || true
  failures=$((failures + 1))
fi

if [[ "$native_windows" == 0 ]]; then
  mkdir -p "$unsafe_home/.codex" "$TEST_ROOT/unsafe-outside"
  ln -s "$TEST_ROOT/unsafe-outside" "$unsafe_home/.workbuddy-ai"
  expect_failure reject-parent-symlink run_distribution "$targets_repo" "$unsafe_home"
  rm -f "$unsafe_home/.workbuddy-ai"
  printf 'do not overwrite\n' >"$TEST_ROOT/unsafe-outside/sentinel"
  ln -s "$TEST_ROOT/unsafe-outside/sentinel" "$unsafe_home/.codex/.gov-version"
  expect_failure reject-version-symlink run_distribution "$targets_repo" "$unsafe_home"
  if ! grep -q '\.gov-version' "$unsafe_home/distribute.out" ||
    [[ "$(<"$TEST_ROOT/unsafe-outside/sentinel")" != 'do not overwrite' ]]; then
    printf 'FAIL symlink-version-was-not-the-rejection-reason\n' >&2
    failures=$((failures + 1))
  fi
else
  printf 'SKIP posix-parent-and-version-symlink-tests (windows)\n'
fi

# 11. 受损快照拒绝回滚且保留当前文件。
latest_backup="$(ls -1d "$rollback_home/.codex/.gov-backup"/[0-9]*/ | LC_ALL=C sort | tail -1)"
expected_sentinel='preserve on damaged rollback'
printf '%s\n' "$expected_sentinel" >"$rollback_home/.codex/AGENTS.md"
rm -f "$latest_backup/1"
expect_failure reject-incomplete-backup with_home "$rollback_home" bash "$rollback_repo/scripts/gov" distribute --rollback
[[ "$(<"$rollback_home/.codex/AGENTS.md")" == "$expected_sentinel" ]]

# 13. run_local_checks 隔离宿主机全局 Git 配置、关闭 stdin、输出进度并清理临时文件；失败时拒绝分发。
checks_repo="$(make_fixture local-checks)"
checks_home="$TEST_ROOT/local-checks/home"
checks_tmp="$TEST_ROOT/local-checks/tmp"
mkdir -p "$checks_home" "$checks_tmp"
cat >"$checks_repo/tests/check-hook.sh" <<'SUITE'
#!/usr/bin/env bash
set -euo pipefail
probe_dir="$(mktemp -d "${TMPDIR:-/tmp}/agents-governance-probe.XXXXXX")"
trap 'rm -rf "$probe_dir"' EXIT
git init -q "$probe_dir"
git -C "$probe_dir" config user.name "Probe User"
git -C "$probe_dir" config user.email "probe@example.invalid"
# 不得继承宿主机全局 commit.gpgsign / core.hooksPath，且临时仓提交必须成功。
if git -C "$probe_dir" config --get commit.gpgsign >/dev/null 2>&1; then
  printf 'leaked commit.gpgsign\n' >&2
  exit 1
fi
if git -C "$probe_dir" config --get core.hooksPath >/dev/null 2>&1; then
  printf 'leaked core.hooksPath\n' >&2
  exit 1
fi
git -C "$probe_dir" commit --allow-empty -q -m "chore: isolated probe"
# stdin 必须已关闭，防止子进程等待终端输入。
if read -r _; then
  printf 'stdin was not closed\n' >&2
  exit 1
fi
SUITE
cat >"$checks_repo/tests/check-rule-paths.sh" <<'SUITE'
#!/usr/bin/env bash
set -euo pipefail
exit 0
SUITE
printf '1.0.1\n' >"$checks_repo/VERSION"
git -C "$checks_repo" add tests/check-hook.sh tests/check-rule-paths.sh VERSION
git -C "$checks_repo" commit -q -m "chore: add local check probes"

poison_gitconfig="$TEST_ROOT/local-checks/poison.gitconfig"
cat >"$poison_gitconfig" <<'CFG'
[commit]
	gpgsign = true
[gpg]
	program = /nonexistent-gpg-program
[core]
	hooksPath = /nonexistent-global-hooks
CFG
poison_gitconfig_env="$poison_gitconfig"
if [[ "$native_windows" == 1 ]]; then
  poison_gitconfig_env="$(cygpath -w "$poison_gitconfig")"
fi

if printf 'should-not-be-read\n' |
  with_home "$checks_home" env TMPDIR="$checks_tmp" GIT_CONFIG_GLOBAL="$poison_gitconfig_env" \
    bash "$checks_repo/scripts/gov" distribute >"$checks_home/distribute.out" 2>&1 &&
  grep -q '正在运行本地检查（2 个测试套件' "$checks_home/distribute.out" &&
  grep -q '✓ 本地检查通过（2 个测试套件 + 脚本语法）' "$checks_home/distribute.out" &&
  [[ -z "$(ls -A "$checks_tmp" 2>/dev/null)" ]]; then
  printf 'PASS local-checks-isolate-git-config-stdin-and-show-progress\n'
else
  printf 'FAIL local-checks-isolate-git-config-stdin-and-show-progress\n' >&2
  cat "$checks_home/distribute.out" >&2 || true
  failures=$((failures + 1))
fi

# 本地检查失败时必须中止分发，且清理临时 gitconfig。
checks_fail_home="$TEST_ROOT/local-checks/fail-home"
mkdir -p "$checks_fail_home"
printf '#!/usr/bin/env bash\nexit 1\n' >"$checks_repo/tests/check-rule-paths.sh"
printf '1.0.2\n' >"$checks_repo/VERSION"
git -C "$checks_repo" add tests/check-rule-paths.sh VERSION
git -C "$checks_repo" commit -q -m "chore: make probe fail"
if with_home "$checks_fail_home" env TMPDIR="$checks_tmp" \
    bash "$checks_repo/scripts/gov" distribute >"$checks_fail_home/distribute.out" 2>&1; then
  printf 'FAIL local-checks-failure-blocks-distribution\n' >&2
  failures=$((failures + 1))
elif grep -q '错误: 本地检查失败，拒绝分发: tests/check-rule-paths.sh' "$checks_fail_home/distribute.out" &&
  [[ ! -e "$checks_fail_home/.codex/AGENTS.md" ]] &&
  [[ -z "$(ls -A "$checks_tmp" 2>/dev/null)" ]]; then
  printf 'PASS local-checks-failure-blocks-distribution\n'
else
  printf 'FAIL local-checks-failure-blocks-distribution\n' >&2
  cat "$checks_fail_home/distribute.out" >&2 || true
  failures=$((failures + 1))
fi

# 14. 新机隔离 HOME 分发真实 verify.py 后，脱离治理仓即可直接运行 --help 与 list。
fresh_repo="$(make_fixture fresh-machine)"
fresh_home="$TEST_ROOT/fresh-machine/home"
cp "$ROOT_DIR/scripts/internal/verify.py" "$fresh_repo/scripts/internal/verify.py"
printf '1.0.1\n' >"$fresh_repo/VERSION"
git -C "$fresh_repo" add scripts/internal/verify.py VERSION
git -C "$fresh_repo" commit -q -m "chore: include real verify tool"
run_distribution "$fresh_repo" "$fresh_home"
py_cmd=python3
if [[ "$native_windows" == 1 ]]; then
  py_cmd=python
fi
if with_home "$fresh_home" "$py_cmd" "$fresh_home/.codex/gov-verify.py" --help >"$TEST_ROOT/fresh-verify-help.out" 2>&1 &&
  grep -q 'submit' "$TEST_ROOT/fresh-verify-help.out"; then
  printf 'PASS fresh-machine-distributed-verify-runs-standalone\n'
else
  printf 'FAIL fresh-machine-distributed-verify-runs-standalone\n' >&2
  cat "$TEST_ROOT/fresh-verify-help.out" >&2 || true
  failures=$((failures + 1))
fi

# 15. 锁定发布标签（AGENTS_GOVERNANCE_PINNED_TAG）在 detached HEAD 落后 origin 默认分支时仍允许分发，标签不匹配则失败关闭。
pin_origin="$TEST_ROOT/pinned-tag/origin.git"
git init -q --bare "$pin_origin"
pin_repo="$(make_fixture pinned-tag)"
pin_home="$TEST_ROOT/pinned-tag/home"
pin_branch="$(git -C "$pin_repo" symbolic-ref --short HEAD)"
git -C "$pin_repo" remote add origin "$pin_origin"
git -C "$pin_repo" push -q -u origin "$pin_branch"
git -C "$pin_repo" tag -a v1.0.0 -m "Release v1.0.0"
git -C "$pin_repo" push -q origin v1.0.0
printf '\n- newer main rule\n' >>"$pin_repo/global/AGENTS.md"
printf '1.0.1\n' >"$pin_repo/VERSION"
git -C "$pin_repo" add global/AGENTS.md VERSION
git -C "$pin_repo" commit -q -m "feat: newer main commit"
git -C "$pin_repo" push -q origin "$pin_branch"
git -C "$pin_repo" checkout --detach -q v1.0.0
if with_home "$pin_home" env AGENTS_GOVERNANCE_PINNED_TAG=v1.0.0 bash "$pin_repo/scripts/gov" distribute >"$TEST_ROOT/pinned-ok.out" 2>&1 &&
   [[ "$(cat "$pin_home/.codex/.gov-version")" == "1.0.0" ]]; then
  printf 'PASS pinned-tag-distributes-when-main-is-ahead\n'
else
  printf 'FAIL pinned-tag-distributes-when-main-is-ahead\n' >&2
  cat "$TEST_ROOT/pinned-ok.out" >&2 || true
  failures=$((failures + 1))
fi
if with_home "$pin_home" env AGENTS_GOVERNANCE_PINNED_TAG=v9.9.9 bash "$pin_repo/scripts/gov" distribute >"$TEST_ROOT/pinned-bad.out" 2>&1; then
  printf 'FAIL pinned-tag-missing-tag-fails-closed\n' >&2
  failures=$((failures + 1))
else
  printf 'PASS pinned-tag-missing-tag-fails-closed\n'
fi

if (( failures > 0 )); then
  printf '%d distribution checks failed.\n' "$failures" >&2
  exit 1
fi

printf 'All distribution checks passed.\n'
