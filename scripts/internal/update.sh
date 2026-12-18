#!/usr/bin/env bash
# update.sh — 显式升级治理仓并重新部署本机规则与 Skills（无后台常驻任务）
#
# 用法:
#   bash scripts/gov update [--version main|latest|vX.Y.Z] [--mode personal|team|core] [--check-only]
set -euo pipefail

_self="${BASH_SOURCE[0]:-}"
[[ -f "$_self" ]] || _self="$0"
REPO_DIR="$(cd "$(dirname "$_self")/../.." && pwd)"

source "$REPO_DIR/templates/project/kit/scripts/governance/_python.sh"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
PY_CMD="$(resolve_gov_python)"

usage() {
  cat <<'USAGE'
用法:
  bash scripts/gov update [--version main|latest|vX.Y.Z] [--mode personal|team|core] [--check-only]

选项:
  --version <ref>   目标版本：main（默认）、latest（最新 SemVer 标签）或指定标签如 v3.11.0
  --mode <mode>     Skills 分层模式：personal / team / core（默认沿用本机上次模式）
  --check-only      仅只读检查远端是否有新版本，不拉取、不改本机文件
  -h, --help        显示本帮助
USAGE
}

target_version="main"
target_mode=""
check_only=0

while [[ "$#" -gt 0 ]]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --version)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 2; }
      target_version="$2"
      shift 2
      ;;
    --mode)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 2; }
      case "$2" in
        personal|team|core) target_mode="$2" ;;
        *) printf '错误: 无效的 mode: %s（可选: personal / team / core）\n' "$2" >&2; exit 2 ;;
      esac
      shift 2
      ;;
    --check-only)
      check_only=1
      shift
      ;;
    *)
      printf '错误: 未知参数: %s\n' "$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$target_version" || "$target_version" == -* || "$target_version" == *..* || "$target_version" == *[[:space:]]* ]]; then
  printf '错误: 非法的目标版本: %s\n' "$target_version" >&2
  exit 2
fi

if ! git -C "$REPO_DIR" remote get-url origin >/dev/null 2>&1; then
  printf '错误: 治理仓未配置 origin 远端，无法检查或拉取更新。\n' >&2
  exit 1
fi

# 本机实际安装版本优先取 .gov-version，其次回退到仓库 VERSION。
installed_version() {
  local gov_version="$HOME/.codex/.gov-version"
  if [[ -f "$gov_version" ]]; then
    tr -d '[:space:]' <"$gov_version"
  else
    sed -n '1p' "$REPO_DIR/VERSION" 2>/dev/null || printf 'unknown'
  fi
}

# release_meta 以 shell 赋值形式输出字段；求值到关联数组前校验来源可信（本地脚本输出）。
eval_meta() {
  "$PY_CMD" -B "$REPO_DIR/scripts/internal/release_meta.py" "$@"
}

if (( check_only == 1 )); then
  current_ver="$(installed_version)"
  set +e
  meta="$(eval_meta check --repo "$REPO_DIR" --ref "$target_version" --installed "$current_ver")"
  check_code=$?
  set -e
  eval "$meta"
  printf '当前状态: %s\n' "${STATUS:-unknown}"
  [[ -n "${MESSAGE:-}" ]] && printf '%s\n' "$MESSAGE"
  if [[ -n "${TARGET_SHA:-}" ]]; then
    printf '目标提交: %s\n' "${TARGET_SHA:0:12}"
  fi
  case "${STATUS:-}" in
    up-to-date|ahead|pinned|upgrade-available) exit 0 ;;
    *) exit "$check_code" ;;
  esac
fi

dirty="$(git -C "$REPO_DIR" status --porcelain)"
if [[ -n "$dirty" ]]; then
  printf '错误: 治理仓存在未提交改动，拒绝自动拉取更新（请先提交或暂存）：\n%s\n' "$dirty" >&2
  exit 1
fi

export GIT_TERMINAL_PROMPT=0

