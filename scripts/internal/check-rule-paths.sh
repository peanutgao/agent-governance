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
REPO_DIR_PHYS="$(cd "$REPO_DIR" && pwd -P)"
cd "$REPO_DIR"

# 被检查的规则与文档源（默认静态模式）。
REPO_RULE_FILES=(
  AGENTS.md
  global/AGENTS.md
  templates/project/AI-GOVERNANCE.md
  README.md
  onboarding.md
  skills/README.md
  skills/local/ai-change-flow/SKILL.md
  skills/local/ai-change-flow/references/full-flow.md
  skills/local/ys-project-governance/SKILL.md
  skills/local/ys-project-governance/references/new-project-stages.md
  skills/local/ys-project-governance/references/existing-repo-onboarding.md
  skills/local/ys-project-governance/references/project-layouts.md
  skills/local/ys-project-governance/references/legacy-project-cleanup.md
  skills/local/ys-project-governance/references/cross-repo-handoff.md
  skills/local/ys-doc-gardening/SKILL.md
  skills/local/ys-ui-copy-discipline/SKILL.md
)

# 检查本机已分发路径（--installed 模式）的规则源。
INSTALLED_RULE_FILES=(
  global/AGENTS.md
  templates/project/AI-GOVERNANCE.md
  README.md
  onboarding.md
  skills/README.md
  skills/local/ai-change-flow/SKILL.md
  skills/local/ys-project-governance/SKILL.md
  skills/local/ys-doc-gardening/SKILL.md
  skills/local/ys-ui-copy-discipline/SKILL.md
)

