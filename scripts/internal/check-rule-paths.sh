#!/usr/bin/env bash
# check-rule-paths.sh — 校验规则与文档中引用的路径仍然存在
#
# 用法:
#   bash scripts/gov check paths [--list]               # 默认：静态检查仓内相对路径引用（CI 安全）
#   bash scripts/gov check paths --installed [--list]   # 检查规则内 ~/ 与 $HOME/ 本机已分发路径
#
# 背景：规则文件里的硬编码路径会随目录调整静默失效（context rot）。
# 默认模式只校验仓库内路径，不依赖任何机器的 $HOME 安装状态，可直接跑在 CI 与新设备上；
# --installed 模式用于分发完成后在本机核对用户级入口路径是否可达。
set -euo pipefail

_self="${BASH_SOURCE[0]:-}"
[[ -f "$_self" ]] || _self="$0"
REPO_DIR="$(cd "$(dirname "$_self")/../.." && pwd)"
cd "$REPO_DIR"

# 被检查的规则与文档源（默认静态模式）。
REPO_RULE_FILES=(
  AGENTS.md
  global/AGENTS.md
  templates/project/AI-GOVERNANCE.md
  README.md
  onboarding.md
  skills/README.md
  skills/local/ys-ai-change-flow/SKILL.md
  skills/local/ys-ai-change-flow/references/full-flow.md
  skills/local/ys-project-governance/SKILL.md
  skills/local/ys-project-governance/references/new-project-stages.md
  skills/local/ys-project-governance/references/existing-repo-onboarding.md
  skills/local/ys-project-governance/references/project-layouts.md
  skills/local/ys-project-governance/references/legacy-project-cleanup.md
  skills/local/ys-project-governance/references/cross-repo-handoff.md
  skills/local/ys-doc-check/SKILL.md
  skills/local/ys-ui-discipline/SKILL.md
  skills/local/ys-code-audit/SKILL.md
)

# 检查本机已分发路径（--installed 模式）的规则源。
INSTALLED_RULE_FILES=(
  global/AGENTS.md
  templates/project/AI-GOVERNANCE.md
  README.md
  onboarding.md
  skills/README.md
  skills/local/ys-ai-change-flow/SKILL.md
  skills/local/ys-project-governance/SKILL.md
  skills/local/ys-doc-check/SKILL.md
  skills/local/ys-ui-discipline/SKILL.md
  skills/local/ys-code-audit/SKILL.md
)

# --installed 模式下的豁免路径（非本仓受管副本、历史退役说明或按需创建的状态目录）。
EXEMPT_INSTALLED_PATHS=(
  "~/.claude/settings.json"
  "~/.codex/.gov-backup/"
  "~/.codex/ai-change-implementation-prompt.md"
  "~/.codex/skills"
  "~/.local/state/agents-governance/skills"
  "~/.local/state/agents-governance/verify"
  "~/.local/bin/gov"
  "~/.agents/skills"
  "~/.claude/skills"
  "~/.pi/agent/skills"
  "~/.config/opencode/skills"
  "~/.dsh/skills"
  "~/.commandcode/skills"
  "~/.omp/agent/skills"
  "~/.workbuddy-ai/skills"
  "~/.zcode/skills"
  "~/.gemini/config/skills"
  "~/.gemini/GEMINI.md"
  "~/.gemini/antigravity-cli/skills"
  "~/.gemini/skills"
)

mode="repo"
list_only=0

usage() {
  printf '用法: bash scripts/gov check paths [--installed] [--list]\n' >&2
}

while [[ "$#" -gt 0 ]]; do
  case "$1" in
    --installed) mode="installed" ;;
    --list) list_only=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage; exit 2 ;;
  esac
  shift
done

is_exempt_installed() {
  local raw="$1" item
  for item in "${EXEMPT_INSTALLED_PATHS[@]}"; do
    if [[ "$raw" == "$item" || "$raw" == "${item%/}" || "$raw/" == "$item" ]]; then
      return 0
    fi
  done
  return 1
}

strip_trailing_punct() {
  local val="$1"
  while [[ -n "$val" ]]; do
    case "${val: -1}" in
      '.'|','|';'|':'|')'|']'|'"'|"'"|'`') val="${val%?}" ;;
      *) break ;;
    esac
  done
  printf '%s' "$val"
}

if [[ "$mode" == repo ]]; then
  source templates/project/kit/scripts/governance/_python.sh
  PY_CMD="$(resolve_gov_python)"
  exec "$PY_CMD" -B -X utf8 - "$list_only" "${REPO_RULE_FILES[@]}" <<'PYTHON'
import re
import runpy
import sys
from pathlib import Path