# 用与 check-only 同一个解析器确定目标，杜绝「检查显示 A、执行却切到 B」。
# resolve 在 git 切换前查询远端；隐式降级在此被拒绝，退出码非 0。
current_ver="$(installed_version)"
set +e
meta="$(eval_meta resolve --repo "$REPO_DIR" --ref "$target_version" --installed "$current_ver")"
resolve_code=$?
set -e
eval "$meta"
if (( resolve_code != 0 )); then
  printf '错误: %s\n' "${MESSAGE:-目标版本解析失败}" >&2
  exit "$resolve_code"
fi
target_ref="${TARGET_REF:-}"
target_sha="${TARGET_SHA:-}"
target_kind="${KIND:-}"
printf '目标版本: %s\n目标提交: %s\n' "${TARGET_VER:-$target_ref}" "${target_sha:0:12}"

# 记录切换前的 HEAD / 分支；安装或验收失败时恢复，避免把 update 入口切没。
orig_sha="$(git -C "$REPO_DIR" rev-parse HEAD)"
orig_branch="$(git -C "$REPO_DIR" symbolic-ref --quiet --short HEAD || true)"
restore_checkout() {
  git -C "$REPO_DIR" reset --hard -q "$orig_sha" 2>/dev/null || true
  if [[ -n "$orig_branch" ]]; then
    git -C "$REPO_DIR" checkout -q "$orig_branch" 2>/dev/null || true
  else
    git -C "$REPO_DIR" checkout --detach -q "$orig_sha" 2>/dev/null || true
  fi
  printf '错误: 更新失败，已恢复原仓库状态（%s）。\n' "${orig_branch:-$orig_sha}" >&2
}
need_restore=1
trap '(( need_restore )) && restore_checkout' ERR

if [[ "$target_kind" == branch ]]; then
  git -C "$REPO_DIR" fetch --quiet origin main || { printf '错误: 无法 fetch origin main。\n' >&2; exit 1; }
  if [[ "$(git -C "$REPO_DIR" rev-parse origin/main 2>/dev/null || true)" != "$target_sha" ]]; then
    printf '错误: 远端 main 在检查后发生变化（%s → %s），请重试。\n' "$target_sha" "$(git -C "$REPO_DIR" rev-parse origin/main 2>/dev/null || true)" >&2
    exit 1
  fi
  branch="$(git -C "$REPO_DIR" symbolic-ref --quiet --short HEAD || true)"
  [[ "$branch" == main ]] || git -C "$REPO_DIR" checkout -q main
  git -C "$REPO_DIR" merge --ff-only -q "$target_sha"
  unset AGENTS_GOVERNANCE_PINNED_TAG
else
  git -C "$REPO_DIR" fetch --quiet origin "refs/tags/${target_ref}:refs/tags/${target_ref}" || {
    printf '错误: 无法从 origin 获取标签: %s\n' "$target_ref" >&2; exit 1;
  }
  git -C "$REPO_DIR" checkout --detach -q "$target_sha"
  export AGENTS_GOVERNANCE_PINNED_TAG="$target_ref"
fi

install_args=()
[[ -z "$target_mode" ]] || install_args+=(--mode "$target_mode")
if (( ${#install_args[@]} > 0 )); then
  bash "$REPO_DIR/scripts/gov" install "${install_args[@]}"
else
  bash "$REPO_DIR/scripts/gov" install
fi
# gov install → deploy.py 已包含退役 Skills 清理，无需再次 clean。

# 全流程成功：关闭失败回滚陷阱，保留新版本 checkout，并记录发布渠道。
need_restore=0
trap - ERR
"$PY_CMD" -B - "$REPO_DIR" "$target_ref" <<'PY' || true
import json, sys, time
from pathlib import Path
state = Path.home() / ".local/state/agents-governance/installation.json"
data = {}
if state.is_file():
    try:
        data = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
data.update({"channel": sys.argv[2], "updated": int(time.time())})
try:
    state.parent.mkdir(parents=True, exist_ok=True)
    tmp = state.with_name("." + state.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(state)
except OSError:
    pass
PY
printf '==> 更新完成（%s）。\n' "${TARGET_VER:-$target_ref}"