# --installed 模式下的豁免路径（非本仓受管副本、历史退役说明或按需创建的状态目录）。
EXEMPT_INSTALLED_PATHS=(
  "~/.claude/settings.json"
  "~/.codex/.gov-backup/"
  "~/.codex/ai-change-implementation-prompt.md"
  "~/.codex/skills"
  "~/.local/state/agent-governance/skills"
  "~/.local/state/agent-governance/verify"
  "~/.agents/skills"
  "~/.claude/skills"
  "~/.pi/agent/skills"
  "~/.config/opencode/skills"
  "~/.dsh/skills"
  "~/.commandcode/skills"
  "~/.omp/agent/skills"
  "~/.workbuddy-ai/skills"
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

# 过滤围栏代码块（遵循 CommonMark：<=3 缩进、结束围栏后仅空白；不用 {m,n} 以兼容旧版 mawk）。
strip_fenced_code() {
  awk '
    BEGIN { fence = ""; flen = 0 }
    {
      sub(/\r$/, "")
      if (fence != "") {
        if ($0 ~ /^[ ]?[ ]?[ ]?(```+|~~~+)[ \t]*$/) {
          s = $0
          gsub(/^[ ]+|[ \t]+$/, "", s)
          if (substr(s, 1, 1) == fence && length(s) >= flen) {
            fence = ""; flen = 0
          }
        }
        next
      }
      if ($0 ~ /^[ ]?[ ]?[ ]?(```+|~~~+)/) {
        s = $0
        sub(/^[ ]?[ ]?[ ]?/, "", s)
        ch = substr(s, 1, 1)
        n = 0
        while (substr(s, n + 1, 1) == ch) n++
        rest = substr(s, n + 1)
        if (!(ch == "`" && index(rest, "`") > 0)) {
          fence = ch; flen = n
          next
        }
      }
      print
    }
  ' "$1"
}

# 校验相对路径目标确实位于 $REPO_DIR 之内且存在（防止 ../../../../etc/hosts 逃逸误判为存在）。
path_exists_within_repo() {
  local target="$1"
  [[ -e "$target" ]] || return 1
  local dir_part base_part abs_dir
  if [[ -d "$target" ]]; then
    abs_dir="$(cd "$target" 2>/dev/null && pwd -P)" || return 1
    [[ "$abs_dir" == "$REPO_DIR_PHYS" || "$abs_dir" == "$REPO_DIR_PHYS"/* ]]
    return $?
  fi
  dir_part="$(dirname "$target")"
  base_part="$(basename "$target")"
  abs_dir="$(cd "$dir_part" 2>/dev/null && pwd -P)" || return 1
  [[ "$abs_dir" == "$REPO_DIR_PHYS" || "$abs_dir" == "$REPO_DIR_PHYS"/* ]] || return 1
  [[ -e "$abs_dir/$base_part" ]]
}

failures=0
checked=0
declare -a missing=()

check_markdown_links() {
  local rule="$1"
  local rule_dir raw cleaned resolved
  rule_dir="$(dirname "$rule")"
  while IFS= read -r raw; do
    [[ -n "$raw" ]] || continue
    cleaned="${raw#](}"
    cleaned="${cleaned%)}"
    cleaned="${cleaned%%[[:space:]]*}"
    cleaned="${cleaned%%#*}"
    cleaned="${cleaned%%\?*}"
    [[ -n "$cleaned" ]] || continue
    case "$cleaned" in
      http://*|https://*|mailto:*|tel:*|data:*|/*|*'<'*|*'>'*|*'*'*|*'...'*) continue ;;
    esac
    resolved="$rule_dir/$cleaned"
    checked=$((checked + 1))
    if [[ "$list_only" == 1 ]]; then
      printf '%-52s %s -> %s\n' "$rule" "$cleaned" "$resolved"
      continue
    fi
    if ! path_exists_within_repo "$resolved"; then
      missing+=("$rule → $cleaned")
      failures=$((failures + 1))
    fi
  done < <(
    strip_fenced_code "$rule" |
      sed -E 's/`[^`]+`//g' |
      grep -oE '\]\([^)]+\)' 2>/dev/null |
      LC_ALL=C sort -u || true
  )
}

check_doc_anchors() {
  local rule="$1"
  local rule_dir tok cleaned resolved
  rule_dir="$(dirname "$rule")"
  while IFS= read -r tok; do
    [[ -n "$tok" ]] || continue
    cleaned="${tok%%#*}"
    cleaned="${cleaned%%\?*}"
    cleaned="${cleaned%%::*}"
    # 剥离 :line、:line:col、:line-line 后缀（排除单字符盘符）
    cleaned="$(printf '%s' "$cleaned" | sed -E 's/:[0-9]+(:[0-9]+|-[0-9]+)?$//')"
    case "$cleaned" in
      ''|'-'|none|NONE|n/a|N/A|unverified|UNVERIFIED|无|暂无|待补|待补充|待填写|http://*|https://*|*'*'*|*'<'*|*'>'*|*'...'*) continue ;;
    esac
    if [[ "$cleaned" == ./* || "$cleaned" == ../* ]]; then
      resolved="$rule_dir/$cleaned"
    else
      resolved="${cleaned#/}"
    fi
    checked=$((checked + 1))
    if [[ "$list_only" == 1 ]]; then
      printf '%-52s %s -> %s\n' "$rule" "$tok" "$resolved"
      continue
    fi
    if ! path_exists_within_repo "$resolved"; then
      missing+=("$rule → $tok")
      failures=$((failures + 1))
    fi
  done < <(
    strip_fenced_code "$rule" | awk '
      {
        lc = tolower($0)
        if (lc !~ /^[ \t]*([-*][ \t]*)?(\*\*)?(code-anchors|test-anchors|related[ \t]+spec|related-spec)[ \t]*((\*\*)?[ \t]*(:|：)|(:|：)[ \t]*\*\*)/) next
        rhs = $0
        sub(/^[ \t]*([-*][ \t]*)?(\*\*)?[A-Za-z -]+(\*\*)?[ \t]*(:|：)[ \t]*(\*\*)?[ \t]*/, "", rhs)
        gsub(/\[[^]]*\]\([^)]*\)/, "", rhs)
        # 非贪婪剥离每个中文括号注释（避免贪婪 .* 吞掉两个注释中间的锚点，且不依赖多字节字符类）。
        while ((p1 = index(rhs, "（")) > 0) {
          rest = substr(rhs, p1 + length("（"))
          p2 = index(rest, "）")
          if (p2 == 0) break
          rhs = substr(rhs, 1, p1 - 1) substr(rest, p2 + length("）"))
        }
        # 剥离独立英文括号注释（保留路径片段如 (auth)/page.tsx）。
        gsub(/(^|[ \t])\([^)]*\)/, " ", rhs)
        gsub(/，/, ",", rhs)
        gsub(/、/, ",", rhs)
        gsub(/；/, ",", rhs)
        gsub(/;/, ",", rhs)
        n = split(rhs, arr, ",")
        for (i = 1; i <= n; i++) {
          t = arr[i]
          gsub(/^[ \t`]+|[ \t`]+$/, "", t)
          if (t != "") print t
        }
      }
    '
  )
}