kit = runpy.run_path("templates/project/kit/scripts/governance/check-doc-links.py")
root = Path.cwd().resolve()
list_only = sys.argv[1] == "1"
rules = [p for p in map(root.joinpath, sys.argv[2:]) if p.is_file() and kit["within_root"](root, p)]
entries = []

# 规则内的受管裸路径按仓库根目录解析，Skill 的 references/ 按所在目录解析。
# Markdown 目标交给项目脚手架的同一解析器，避免含括号、空格的路径被裸路径正则截断。
bare_path = re.compile(
    r"(?<![A-Za-z0-9_./~-])(?:global|scripts|skills|templates|tests|\.github|\.githooks|references)/"
    r"[A-Za-z0-9._/@*-]+"
)
for rule in rules:
    rel = rule.relative_to(root).as_posix()
    paths = set()
    for line in rule.read_text(encoding="utf-8").splitlines():
        if not kit["REF_DEF_RE"].match(line):
            paths.update(bare_path.findall(kit["strip_md_links_from_raw"](line)))
    for path in sorted(paths):
        if "*" in path or "..." in path:
            continue
        path = path.rstrip(".")
        if path.startswith("references/"):
            if not rel.startswith("skills/local/"):
                continue
            target = rule.parent / path
        else:
            target = root / path
        entries.append({
            "file": rel,
            "raw": path,
            "resolved": target.relative_to(root).as_posix(),
            "ok": kit["within_root"](root, target) and target.exists(),
        })

# 指南与规则中的锚点是下游项目示例，只检查 Markdown 链接。
entries.extend(kit["check_documents"](root, rules, check_anchors=False)["entries"])
for section in ("specs", "adr", "todos", "guides"):
    folder = root / "docs" / section
    if not kit["within_root"](root, folder):
        continue
    docs = sorted(
        doc for doc in folder.rglob("*.md")
        if "archive" not in doc.relative_to(folder).parts and not doc.is_symlink() and doc.is_file()
    )
    entries.extend(kit["check_documents"](root, docs, check_anchors=section != "guides")["entries"])

if list_only:
    for entry in entries:
        print(f"{entry['file']:<52} {entry['raw']} -> {entry['resolved']}")
    print(f"==> 共 {len(entries)} 条仓内路径引用。")
    sys.exit(0)

missing = [e for e in entries if not e["ok"]]
if missing:
    print(f"错误: 规则文件引用了 {len(missing)} 个不存在的仓内路径：", file=sys.stderr)
    for entry in missing:
        print(f"  {entry['file']} → {entry['raw']}", file=sys.stderr)
    print("\n改法：更新路径，或从规则里删掉这条引用。", file=sys.stderr)
    sys.exit(1)
print(f"==> 规则内 {len(entries)} 条仓内路径引用全部可达。")
PYTHON
fi

failures=0
checked=0
declare -a missing=()

check_installed_paths() {
  local rule raw path
  for rule in "${INSTALLED_RULE_FILES[@]}"; do
    [[ -f "$rule" ]] || continue
    while IFS= read -r raw; do
      [[ -n "$raw" ]] || continue
      raw="$(strip_trailing_punct "$raw")"
      [[ -n "$raw" ]] || continue

      case "$raw" in
        *'*'*|*'<'*|*'>'*|*'...'*) continue ;;
      esac

      if is_exempt_installed "$raw"; then
        continue
      fi

      checked=$((checked + 1))
      path="${raw//\$HOME/$HOME}"
      path="${path/#\~/$HOME}"
      path="${path%"${path##*[![:space:]]}"}"

      if [[ "$list_only" == 1 ]]; then
        printf '%-52s %s\n' "$rule" "$raw"
        continue
      fi

      if [[ ! -e "$path" ]]; then
        missing+=("$rule → $raw")
        failures=$((failures + 1))
      fi
    done < <(
      grep -oE '(~|\$HOME)/[^ `"'"'"'（）()，。、；:」』】》]+' "$rule" 2>/dev/null | LC_ALL=C sort -u || true
    )
  done
}

check_installed_paths
label="本机绝对路径"

if [[ "$list_only" == 1 ]]; then
  printf '==> 共 %d 条%s引用。\n' "$checked" "$label"
  exit 0
fi

if (( failures > 0 )); then
  printf '错误: 规则文件引用了 %d 个不存在的%s：\n' "$failures" "$label" >&2
  for item in "${missing[@]}"; do
    printf '  %s\n' "$item" >&2
  done
  printf '\n改法：更新路径，或从规则里删掉这条引用。\n' >&2
  exit 1
fi

printf '==> 规则内 %d 条%s引用全部可达。\n' "$checked" "$label"
