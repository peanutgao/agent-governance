#!/usr/bin/env bash
# 引导脚本语法、Python 编译、PowerShell ASCII 约束与规则仓库卫生回归测试。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
failures=0

pass() { printf 'PASS %s\n' "$1"; }
fail() {
  printf 'FAIL %s\n' "$1" >&2
  failures=$((failures + 1))
}

py_cmd=python3
case "$(uname -s)" in
  MINGW*|MSYS*) py_cmd=python; export PYTHONUTF8=1 ;;
esac

# 1. 全部 Shell 脚本与钩子语法检查。
syntax_ok=1
for file in "$ROOT_DIR"/scripts/gov "$ROOT_DIR"/scripts/*.sh "$ROOT_DIR"/scripts/internal/*.sh "$ROOT_DIR"/.githooks/* "$ROOT_DIR"/tests/*.sh; do
  [[ -f "$file" ]] || continue
  if ! bash -n "$file" 2>&1; then
    printf '  syntax error: %s\n' "$file" >&2
    syntax_ok=0
  fi
done
[[ "$syntax_ok" == 1 ]] && pass all-shell-scripts-syntax || fail all-shell-scripts-syntax

# 2. Python 脚本语法编译检查（无副作用不落 __pycache__，不依赖调用方 CWD）。
if "$py_cmd" -B - "$ROOT_DIR" <<'PY'
import ast, pathlib, sys
root = pathlib.Path(sys.argv[1])
for rel in (
    "scripts/internal/skills.py", "scripts/internal/skills_store.py", "scripts/internal/verify.py",
    "scripts/internal/init_project_governance.py", "scripts/internal/governance_snapshot.py",
    "scripts/internal/claude_settings.py", "tests/skills.py", "tests/verify.py", "tests/claude_settings.py",
):
    path = root / rel
    ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
PY
then
  pass python-scripts-parse
else
  fail python-scripts-parse
fi

# 3. bootstrap.ps1 必须纯 ASCII（PowerShell 5.1 无 BOM UTF-8 安全）且含本地仓库根校验。
if "$py_cmd" -B - "$ROOT_DIR/scripts/bootstrap.ps1" <<'PY'
import pathlib, sys
raw = pathlib.Path(sys.argv[1]).read_bytes()
non_ascii = [b for b in raw if b >= 0x80]
if non_ascii:
    raise SystemExit(f"bootstrap.ps1 contains {len(non_ascii)} non-ASCII byte(s)")
text = raw.decode("ascii")
for token in ("Resolve-LocalBootstrapScript", "Test-RuntimeReady", "VERSION", "$govScript", "'gov'"):
    if token not in text:
        raise SystemExit(f"bootstrap.ps1 missing required guard: {token}")
PY
then
  pass bootstrap-ps1-ascii-and-guards
else
  fail bootstrap-ps1-ascii-and-guards
fi

# 启动器变化后，远程安装命令和二次下载都必须在执行前核对新版摘要。
if "$py_cmd" -B - "$ROOT_DIR" <<'PY'
import hashlib, pathlib, re, sys
root = pathlib.Path(sys.argv[1])
guide = (root / "onboarding.md").read_text(encoding="utf-8")
ps1 = (root / "scripts/bootstrap.ps1").read_text(encoding="ascii")
for text, name, launch in (
    (guide, "bootstrap.sh", 'bash "$launcher"'),
    (guide, "bootstrap.ps1", 'powershell.exe -NoProfile'),
    (ps1, "bootstrap.sh", '& $bash --noprofile'),
):
    digest = hashlib.sha256((root / "scripts" / name).read_bytes()).hexdigest()
    start = text.index("/" + name)
    if digest not in text[start:text.index(launch)]:
        raise SystemExit(f"{name}: missing or stale launcher checksum before {launch}")

for workflow in (
    ".github/workflows/commit-policy.yml",
    ".github/workflows/reusable-governance-gate.yml",
    "templates/project/kit/.github/workflows/ai-governance.yml",
):
    content = (root / workflow).read_text(encoding="utf-8")
    for ref in re.findall(r"^\s*#?\s*(?:-\s*)?uses:\s*(\S+)", content, re.M):
        if not ref.startswith("./") and not re.fullmatch(r"[^@]+@[a-f0-9]{40}", ref.strip("\"'")):
            raise SystemExit(f"{workflow}: expected action pinned to a commit, found {ref}")

# 校验 JSON / TOML 模板语法，防止护栏与组织模板静默损坏。
import json
for rel in (
    "templates/project/kit/governance.config.json",
    "templates/project/kit/governance.verify.json",
    "templates/project/kit/.claude/settings.json",
    "templates/org/claude/managed-settings.json",
):
    obj = json.loads((root / rel).read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise SystemExit(f"{rel}: expected JSON object")

toml_path = root / "templates/org/codex/requirements.toml"
toml_text = toml_path.read_text(encoding="utf-8")
try:
    import tomllib  # Python >= 3.11
    parsed = tomllib.loads(toml_text)
    if not isinstance(parsed, dict) or "allowed_approval_policies" not in parsed or "allowed_sandbox_modes" not in parsed:
        raise SystemExit("requirements.toml missing required keys")
except ModuleNotFoundError:
    for key in ("allowed_approval_policies", "allowed_sandbox_modes"):
        if f"{key} =" not in toml_text:
            raise SystemExit(f"requirements.toml missing {key}")
PY
then
  pass launcher-checksums-and-action-pins
else
  fail launcher-checksums-and-action-pins
fi

# 4. gov install / bootstrap.sh 参数错误必须失败关闭。
set +e
bash "$ROOT_DIR/scripts/gov" install --unknown >/dev/null 2>&1
install_bad_code=$?
bash "$ROOT_DIR/scripts/bootstrap.sh" --unknown >/dev/null 2>&1
bootstrap_bad_code=$?
set -e
[[ "$install_bad_code" -eq 2 ]] && pass install-rejects-extra-args || fail install-rejects-extra-args
[[ "$bootstrap_bad_code" -eq 1 ]] && pass bootstrap-rejects-extra-args || fail bootstrap-rejects-extra-args

# 5. 规则正文字节预算与关键文档卫生不变量（防陈旧引用回流、常驻体积膨胀与隐私入仓）。
agents_bytes="$(wc -c <"$ROOT_DIR/global/AGENTS.md" | tr -d '[:space:]')"
tpl_bytes="$(wc -c <"$ROOT_DIR/templates/project/AI-GOVERNANCE.md" | tr -d '[:space:]')"
kit_agents_bytes="$(wc -c <"$ROOT_DIR/templates/project/kit/AGENTS.md" | tr -d '[:space:]')"
session_bytes=$((agents_bytes + tpl_bytes + kit_agents_bytes))
(( agents_bytes <= 7500 )) && pass global-agents-within-7500-bytes || fail "global-agents-within-7500-bytes ($agents_bytes)"
(( tpl_bytes <= 12000 )) && pass template-within-12000-bytes || fail "template-within-12000-bytes ($tpl_bytes)"
(( session_bytes <= 22000 )) && pass session-context-within-22000-bytes || fail "session-context-within-22000-bytes ($session_bytes)"

# 下游项目与 kit 按编号引用这些模板章节，重排时编号须保持稳定。
anchors_ok=1
for anchor in '1. 规则边界' '2. 正确性来源' '8. 多 Agent 并发' '11. 验证分层' '13. 依赖准入' '14. 数据、安全' '15. 禁改区' '16. Git 提交作者归属'; do
  # 只认行首的真实标题，注释或正文里的同名文本不算。
  awk -v a="## $anchor" 'index($0, a) == 1 { found = 1 } END { exit !found }' "$ROOT_DIR/templates/project/AI-GOVERNANCE.md" ||
    { anchors_ok=0; printf 'missing template anchor: %s\n' "$anchor" >&2; }
done
(( anchors_ok )) && pass template-section-anchors-stable || fail template-section-anchors-stable

if "$py_cmd" -B - "$ROOT_DIR" <<'PY'
import hashlib, pathlib, re, sys
root = pathlib.Path(sys.argv[1])
stale = re.compile(r"global/ai-change-implementation-prompt\.md|global/git-hooks|~/\.codex/git-hooks|三仓|grill-with-docs|fill_fillable_fields|PDF skill|秒级快检|针对性单测|V1 已通过")
# 历史私有项目名只存摘要，扫描复合目录名中的连续子串，避免在报错中回显原文。
blocked = "92a5f10370b0e96047fb17929d0a685ed47834991dd64b158aae9d1533d5f8d1"
paths = [root / name for name in ("AGENTS.md", "README.md", "onboarding.md")]
for folder in ("global", "scripts", "skills", "templates"):
    paths.extend(p for p in (root / folder).rglob("*") if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts)
for path in paths:
    data = path.read_bytes()
    if stale.search(data.decode("utf-8", errors="replace")):
        raise SystemExit(f"Stale reference in {path.relative_to(root)}")
    if any(hashlib.sha256(m[1]).hexdigest() == blocked for m in re.finditer(rb"(?=([a-z]{7}))", data.lower())):
        raise SystemExit(f"Private project reference in {path.relative_to(root)}")
PY
then
  pass no-stale-references-or-leaks
else
  fail no-stale-references-or-leaks
fi

if [[ -n "$(git -C "$ROOT_DIR" ls-files .workbuddy-ai)" ]]; then
  fail personal-memory-not-tracked
else
  pass personal-memory-not-tracked
fi

if (( failures > 0 )); then
  printf '%d bootstrap/hygiene check(s) failed.\n' "$failures" >&2
  exit 1
fi
printf 'All bootstrap and hygiene checks passed.\n'
