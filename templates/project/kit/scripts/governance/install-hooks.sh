#!/usr/bin/env bash
# Activate project-local Git hooks (.githooks) without clobbering existing Husky/Lefthook setups.
set -euo pipefail

force=0
while [[ "$#" -gt 0 ]]; do
  case "$1" in
    --force) force=1; shift ;;
    -h|--help) printf '用法: bash scripts/governance/install-hooks.sh [--force]\n' >&2; exit 0 ;;
    *) printf '未知参数: %s\n' "$1" >&2; exit 2 ;;
  esac
done

REPO_ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if ! git_root="$(git -C "$REPO_ROOT" rev-parse --show-toplevel 2>/dev/null)" ||
   [[ ! "$REPO_ROOT" -ef "$git_root" ]]; then
  printf '错误: %s 必须是 Git 工作树根目录，拒绝修改其他仓库的钩子。\n' "$REPO_ROOT" >&2
  exit 1
fi
commit_hook="$REPO_ROOT/.githooks/commit-msg"
if [[ -L "$REPO_ROOT/.githooks" || -L "$commit_hook" || ! -f "$commit_hook" ]]; then
  printf '错误: 缺少项目本地 commit-msg 常规文件或路径为软链。\n' >&2
  exit 1
fi

refuse() {
  printf '错误: %s\n' "$1" >&2
  printf '      请在现有 commit-msg 钩子中调用 .githooks/commit-msg；或传 --force 改用 .githooks（原有钩子将不再生效）。\n' >&2
  exit 1
}

# 按实际生效的钩子来源判断：任一作用域的 core.hooksPath，否则仓库钩子目录里的可执行钩子。
# 设置 core.hooksPath 会让原来源中的全部钩子失效，不只是 commit-msg。
existing="$(git -C "$REPO_ROOT" config --get core.hooksPath 2>/dev/null || true)"
if [[ "$existing" != ".githooks" && "$force" != 1 ]]; then
  if [[ -n "$existing" ]]; then
    refuse "当前已配置 core.hooksPath=$existing（例如 Husky/Lefthook 或全局钩子），拒绝覆盖。"
  fi
  hooks_dir="$(git -C "$REPO_ROOT" rev-parse --git-path hooks)"
  [[ "$hooks_dir" == /* ]] || hooks_dir="$REPO_ROOT/$hooks_dir"
  active_hooks=""
  for hook in "$hooks_dir"/*; do
    if [[ -f "$hook" && -x "$hook" && "$hook" != *.sample ]]; then
      active_hooks="$active_hooks ${hook##*/}"
    fi
  done
  if [[ -n "$active_hooks" ]]; then
    refuse "$hooks_dir 已有生效钩子（${active_hooks# }），启用 .githooks 会让它们失效，拒绝覆盖。"
  fi
fi

# 只改索引中的可执行位，沿用已暂存的 blob，不把工作区未暂存的内容带进索引。
for tracked in .githooks/commit-msg scripts/governance/check-commit-attribution.sh scripts/governance/install-hooks.sh scripts/governance/_python.sh scripts/governance/verify.sh; do
  [[ -f "$REPO_ROOT/$tracked" && ! -L "$REPO_ROOT/$tracked" ]] || continue
  chmod +x "$REPO_ROOT/$tracked"
  entry="$(git -C "$REPO_ROOT" ls-files -s -- "$tracked" 2>/dev/null || true)"
  [[ -n "$entry" ]] || continue
  read -r mode blob stage _ <<<"$entry"
  if [[ "$mode" == 100644 && "$stage" == 0 ]]; then
    git -C "$REPO_ROOT" update-index --cacheinfo "100755,$blob,$tracked" >/dev/null 2>&1 || true
  fi
done
[[ -x "$commit_hook" ]] || { printf '错误: commit-msg 不可执行。\n' >&2; exit 1; }
git -C "$REPO_ROOT" config --local core.hooksPath .githooks
[[ "$(git -C "$REPO_ROOT" config --get core.hooksPath)" == .githooks ]] ||
  { printf '错误: 项目钩子路径未生效。\n' >&2; exit 1; }
printf '✓ 已启用项目本地 Git 钩子（core.hooksPath=.githooks）。\n'
