#!/usr/bin/env bash
# sync-project-governance.sh — 从模板生成项目仓库的 AI-GOVERNANCE.md 快照
#
# 用法:
#   bash scripts/gov project sync --root <workspace-root> [--repos <a,b>] [--check]
#
# 环境变量:
#   PROJECT_GOVERNANCE_ROOT   等价于 --root
#   PROJECT_GOVERNANCE_REPOS  等价于 --repos（逗号分隔；默认自动发现候选子目录）
#
# 行为:
#   1. 从 templates/project/AI-GOVERNANCE.md 渲染 baseline-version
#   2. 按校验方案计算 baseline-content-sha256（header 的 hash 字段先还原为占位符）
#   3. 写入各目标仓 AI-GOVERNANCE.md；--check 只比较，不写入，不一致时退出 1
#
# 该脚本只改由治理仓生成的快照，不改各仓 AGENTS.md、specs 或业务代码。
set -euo pipefail

_self="${BASH_SOURCE[0]:-}"
[[ -f "$_self" ]] || _self="$0"
REPO_DIR="$(cd "$(dirname "$_self")/../.." && pwd)"
TEMPLATE="$REPO_DIR/templates/project/AI-GOVERNANCE.md"
VERSION_FILE="$REPO_DIR/VERSION"
TARGET_ROOT="${PROJECT_GOVERNANCE_ROOT:-}"
# 目标仓库默认由 --root 目录下「含 .git、AI-GOVERNANCE.md、AGENTS.md 或 CLAUDE.md」的子目录自动发现。
# 可用 --repos 或 PROJECT_GOVERNANCE_REPOS（逗号分隔）显式指定，避免把具体项目写进治理仓。
REPOS=()
REPOS_EXPLICIT=0

SNAPSHOT="$REPO_DIR/scripts/internal/governance_snapshot.py"
mode="write"

usage() {
  cat >&2 <<'USAGE'
用法:
  bash scripts/gov project sync --root <path>                  # 生成/更新目标仓快照
  bash scripts/gov project sync --check --root <path>          # 只校验，不写入
  bash scripts/gov project sync --root <path> --repos <a,b>    # 显式指定仓库名（默认自动发现）

环境变量:
  PROJECT_GOVERNANCE_ROOT                     # 等价于 --root
  PROJECT_GOVERNANCE_REPOS                    # 等价于 --repos
USAGE
}

while [[ "$#" -gt 0 ]]; do
  case "$1" in
    --check)
      mode="check"
      shift
      ;;
    --root)
      [[ "$#" -ge 2 ]] || { usage; exit 2; }
      TARGET_ROOT="$2"
      shift 2
      ;;
    --repos)
      [[ "$#" -ge 2 ]] || { usage; exit 2; }
      IFS=',' read -r -a REPOS <<<"$2"
      REPOS_EXPLICIT=1
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage
      exit 2
      ;;
  esac
done

if [[ -z "$TARGET_ROOT" ]]; then
  printf '错误: 必须通过 --root 或 PROJECT_GOVERNANCE_ROOT 指定目标项目根目录。\n' >&2
  usage
  exit 2
fi
[[ -f "$TEMPLATE" ]] || { printf '错误: 缺少模板 %s\n' "$TEMPLATE" >&2; exit 1; }
[[ -f "$VERSION_FILE" ]] || { printf '错误: 缺少 VERSION %s\n' "$VERSION_FILE" >&2; exit 1; }
[[ -d "$TARGET_ROOT" ]] || { printf '错误: 目标根目录不存在 %s\n' "$TARGET_ROOT" >&2; exit 1; }
TARGET_ROOT="$(cd -P "$TARGET_ROOT" && pwd)"

# 未显式指定仓库时，从目标根目录下自动发现候选仓库。
# 判据是「已有快照、或是 Git 仓、或已有项目级 AI 约束入口」——三者覆盖续同步、
# 首次同步和已接入但还没快照的项目，同时不会把无关目录意外纳管。
if [[ "$REPOS_EXPLICIT" == 0 ]]; then
  if [[ -n "${PROJECT_GOVERNANCE_REPOS:-}" ]]; then
    IFS=',' read -r -a REPOS <<<"$PROJECT_GOVERNANCE_REPOS"
  else
    while IFS= read -r candidate; do
      [[ -n "$candidate" ]] || continue
      REPOS+=("$candidate")
    done < <(
      find "$TARGET_ROOT" -mindepth 1 -maxdepth 1 -type d -print 2>/dev/null |
        while IFS= read -r dir; do
          [[ "$dir" -ef "$REPO_DIR" ]] && continue
          if [[ -e "$dir/.git" || -f "$dir/AI-GOVERNANCE.md" ||
            -f "$dir/AGENTS.md" || -f "$dir/CLAUDE.md" ]]; then
            basename "$dir"
          fi
        done | LC_ALL=C sort
    )
  fi
