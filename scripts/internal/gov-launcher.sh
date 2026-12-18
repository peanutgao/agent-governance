#!/usr/bin/env bash
# 稳定命令入口：安装到 ~/.local/bin/gov，从任意目录定位受管治理仓并转发到 scripts/gov。
# 不覆盖已存在的同名命令；可用 AGENTS_GOVERNANCE_REPO 显式指定受管仓。
set -euo pipefail

find_repo() {
  if [[ -n "${AGENTS_GOVERNANCE_REPO:-}" ]]; then
    local explicit="${AGENTS_GOVERNANCE_REPO%/}"
    if [[ -f "$explicit/scripts/gov" ]]; then
      printf '%s\n' "$explicit"
      return 0
    fi
    printf '错误: AGENTS_GOVERNANCE_REPO 指向的目录缺少 scripts/gov: %s\n' "$explicit" >&2
    return 1
  fi
  local -a candidates=(
    "$HOME/.local/share/agents-governance/bootstrap/repo"
    "$HOME/.local/share/agent-governance/bootstrap/repo"
    "$HOME/.local/share/agents-governance/repo"
  )
  local candidate
  for candidate in "${candidates[@]}"; do
    if [[ -f "$candidate/scripts/gov" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  # 最后尝试读取安装记录中登记的仓库路径。
  local record="$HOME/.local/state/agents-governance/installation.json"
  if [[ -f "$record" ]]; then
    python3 - "$record" <<'PY' 2>/dev/null || true
import json, sys
from pathlib import Path
try:
    repo = json.load(open(sys.argv[1], encoding="utf-8")).get("repo")
    if repo and Path(repo, "scripts", "gov").is_file():
        print(repo)
except Exception:
    pass
PY
  fi
  return 1
}

repo="$(find_repo)" || {
  printf '错误: 未找到受管治理仓。设置 AGENTS_GOVERNANCE_REPO 指向仓库根目录，或重新运行引导安装。\n' >&2
  exit 1
}
exec bash "$repo/scripts/gov" "$@"
