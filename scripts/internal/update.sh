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

resolve_latest_tag() {
  git -C "$REPO_DIR" ls-remote --tags origin 'refs/tags/v*' 2>/dev/null |
    "$PY_CMD" -B -c '
import re, sys
ver_re = re.compile(r"^refs/tags/(v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*))$")
best = None
for line in sys.stdin:
    parts = line.strip().split("\t")
    if len(parts) != 2 or parts[1].endswith("^{}"):
        continue
    m = ver_re.match(parts[1])
    if not m:
        continue
    key = (int(m.group(2)), int(m.group(3)), int(m.group(4)))
    if best is None or key > best[0]:
        best = (key, m.group(1))
if best is None:
    sys.exit(1)
print(best[1])
'
}

if (( check_only == 1 )); then
  current_ver="$(sed -n '1p' "$REPO_DIR/VERSION" 2>/dev/null || echo 'unknown')"
  latest_tag="$(resolve_latest_tag || true)"
  if [[ -z "$latest_tag" ]]; then
    printf '当前版本: %s（远端尚无 SemVer 发布标签，可用 --version main 跟踪主分支）\n' "$current_ver"
    exit 0
  fi
  "$PY_CMD" -B - "$current_ver" "$latest_tag" <<'PY'
import re, sys
cur, tag = sys.argv[1].strip(), sys.argv[2].strip()
ver_re = re.compile(r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
mc, mt = ver_re.match(cur), ver_re.match(tag)
if mc and mt and tuple(map(int, mt.groups())) > tuple(map(int, mc.groups())):
    print(f"发现新版本 {tag}（当前 {cur}），运行 bash scripts/gov update --version {tag} 升级。")
else:
    print(f"当前已是最新发布版本（当前 {cur}，远端最新标签 {tag}）。")
PY
  exit 0
fi

dirty="$(git -C "$REPO_DIR" status --porcelain)"
if [[ -n "$dirty" ]]; then
  printf '错误: 治理仓存在未提交改动，拒绝自动拉取更新（请先提交或暂存）：\n%s\n' "$dirty" >&2
  exit 1
fi

export GIT_TERMINAL_PROMPT=0

if [[ "$target_version" == main ]]; then
  git -C "$REPO_DIR" fetch --quiet origin main
  branch="$(git -C "$REPO_DIR" symbolic-ref --quiet --short HEAD || true)"
  if [[ "$branch" != main ]]; then
    git -C "$REPO_DIR" checkout -q main
  fi
  git -C "$REPO_DIR" pull --ff-only origin main
  unset AGENTS_GOVERNANCE_PINNED_TAG
else
  resolved_tag="$target_version"
  if [[ "$target_version" == latest ]]; then
    resolved_tag="$(resolve_latest_tag)" || {
      printf '错误: 远端未找到可用的 SemVer 发布标签（vX.Y.Z）。\n' >&2
      exit 1
    }
  fi
  git -C "$REPO_DIR" fetch --quiet origin "refs/tags/${resolved_tag}:refs/tags/${resolved_tag}" || {
    printf '错误: 无法从 origin 获取标签: %s\n' "$resolved_tag" >&2
    exit 1
  }
  git -C "$REPO_DIR" checkout --detach -q "refs/tags/${resolved_tag}^{commit}"
  export AGENTS_GOVERNANCE_PINNED_TAG="$resolved_tag"
fi

install_args=()
[[ -z "$target_mode" ]] || install_args+=(--mode "$target_mode")
if (( ${#install_args[@]} > 0 )); then
  bash "$REPO_DIR/scripts/gov" install "${install_args[@]}"
else
  bash "$REPO_DIR/scripts/gov" install
fi
bash "$REPO_DIR/scripts/gov" skills clean