check_repo_paths() {
  local rule raw cleaned resolved rule_dir doc_file
  for rule in "${REPO_RULE_FILES[@]}"; do
    [[ -f "$rule" ]] || continue
    rule_dir="$(dirname "$rule")"

    while IFS= read -r raw; do
      [[ -n "$raw" ]] || continue
      cleaned="${raw%%#*}"
      cleaned="$(strip_trailing_punct "$cleaned")"
      [[ -n "$cleaned" ]] || continue

      # 跳过模板占位符与通配符（如 <project>、*.md、YYYY-MM-DD）
      case "$cleaned" in
        *'*'*|*'<'*|*'>'*|*'...'*|*'$'*|*'~'*) continue ;;
      esac

      if [[ "$cleaned" == references/* ]]; then
        resolved="$rule_dir/$cleaned"
      else
        resolved="$cleaned"
      fi

      checked=$((checked + 1))
      if [[ "$list_only" == 1 ]]; then
        printf '%-52s %s -> %s\n' "$rule" "$cleaned" "$resolved"
        continue
      fi

      if ! path_exists_within_repo "$resolved"; then
        missing+=("$rule → $cleaned")
        failures=$((failures + 1))
      fi
    done < <(
      {
        # 1. 明确指向本仓受控目录的相对路径
        grep -oE '(^|[^A-Za-z0-9_./~-])(global|scripts|skills|templates|tests|\.github|\.githooks)/[A-Za-z0-9._/@*-]+' "$rule" 2>/dev/null |
          sed 's/^[^A-Za-z0-9_.]//' || true
        # 2. Skill 内部相对 references/ 路径（仅对 skills/local/* 下的文档生效）
        if [[ "$rule" == skills/local/* ]]; then
          grep -oE '(^|[^A-Za-z0-9_./~-])references/[A-Za-z0-9._/@*-]+' "$rule" 2>/dev/null |
            sed 's/^[^A-Za-z0-9_.]//' || true
        fi
      } | LC_ALL=C sort -u
    )

    # 3. Markdown 相对链接 [text](target)（排除围栏代码、行内代码、外部链接与仓外逃逸）
    check_markdown_links "$rule"
  done

  # 4. 本仓 docs/{specs,adr,todos,guides} 校验相对链接与 Spec 锚点，自动跳过 archive/（不扫下游项目裸路径示例）。
  for doc_dir in docs/specs docs/adr docs/todos docs/guides; do
    [[ -d "$doc_dir" ]] || continue
    while IFS= read -r doc_file; do
      [[ -n "$doc_file" ]] || continue
      check_markdown_links "$doc_file"
      if [[ "$doc_dir" != "docs/guides" ]]; then
        check_doc_anchors "$doc_file"
      fi
    done < <(find "$doc_dir" -type f -name '*.md' ! -path '*/archive/*' | LC_ALL=C sort)
  done
}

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

if [[ "$mode" == "installed" ]]; then
  check_installed_paths
  label="本机绝对路径"
else
  check_repo_paths
  label="仓内路径"
fi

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