fi

# 仅裁剪首尾空白（保留目录名内部空格），拒绝带路径分隔符的名字，避免 --repos 越界写入。
normalized=()
if (( ${#REPOS[@]} > 0 )); then
  for repo in "${REPOS[@]}"; do
    repo="${repo#"${repo%%[![:space:]]*}"}"
    repo="${repo%"${repo##*[![:space:]]}"}"
    [[ -n "$repo" ]] || continue
    if [[ "$repo" == */* || "$repo" == "." || "$repo" == ".." ]]; then
      printf '错误: 仓库名不能包含路径分隔符: %s\n' "$repo" >&2
      exit 1
    fi
    normalized+=("$repo")
  done
fi
if (( ${#normalized[@]} == 0 )); then
  printf '错误: 在 %s 下没有发现候选仓库（需含 .git、AI-GOVERNANCE.md、AGENTS.md 或 CLAUDE.md）；用 --repos 显式指定。\n' "$TARGET_ROOT" >&2
  exit 1
fi
REPOS=("${normalized[@]}")

real_repositories=0

source "$REPO_DIR/templates/project/kit/scripts/governance/_python.sh"
py_cmd="$(resolve_gov_python)"

snapshot_is_generated() {
  [[ -f "$1" ]] && "$py_cmd" -B -X utf8 "$SNAPSHOT" "$1"
}

validate_snapshot() {
  local repo_path="$1" dest="$1/AI-GOVERNANCE.md" project_status
  if [[ "$repo_path" -ef "$REPO_DIR" ]]; then
    printf '错误: 禁止把项目治理快照写入治理仓自身: %s\n' "$repo_path" >&2
    exit 1
  fi
  if [[ -L "$repo_path" || ! -d "$repo_path" || -L "$dest" || ( -e "$dest" && ! -f "$dest" ) ]]; then
    printf '错误: 目标仓库或快照类型不安全: %s\n' "$dest" >&2
    exit 1
  fi
  if [[ "$mode" == write ]] &&
    { [[ -e "$repo_path/.git" || -L "$repo_path/.git" ]] ||
      git -C "$repo_path" rev-parse --git-dir >/dev/null 2>&1; }; then
    real_repositories=1
    project_status="$(git -C "$repo_path" status --porcelain --untracked-files=all -- AI-GOVERNANCE.md)"
    if [[ -n "$project_status" ]]; then
      # 未提交的快照若是自洽的脚本产物（上次同步写了但没提交），可以覆盖；
      # 否则是人工改动，拒绝覆盖。
      if ! snapshot_is_generated "$dest"; then
        printf '错误: 快照有未提交的人工改动，拒绝覆盖: %s\n' "$dest" >&2
        printf '      若确认要丢弃本地改动，先 git checkout -- %s\n' "$dest" >&2
        exit 1
      fi
    elif [[ -f "$dest" ]] && ! git -C "$repo_path" ls-files --error-unmatch -- AI-GOVERNANCE.md >/dev/null 2>&1; then
      printf '错误: 快照未被 Git 跟踪，拒绝覆盖: %s\n' "$dest" >&2
      exit 1
    fi
  elif [[ "$mode" == write && -f "$dest" ]] && ! snapshot_is_generated "$dest"; then
    # 非 Git 项目没有版本兜底：只覆盖自洽的脚本产物，人工编写或改过的快照拒绝覆盖。
    printf '错误: 快照不是自洽的脚本产物（可能含人工改动），非 Git 项目无法恢复，拒绝覆盖: %s\n' "$dest" >&2
    exit 1
  fi
}

# 同目录发布新文件时，如果目标在预检后出现，禁止替换它。
publish_new_snapshot() {
  "$py_cmd" - "$1" "$2" <<'PY'
import os
import sys

source, target = sys.argv[1:]
try:
    if os.name == "nt":
        os.rename(source, target)
    else:
        os.link(source, target)
        os.unlink(source)
except FileExistsError:
    sys.exit(f"错误: 同步期间出现新快照，拒绝覆盖: {target}")
except OSError as exc:
    sys.exit(f"错误: 无法发布快照: {exc}")
PY
}

snapshot_existed=()
for repo in "${REPOS[@]}"; do
  repo_path="$TARGET_ROOT/$repo"
  if [[ -f "$repo_path/AI-GOVERNANCE.md" ]]; then
    snapshot_existed+=(1)
  else
    snapshot_existed+=(0)
  fi
  validate_snapshot "$repo_path"
done

if [[ "$real_repositories" == 1 ]]; then
  release_commit="$(git -C "$REPO_DIR" rev-parse HEAD)"
  bash "$REPO_DIR/scripts/internal/check-version-bump.sh"
  # 只信本次查询的远端 HEAD。遗留的跟踪引用和并发 fetch 写入的 FETCH_HEAD 都不代表发布状态。
  if ! git -C "$REPO_DIR" remote get-url origin >/dev/null 2>&1; then
    printf '错误: 治理仓未配置 origin，无法确认已发布基线，拒绝同步。\n' >&2
    exit 1
  fi
  if ! published="$(git -C "$REPO_DIR" ls-remote --exit-code origin HEAD |
      awk '$2 == "HEAD" {print $1}')" || [[ -z "$published" ]]; then
    printf '错误: 无法确认 origin 默认分支，拒绝同步。\n' >&2
    exit 1
  fi
  if [[ "$release_commit" != "$published" ]]; then
    printf '错误: 治理提交与 origin 默认分支不一致（本地可能落后或尚未发布），拒绝同步。\n' >&2
    exit 1
  fi
fi

tmp_base="${TMPDIR:-/tmp}"
tmp_base="${tmp_base%/}"
tmp_dir="$(mktemp -d "$tmp_base/agents-governance-sync.XXXXXX")"
staged_file=
cleanup() {
  [[ -z "$staged_file" ]] || rm -f "$staged_file"
  rm -rf "$tmp_dir"
}
trap cleanup EXIT

if [[ "$real_repositories" == 1 ]]; then
  git -C "$REPO_DIR" show "$release_commit:VERSION" >"$tmp_dir/VERSION"
  version_source="$tmp_dir/VERSION"
else
  version_source="$VERSION_FILE"
fi
version="$(sed -n '1p' "$version_source")"
if [[ "$(awk 'END { print NR }' "$version_source")" != 1 ||
  ! "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
  printf '错误: VERSION 必须只包含一行严格的 SemVer。\n' >&2
  exit 1
fi

if [[ "$real_repositories" == 1 ]]; then
  git -C "$REPO_DIR" show "$release_commit:templates/project/AI-GOVERNANCE.md" >"$tmp_dir/template.md"
  TEMPLATE="$tmp_dir/template.md"
fi
"$py_cmd" -B -X utf8 "$SNAPSHOT" "$TEMPLATE" --render "$version" "$tmp_dir/final.md"

mismatch=0
for i in "${!REPOS[@]}"; do
  repo_path="$TARGET_ROOT/${REPOS[$i]}"
  dest="$repo_path/AI-GOVERNANCE.md"
  if [[ "$mode" == "check" ]]; then
    if [[ ! -f "$dest" ]]; then
      printf '不一致: %s 不存在\n' "$dest" >&2
      mismatch=1
    elif ! cmp -s "$tmp_dir/final.md" "$dest"; then
      printf '不一致: %s 与模板 %s 生成结果不同\n' "$dest" "$version" >&2
      mismatch=1
    else
      printf '✓ %s\n' "$dest"
    fi
  elif ! cmp -s "$tmp_dir/final.md" "$dest"; then
    staged_file="$(mktemp "$repo_path/.governance.XXXXXX")"
    cp -p "$tmp_dir/final.md" "$staged_file"
    validate_snapshot "$repo_path"
    if [[ "${snapshot_existed[$i]}" == 0 ]]; then
      publish_new_snapshot "$staged_file" "$dest"
    elif [[ -f "$dest" ]]; then
      mv -f "$staged_file" "$dest"
    else
      printf '错误: 快照在同步期间被移除: %s\n' "$dest" >&2
      exit 1
    fi
    staged_file=
    printf '已更新: %s\n' "$dest"
  fi
done

if [[ "$mode" == "check" ]]; then
  if (( mismatch > 0 )); then
    printf '==> 项目治理快照校验未通过；运行 bash scripts/gov project sync 重新生成。\n' >&2
    exit 1
  fi
  printf '==> 项目治理快照与模板一致 (baseline-version=%s)\n' "$version"
else
  printf '==> 项目治理快照已更新 (baseline-version=%s)\n' "$version"
fi
