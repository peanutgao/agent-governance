#!/usr/bin/env python3
"""Standalone documentation link & Spec anchor reachability checker (stdlib-only)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

FENCE_OPEN_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
FENCE_CLOSE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*$")
REF_DEF_RE = re.compile(r"^\s{0,3}\[([^\]]+)\]:\s*(.+)$")
ANCHOR_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?(Code-Anchors|Test-Anchors|Related\s+Spec|Related-Spec)\s*(?:\*\*\s*[:：]|[:：]\s*\*\*|[:：])\s*(.+)$",
    re.I,
)
TEMPLATE_TOKEN_RE = re.compile(r"__[A-Z][A-Z0-9_]*__")
ENV_PLACEHOLDER_RE = re.compile(r"\$\{[^}]+\}")
ELLIPSIS_PLACEHOLDER_RE = re.compile(r"(?<!\[)\.\.\.(?![A-Za-z0-9_-]*\])")
ITALIC_PLACEHOLDER_RE = re.compile(r"^_[^_].*[^_]_$")
URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
SCHEMELESS_URI_PREFIXES = ("mailto:", "tel:", "sms:", "data:", "javascript:", "about:", "urn:", "blob:")
PLACEHOLDER_SENTINELS = {
    "", "-", "none", "n/a", "na", "unverified", "无", "暂无", "待补", "待补充", "待填写", "tbd", "todo",
}
DEFAULT_IGNORE_GLOBS = [
    "**/archive/**",
    "**/_template.md",
    "**/node_modules/**",
    "**/.git/**",
    "**/docs/references/**",
    "**/docs/generated/**",
]
PRUNE_DIR_NAMES = {".git", "node_modules", "archive", "__pycache__", ".venv", "venv", "DerivedData"}


def configure_stdio() -> None:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def norm_rel(p: str) -> str:
    rel = p.replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    return rel.rstrip("/")


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    pat = norm_rel(pattern)
    i, n, parts = 0, len(pat), ["^"]
    while i < n:
        if pat[i : i + 3] == "**/":
            parts.append("(?:.*/)?")
            i += 3
        elif pat[i : i + 3] == "/**" and i + 3 == n:
            parts.append("(?:/.*)?")
            i += 3
        elif pat[i : i + 2] == "**":
            parts.append(".*")
            i += 2
        elif pat[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pat[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def matches_any(rel: str, globs: Sequence[str]) -> bool:
    n = norm_rel(rel)
    return any(glob_to_regex(g).match(n) is not None for g in globs)


def is_external_uri(target: str) -> bool:
    low = target.lower()
    return bool(URI_SCHEME_RE.match(target)) or low.startswith(SCHEMELESS_URI_PREFIXES)


def has_placeholder(val: str) -> bool:
    stripped = val.strip()
    if stripped.lower() in PLACEHOLDER_SENTINELS:
        return True
    if any(tok in stripped for tok in ("<", ">", "*")):
        return True
    if ELLIPSIS_PLACEHOLDER_RE.search(stripped):
        return True
    if TEMPLATE_TOKEN_RE.search(stripped) or ENV_PLACEHOLDER_RE.search(stripped):
        return True
    if ITALIC_PLACEHOLDER_RE.match(stripped):
        return True
    return False


def is_valid_link_title(rest: str) -> bool:
    """CommonMark link title: empty or a single quoted title ('...', "...", or (...))."""
    s = rest.strip()
    if not s:
        return True
    pairs = {'"': '"', "'": "'", "(": ")"}
    opener = s[0]
    if opener not in pairs:
        return False
    closer = pairs[opener]
    i, n = 1, len(s)
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if s[i] == closer:
            return i == n - 1
        if opener == "(" and s[i] == "(":
            return False
        i += 1
    return False


def iter_non_fenced_lines(text: str) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    fence_char = ""
    fence_len = 0
    for idx, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if fence_char:
            cm = FENCE_CLOSE_RE.match(line)
            if cm and cm.group(1)[0] == fence_char and len(cm.group(1)) >= fence_len:
                fence_char, fence_len = "", 0
            continue
        om = FENCE_OPEN_RE.match(line)
        if om:
            marker, info = om.group(1), om.group(2)
            # CommonMark: backtick fence info strings cannot contain backticks.
            if not (marker[0] == "`" and "`" in info):
                fence_char, fence_len = marker[0], len(marker)
                continue
        out.append((idx, line))
    return out


def strip_inline_code(line: str) -> str:
    """Replace CommonMark inline code spans (1, 2, 3+ backticks) with spaces."""
    out: List[str] = []
    i, n = 0, len(line)
    while i < n:
        if line[i] != "`":
            out.append(line[i])
            i += 1
            continue
        start = i
        while i < n and line[i] == "`":
            i += 1
        tick_len = i - start
        j = i
        closed = -1
        while j < n:
            if line[j] != "`":
                j += 1
                continue
            cstart = j
            while j < n and line[j] == "`":
                j += 1
            if j - cstart == tick_len:
                closed = j
                break
        if closed != -1:
            out.append(" " * (closed - start))
            i = closed
        else:
            out.append("`" * tick_len)
    return "".join(out)


def find_link_closing_paren(line: str, start: int) -> int:
    """Find closing ')' of an inline Markdown link after an optional quoted title."""
    n = len(line)
    i = start
    while i < n and line[i] in " \t":
        i += 1
    if i < n and line[i] == ")":
        return i
    if i < n and line[i] in ('"', "'", "("):
        opener = line[i]
        closer = ")" if opener == "(" else opener
        i += 1
        while i < n:
            if line[i] == "\\" and i + 1 < n:
                i += 2
                continue
            if line[i] == closer:
                i += 1
                break
            i += 1
        while i < n and line[i] in " \t":
            i += 1
        return i if i < n and line[i] == ")" else -1
    return -1


def parse_link_destination(line: str, pos: int) -> Optional[Tuple[str, int]]:
    """Parse Markdown link destination starting right after '(' at pos.

    Supports angle-bracket destinations `(<path with spaces.md> "title")` and
    balanced parentheses `(src/app/(auth)/page.tsx "title")`, rejecting unquoted prose
    such as `[Enter](or click Submit)`.
    """
    n = len(line)
    while pos < n and line[pos] in " \t":
        pos += 1
    if pos >= n:
        return None
    if line[pos] == "<":
        end = pos + 1
        while end < n and line[end] != ">":
            if line[end] == "\\" and end + 1 < n:
                end += 2
                continue
            if line[end] == "\n":
                return None
            end += 1
        if end >= n:
            return None
        dest = line[pos + 1 : end]
        close = find_link_closing_paren(line, end + 1)
        if close == -1 or not is_valid_link_title(line[end + 1 : close]):
            return None
        return dest, close + 1

    start = pos
    depth = 0
    end = pos
    while end < n:
        ch = line[end]
        if ch == "\\" and end + 1 < n:
            end += 2
            continue
        if ch == "(":
            depth += 1
            end += 1
        elif ch == ")":
            if depth == 0:
                return line[start:end], end + 1
            depth -= 1
            end += 1
        elif ch in " \t" and depth == 0:
            dest = line[start:end]
            close = find_link_closing_paren(line, end + 1)
            if close == -1 or not is_valid_link_title(line[end + 1 : close]):
                return None
            return dest, close + 1
        else:
            end += 1
    return None


def extract_md_links(line: str) -> Tuple[List[str], List[Tuple[int, int]]]:
    """Extract inline Markdown link destinations (handling nested image badges)."""
    dests: List[str] = []
    spans: List[Tuple[int, int]] = []
    n = len(line)
    i = 0
    while i < n:
        if line[i] != "[":
            i += 1
            continue
        is_image = i > 0 and line[i - 1] == "!" and (i < 2 or line[i - 2] != "\\")
        depth = 1
        j = i + 1
        while j < n and depth > 0:
            if line[j] == "\\" and j + 1 < n:
                j += 2
                continue
            if line[j] == "[":
                depth += 1
            elif line[j] == "]":
                depth -= 1
            j += 1
        if depth != 0:
            i += 1
            continue
        if j < n and line[j] == "(":
            parsed = parse_link_destination(line, j + 1)
            if parsed is not None:
                dest, after = parsed
                if not is_image:
                    dests.append(dest.strip())
                    spans.append((i, after))
                i = after
                continue
        i += 1
    return dests, spans


def strip_md_links_from_raw(raw_line: str) -> str:
    """Remove inline Markdown links `[label](dest)` from a raw anchor value."""
    masked = strip_inline_code(raw_line)
    _, spans = extract_md_links(masked)
    if not spans:
        return raw_line
    parts: List[str] = []
    prev = 0
    for s, e in spans:
        parts.append(raw_line[prev:s])
        prev = e
    parts.append(raw_line[prev:])
    return "".join(parts)


def strip_ascii_paren_notes(text: str) -> str:
    """Strip standalone ASCII parenthetical remarks like ` (calls fn())` while keeping `src/(auth)/page.tsx`."""
    out: List[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i] == "(" and (i == 0 or text[i - 1] in " \t"):
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                j += 1
            if depth == 0 and (j == n or text[j] in " \t,，、;；"):
                i = j
                continue
        out.append(text[i])
        i += 1
    return "".join(out)


def parse_anchor_tokens(raw_value: str) -> List[str]:
    cleaned = strip_md_links_from_raw(raw_value)
    # 剥离中文括号注释与独立英文括号注释，保留路径片段如 src/app/(auth)/page.tsx。
    cleaned = re.sub(r"（[^）\n]*）", "", cleaned)
    cleaned = strip_ascii_paren_notes(cleaned)
    tokens: List[str] = []
    for item in re.split(r"[,，、;；]+", cleaned):
        tok = item.strip().strip("`").strip()
        if not tok or has_placeholder(tok):
            continue
        tokens.append(tok)
    return tokens


def strip_path_suffix(raw: str) -> str:
    # 先剥离 #fragment 与 ?query 再 URL 解码，避免 %23（如 c%23-guide.md#intro）被误切。
    val = raw.strip().split("#", 1)[0].split("?", 1)[0]
    val = unquote(val)
    if "::" in val:
        val = val.split("::", 1)[0]
    # 兼容 `path/to/file.py:42`、`file.py:42:1`、`file.py:10-20`（排除 Windows 盘符 `C:\`）。
    m = re.match(r"^(.+?):(\d+)(?::\d+|-\d+)?$", val)
    if m and not re.match(r"^[A-Za-z]$", m.group(1)):
        val = m.group(1)
    return val.strip()


def require_str_list(obj: Dict[str, Any], key: str, default: Sequence[str] = ()) -> List[str]:
    val = obj.get(key)
    if val is None:
        return list(default)
    if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
        raise ValueError(f"governance.config.json 的 `{key}` 必须是字符串数组。")
    return [norm_rel(x) for x in val if norm_rel(x)]


def load_config(root: Path) -> Dict[str, Any]:
    cfg_path = root / "governance.config.json"
    if not cfg_path.is_file():
        return {}
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("governance.config.json 顶层必须是 JSON 对象。")
    return data


def safe_resolve(target: Path) -> Optional[Path]:
    try:
        return target.resolve()
    except (OSError, RuntimeError):
        return None


def within_root(root: Path, target: Optional[Path]) -> bool:
    if target is None:
        return False
    res_root = safe_resolve(root)
    res_target = safe_resolve(target)
    if res_root is None or res_target is None:
        return False
    try:
        res_target.relative_to(res_root)
        return True
    except ValueError:
        return False


def discover_doc_files(root: Path, cfg: Dict[str, Any]) -> Tuple[List[Path], List[str]]:
    resolved_root = root.resolve()
    doc_cfg_raw = cfg.get("docLinks")
    if doc_cfg_raw is None:
        doc_cfg: Dict[str, Any] = {}
    elif isinstance(doc_cfg_raw, dict):
        doc_cfg = doc_cfg_raw
    else:
        raise ValueError("governance.config.json 的 `docLinks` 必须是 JSON 对象。")

    ignore_globs = list(DEFAULT_IGNORE_GLOBS) + require_str_list(doc_cfg, "ignoreGlobs")
    subtree_globs = [g for g in ignore_globs if g.endswith("/**")]
    extra_files = require_str_list(doc_cfg, "extraFiles")

    apps_raw = cfg.get("apps", [])
    if not isinstance(apps_raw, list) or not all(isinstance(a, dict) for a in apps_raw):
        raise ValueError("governance.config.json 的 `apps` 必须是对象数组。")

    apps: List[str] = []
    candidate_files: List[str] = ["AGENTS.md", "CLAUDE.md", ".github/copilot-instructions.md", *extra_files]
    candidate_dirs: List[str] = ["docs", *require_str_list(cfg, "specRoots"), *require_str_list(cfg, "todoRoots")]

    for app in apps_raw:
        aroot = norm_rel(str(app.get("root") or ""))
        if not aroot:
            continue
        apps.append(aroot)
        candidate_files.extend([f"{aroot}/AGENTS.md", f"{aroot}/CLAUDE.md"])
        app_spec_roots = require_str_list(app, "specRoots", [f"{aroot}/docs/specs", f"{aroot}/specs"])
        app_todo_roots = require_str_list(app, "todoRoots", [f"{aroot}/docs/todos", f"{aroot}/plans"])
        candidate_dirs.extend([f"{aroot}/docs", *app_spec_roots, *app_todo_roots])

    found: Set[Path] = set()

    def maybe_add(p: Path, logical_rel: str) -> None:
        try:
            if not p.is_file():
                return
        except OSError:
            return
        resolved = safe_resolve(p)
        if resolved is None or not within_root(resolved_root, resolved):
            return
        resolved_rel = norm_rel(resolved.relative_to(resolved_root).as_posix())
        if matches_any(logical_rel, ignore_globs) or matches_any(resolved_rel, ignore_globs):
            return
        found.add(resolved)

    for rel in candidate_files:
        maybe_add(resolved_root / rel, rel)

    for d_rel in dict.fromkeys(candidate_dirs):
        d = resolved_root / d_rel
        try:
            if not d.is_dir():
                continue
        except OSError:
            continue
        if not within_root(resolved_root, d):
            continue
        for cur_dir, dirnames, filenames in os.walk(d, followlinks=False):
            cur_path = Path(cur_dir)
            cur_rel = norm_rel(cur_path.relative_to(resolved_root).as_posix())
            kept_dirs: List[str] = []
            for dn in sorted(dirnames):
                if dn in PRUNE_DIR_NAMES:
                    continue
                sub_dir = f"{cur_rel}/{dn}" if cur_rel else dn
                # 只有以 /** 结尾的规则能证明整个子树都被忽略，其余规则逐文件判断。
                if matches_any(sub_dir, subtree_globs):
                    continue
                kept_dirs.append(dn)
            dirnames[:] = kept_dirs
            for fname in sorted(filenames):
                if fname.endswith(".md"):
                    fp = cur_path / fname
                    frel = norm_rel(fp.relative_to(resolved_root).as_posix())
                    maybe_add(fp, frel)

    return sorted(found), apps


def app_root_for(rel: str, apps: Sequence[str]) -> Optional[str]:
    best: Optional[str] = None
    for app in apps:
        if (rel == app or rel.startswith(app + "/")) and (best is None or len(app) > len(best)):
            best = app
    return best


def resolve_anchor_target(
    resolved_root: Path, doc_path: Path, app_root: Optional[str], kind: str, cleaned: str
) -> Tuple[bool, Optional[Path]]:
    is_explicit_rel = cleaned.startswith("./") or cleaned.startswith("../")
    stripped_root = norm_rel(cleaned.lstrip("/"))
    raw_candidates: List[Path] = []
    if is_explicit_rel:
        raw_candidates.append(doc_path.parent / cleaned)
        raw_candidates.append(resolved_root / stripped_root)
    elif app_root and (stripped_root == app_root or stripped_root.startswith(app_root + "/")):
        raw_candidates.append(resolved_root / stripped_root)
    else:
        allow_root_fallback = True
        if app_root:
            raw_candidates.append(resolved_root / app_root / stripped_root)
            first_seg = stripped_root.split("/", 1)[0]
            # 子端已有同名源码目录（如 <app>/src/）时，不允许被根同名目录遮蔽子端缺失。
            if first_seg and first_seg != "docs" and (resolved_root / app_root / first_seg).is_dir():
                allow_root_fallback = False
        if allow_root_fallback:
            raw_candidates.append(resolved_root / stripped_root)
        if "spec" in kind:
            raw_candidates.append(doc_path.parent / cleaned)

    first_resolved: Optional[Path] = None
    for raw_cand in raw_candidates:
        cand = safe_resolve(raw_cand)
        if first_resolved is None:
            first_resolved = cand
        if cand is not None and within_root(resolved_root, cand):
            try:
                if cand.exists():
                    return True, cand
            except OSError:
                continue
    return False, first_resolved


def check_repo(root: Path) -> Dict[str, Any]:
    resolved_root = root.resolve()
    cfg = load_config(resolved_root)
    files, apps = discover_doc_files(resolved_root, cfg)
    return check_documents(resolved_root, files, apps)


def check_documents(
    resolved_root: Path, files: Sequence[Path], apps: Sequence[str] = (), *, check_anchors: bool = True
) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []

    def format_resolved(chosen: Optional[Path], fallback: str) -> str:
        if chosen is not None and within_root(resolved_root, chosen):
            return norm_rel(chosen.relative_to(resolved_root).as_posix())
        return str(chosen) if chosen is not None else fallback

    def record_link(rel_doc: str, doc_path: Path, lineno: int, raw_target: str, kind: str) -> None:
        target = raw_target.strip()
        if not target:
            return
        if target.startswith("#") or target.startswith("/") or is_external_uri(target):
            return
        if has_placeholder(target):
            return
        cleaned = strip_path_suffix(target)
        if not cleaned or has_placeholder(cleaned):
            return
        resolved = safe_resolve(doc_path.parent / cleaned)
        ok = False
        if resolved is not None and within_root(resolved_root, resolved):
            try:
                ok = resolved.exists()
            except OSError:
                ok = False
        item = {
            "file": rel_doc,
            "line": lineno,
            "kind": kind,
            "raw": target,
            "resolved": format_resolved(resolved, cleaned),
            "ok": ok,
        }
        entries.append(item)
        if not ok:
            missing.append(item)

    for doc_path in files:
        rel_doc = norm_rel(doc_path.relative_to(resolved_root).as_posix())
        app_root = app_root_for(rel_doc, apps)
        text = doc_path.read_text(encoding="utf-8", errors="replace")

        for lineno, line in iter_non_fenced_lines(text):
            # 1. Markdown 行内相对链接与引用式链接定义 `[id]: target`
            line_no_code = strip_inline_code(line)
            dests, _ = extract_md_links(line_no_code)
            for raw_target in dests:
                record_link(rel_doc, doc_path, lineno, raw_target, "link")

            rm = REF_DEF_RE.match(line_no_code)
            if rm:
                label = rm.group(1).strip()
                # 跳过 GFM 脚注 `[^1]: ...`，并要求目标后只能跟合法 CommonMark 标题（排除 `[Note]: 正文`）。
                if not label.startswith("^"):
                    ref_rhs = rm.group(2).strip()
                    ref_target = ""
                    ref_rest = ""
                    if ref_rhs.startswith("<") and ">" in ref_rhs:
                        gt = ref_rhs.index(">")
                        ref_target = ref_rhs[1:gt]
                        ref_rest = ref_rhs[gt + 1 :]
                    elif ref_rhs:
                        parts = ref_rhs.split(None, 1)
                        ref_target = parts[0]
                        ref_rest = parts[1] if len(parts) > 1 else ""
                    if ref_target and is_valid_link_title(ref_rest):
                        record_link(rel_doc, doc_path, lineno, ref_target, "ref-link")

            # 2. 结构化锚点字段（Code-Anchors / Test-Anchors / Related Spec）
            am = ANCHOR_LINE_RE.match(line) if check_anchors else None
            if am:
                kind = am.group(1).lower()
                for tok in parse_anchor_tokens(am.group(2)):
                    if is_external_uri(tok):
                        continue
                    cleaned = strip_path_suffix(tok)
                    if not cleaned or has_placeholder(cleaned):
                        continue
                    ok, chosen = resolve_anchor_target(resolved_root, doc_path, app_root, kind, cleaned)
                    item = {
                        "file": rel_doc,
                        "line": lineno,
                        "kind": kind,
                        "raw": tok,
                        "resolved": format_resolved(chosen, cleaned),
                        "ok": ok,
                    }
                    entries.append(item)
                    if not ok:
                        missing.append(item)

    return {
        "ok": len(missing) == 0,
        "filesChecked": len(files),
        "refsChecked": len(entries),
        "entries": entries,
        "missing": missing,
    }


def main(argv: List[str]) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="Check Markdown relative links and Spec anchors in a repository.")
    parser.add_argument("--root", type=Path, default=None, help="Repository root directory (default: cwd).")
    parser.add_argument("--list", action="store_true", help="List all discovered references without failing.")
    parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    args = parser.parse_args(argv)

    root = (args.root or Path.cwd()).resolve()
    try:
        report = check_repo(root)
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    if args.list:
        for e in report["entries"]:
            status = "OK" if e["ok"] else "MISSING"
            print(f"{e['file']}:{e['line']}  [{e['kind']}]  {e['raw']} -> {e['resolved']} ({status})")
        print(f"==> 共检查 {report['filesChecked']} 个文件、{report['refsChecked']} 条引用。")
        return 0

    if args.json:
        out = {k: v for k, v in report.items() if k != "entries"}
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0 if report["ok"] else 1

    if not report["ok"]:
        print(f"错误: 发现 {len(report['missing'])} 条失效的文档链接或 Spec 锚点：", file=sys.stderr)
        for m in report["missing"]:
            print(f"  {m['file']}:{m['line']} [{m['kind']}] → {m['raw']}", file=sys.stderr)
        print("\n改法：修正目标路径、更新锚点，或清理过时引用。", file=sys.stderr)
        return 1

    print(f"✓ 文档链接与 Spec 锚点检查通过（共检查 {report['filesChecked']} 个文件、{report['refsChecked']} 条引用）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
