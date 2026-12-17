#!/usr/bin/env python3
"""Standalone Spec sync, module-mapping, Todo hygiene & exempt-audit gate (stdlib-only)."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

EXEMPT_RE = re.compile(r"^\s*Spec-Exempt:\s*([A-Za-z0-9._-]+)\s*\|\s*reason=(\S.+)$", re.I | re.M)
UNCHECKED_TODO_RE = re.compile(r"^\s*-\s*\[\s\]\s+(.+)$")
DEFERRED_TAG_RE = re.compile(r"\((?:deferred|blocked)\s*:", re.I)
READY_TO_CLOSE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?Status\s*(?:\*\*\s*[:：]|[:：]\s*\*\*|[:：])\s*`?ready-to-close`?(?:\s|$|[（(])",
    re.I,
)
FENCE_OPEN_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
FENCE_CLOSE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*$")

DEFAULT_SOURCE_ROOTS = ["src", "app", "lib", "packages", "Sources", "code"]
DEFAULT_SPEC_ROOTS = ["docs/specs", "docs/contracts", "specs", "contracts"]
DEFAULT_TODO_ROOTS = ["docs/todos", "plans"]
DEFAULT_EXEMPT_TYPES = ["L0", "L1-bug", "internal-refactor"]

NON_SOURCE_META_GLOBS = [
    "**/*.md",
    "**/package-lock.json",
    "**/pnpm-lock.yaml",
    "**/yarn.lock",
    "**/Package.resolved",
    "**/Podfile.lock",
    "**/Cargo.lock",
    "**/poetry.lock",
    "**/go.sum",
    "**/gradle.lockfile",
    "**/.gitignore",
    "**/.gitattributes",
    "**/.editorconfig",
    "**/.env.example",
]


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


def under_any(rel: str, roots: Sequence[str]) -> bool:
    n = norm_rel(rel)
    return any((c := norm_rel(r)) and (n == c or n.startswith(c + "/")) for r in roots)


def matches_pattern_or_prefix(rel: str, patterns: Sequence[str]) -> bool:
    n = norm_rel(rel)
    for raw in patterns:
        pat = norm_rel(raw)
        if not pat:
            continue
        if "*" in pat or "?" in pat:
            if glob_to_regex(pat).match(n) is not None:
                return True
        elif n == pat or n.startswith(pat + "/"):
            return True
    return False


def is_archived_todo(rel: str) -> bool:
    parts = norm_rel(rel).split("/")
    return "archive" in parts[:-1]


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
            if not (marker[0] == "`" and "`" in info):
                fence_char, fence_len = marker[0], len(marker)
                continue
        out.append((idx, line))
    return out


def require_str_list(obj: Dict[str, Any], key: str, default: Sequence[str]) -> List[str]:
    if key not in obj or obj[key] is None:
        return list(default)
    val = obj[key]
    if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
        raise ValueError(f"governance.config.json 的 `{key}` 必须是字符串数组。")
    return [str(x) for x in val]


def parse_module_mappings(spec_cfg: Dict[str, Any]) -> List[Tuple[List[str], List[str]]]:
    raw = spec_cfg.get("moduleMappings", [])
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("governance.config.json 的 `specSync.moduleMappings` 必须是数组。")
    out: List[Tuple[List[str], List[str]]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"specSync.moduleMappings[{idx}] 必须是 JSON 对象。")
        src_val = item.get("source")
        spec_val = item.get("specs")
        src_list = [src_val] if isinstance(src_val, str) else list(src_val) if isinstance(src_val, list) else []
        spec_list = [spec_val] if isinstance(spec_val, str) else list(spec_val) if isinstance(spec_val, list) else []
        sources = [norm_rel(str(s)) for s in src_list if isinstance(s, str) and norm_rel(s)]
        specs = [norm_rel(str(s)) for s in spec_list if isinstance(s, str) and norm_rel(s)]
        if not sources or not specs:
            raise ValueError(f"specSync.moduleMappings[{idx}] 必须同时包含非空的 source 与 specs。")
        out.append((sources, specs))
    return out


def parse_governance_settings(cfg: Dict[str, Any], *, has_config: bool) -> Dict[str, Any]:
    spec_cfg_raw = cfg.get("specSync")
    if spec_cfg_raw is None:
        spec_cfg: Dict[str, Any] = {}
    elif isinstance(spec_cfg_raw, dict):
        spec_cfg = spec_cfg_raw
    else:
        raise ValueError("governance.config.json 的 `specSync` 必须是 JSON 对象。")

    apps_raw = cfg.get("apps", [])
    if not isinstance(apps_raw, list) or not all(isinstance(a, dict) for a in apps_raw):
        raise ValueError("governance.config.json 的 `apps` 必须是对象数组。")
    apps = [a for a in apps_raw if a.get("root")]

    default_sources: Sequence[str] = () if has_config else DEFAULT_SOURCE_ROOTS
    source_roots = require_str_list(cfg, "sourceRoots", default_sources)
    root_specs = require_str_list(cfg, "specRoots", DEFAULT_SPEC_ROOTS)
    root_todos = require_str_list(cfg, "todoRoots", DEFAULT_TODO_ROOTS)
    ignore_globs = require_str_list(spec_cfg, "ignoreGlobs", ())
    exempt_list = require_str_list(spec_cfg, "allowedExemptTypes", DEFAULT_EXEMPT_TYPES)
    allowed_exempt = {t.lower(): t for t in exempt_list}
    strict_todo = str(spec_cfg.get("uncheckedTodoMode", "advisory")) == "strict"
    module_mappings = parse_module_mappings(spec_cfg)

    app_specs: Dict[str, List[str]] = {}
    app_todos: Dict[str, List[str]] = {}
    for app in apps:
        aroot = norm_rel(str(app["root"]))
        app_specs[aroot] = require_str_list(app, "specRoots", [f"{aroot}/docs/specs", f"{aroot}/specs"])
        app_todos[aroot] = require_str_list(app, "todoRoots", [f"{aroot}/docs/todos", f"{aroot}/plans"])

    docs_roots = ["docs"] + [f"{norm_rel(str(a['root']))}/docs" for a in apps]
    all_mapping_spec_patterns = [pat for _, spec_pats in module_mappings for pat in spec_pats]
    exact_mapping_specs = {norm_rel(pat) for pat in all_mapping_spec_patterns if "*" not in pat and "?" not in pat}

    return {
        "enabled": bool(spec_cfg.get("enabled", True)),
        "apps": apps,
        "source_roots": source_roots,
        "root_specs": root_specs,
        "root_todos": root_todos,
        "app_specs": app_specs,
        "app_todos": app_todos,
        "docs_roots": docs_roots,
        "ignore_globs": ignore_globs,
        "allowed_exempt": allowed_exempt,
        "strict_todo": strict_todo,
        "module_mappings": module_mappings,
        "all_mapping_spec_patterns": all_mapping_spec_patterns,
        "exact_mapping_specs": exact_mapping_specs,
    }


def run_git(root: Path, args: Sequence[str], *, binary: bool = False) -> subprocess.CompletedProcess[Any]:
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=str(root),
        capture_output=True,
        text=not binary,
        encoding=None if binary else "utf-8",
        errors=None if binary else "replace",
        check=False,
    )


def parse_name_status_z(raw: bytes) -> List[Tuple[str, str]]:
    tokens = raw.split(b"\x00")
    out: List[Tuple[str, str]] = []
    i, total = 0, len(tokens)
    while i < total:
        if not tokens[i]:
            i += 1
            continue
        code = tokens[i].decode("utf-8", errors="replace")[:1]
        i += 1
        if code in ("R", "C"):
            if i + 1 >= total:
                break
            old_path = norm_rel(tokens[i].decode("utf-8", errors="replace"))
            new_path = norm_rel(tokens[i + 1].decode("utf-8", errors="replace"))
            i += 2
            # 重命名同时是旧路径的删除：移出源码目录的文件仍按源码改动核对。
            if code == "R":
                out.append(("D", old_path))
            out.append((code, new_path))
        elif code:
            if i >= total:
                break
            path = norm_rel(tokens[i].decode("utf-8", errors="replace"))
            i += 1
            out.append((code, path))
    return out


def get_changes(root: Path, mode: str, range_spec: Optional[str]) -> Tuple[List[Tuple[str, str]], Optional[str], str]:
    if mode == "staged":
        proc = run_git(root, ["diff", "--cached", "-z", "--name-status"], binary=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
        return parse_name_status_z(proc.stdout), None, ":INDEX:"

    assert range_spec
    if "..." in range_spec:
        base_raw, head_raw = range_spec.split("...", 1)
    elif ".." in range_spec:
        base_raw, head_raw = range_spec.split("..", 1)
    else:
        raise ValueError(f"无效的 --range 格式（需要 <base>..<head> 或 <base>...<head>）: {range_spec}")
    base_raw, head_raw = base_raw.strip(), head_raw.strip() or "HEAD"
    if not base_raw or base_raw == "0" * 40:
        proc = run_git(root, ["diff-tree", "--no-commit-id", "--root", "-r", "-z", "--name-status", head_raw], binary=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
        return parse_name_status_z(proc.stdout), None, head_raw

    mb = run_git(root, ["merge-base", base_raw, head_raw])
    resolved_base = mb.stdout.strip() if mb.returncode == 0 and mb.stdout.strip() else base_raw
    return diff_entries(root, resolved_base, head_raw), resolved_base, head_raw


def diff_entries(root: Path, base: str, head: str) -> List[Tuple[str, str]]:
    proc = run_git(root, ["diff", "-z", "--name-status", base, head], binary=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
    return parse_name_status_z(proc.stdout)


def parse_config_json(text: str) -> Dict[str, Any]:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("governance.config.json 顶层必须是 JSON 对象。")
    return data


def config_ranges(root: Path, base: Optional[str], head: str) -> List[Tuple[Optional[str], str]]:
    """配置提交本身仍受旧配置约束，下一段从该提交开始使用新配置。"""
    if not base:
        return [(base, head)]
    proc = run_git(root, [
        "rev-list", "--first-parent", "--reverse", f"{base}..{head}", "--", "governance.config.json",
    ])
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    changes = proc.stdout.split()
    if not changes:
        return [(base, head)]
    tip = run_git(root, ["rev-parse", "--verify", f"{head}^{{commit}}"])
    if tip.returncode != 0:
        raise RuntimeError(tip.stderr)
    boundaries = [base, *changes]
    if boundaries[-1] != tip.stdout.strip():
        boundaries.append(tip.stdout.strip())
    return list(zip(boundaries, boundaries[1:]))


def load_config(root: Path, mode: str, base: Optional[str], head: Optional[str]) -> Tuple[Dict[str, Any], bool]:
    """门禁配置取自被检查改动之前的 Git 快照，改动不能关闭或放宽自己的门禁。

    staged 取 HEAD（首个提交取索引），range 取本段基线，首次接入时取引入配置的提交。
    """
    if mode == "audit":
        candidates: List[str] = ["HEAD"]
    elif mode == "staged":
        candidates = ["HEAD", ""]
    else:
        candidates = [rev for rev in (base, head) if rev]
    for rev in candidates:
        text = read_git_text(root, f"{rev}:./governance.config.json")
        if text is not None:
            return parse_config_json(text), True
    cfg_file = root / "governance.config.json"
    if cfg_file.is_file():
        return parse_config_json(cfg_file.read_text(encoding="utf-8")), True
    return {}, False


def has_valid_exempt(texts: Sequence[str], allowed: Dict[str, str]) -> bool:
    return any(m.group(1).strip().lower() in allowed for t in texts for m in EXEMPT_RE.finditer(t))


def extract_exempt_types(text: str, allowed: Dict[str, str]) -> List[str]:
    out: List[str] = []
    for m in EXEMPT_RE.finditer(text):
        key = m.group(1).strip().lower()
        if key in allowed:
            out.append(allowed[key])
    return out


def visible_pr_body(body: str) -> str:
    return re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)


def push_pr_exempts(commit: str, allowed: Dict[str, str]) -> bool:
    directory = os.environ.get("PUSH_PR_DIR")
    if not directory:
        return False
    data = Path(directory) / commit
    if not data.is_file():
        return False
    for pr in json.loads(data.read_bytes()):
        if (pr.get("merged_at")
                and pr["base"]["ref"] == os.environ.get("PUSH_REF_NAME")
                and pr["base"]["repo"]["full_name"] == os.environ.get("GITHUB_REPOSITORY")
                and has_valid_exempt([visible_pr_body(pr.get("body") or "")], allowed)):
            return True
    return False


def commit_exempt_files(root: Path, base: Optional[str], head: str, allowed: Dict[str, str]) -> Set[str]:
    """返回只被带有效豁免的提交改动过的文件；任一未豁免普通提交或合并冲突改动过的文件不算豁免。"""
    revs = [f"{base}..{head}"] if base else ["-1", head]
    proc = run_git(root, ["rev-list", "--parents", *revs])
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    commits = [line.split() for line in proc.stdout.splitlines()]
    pr_exempt: Set[str] = set()
    for commit, *parents in commits:
        if not push_pr_exempts(commit, allowed):
            continue
        pr_exempt.add(commit)
        if len(parents) > 1:
            # 合并引入的分支提交属于该 PR，第一父提交已有的变更不在此列。
            introduced = run_git(root, ["rev-list", f"{parents[0]}..{commit}"])
            if introduced.returncode != 0:
                raise RuntimeError(introduced.stderr)
            pr_exempt.update(introduced.stdout.split())
    exempt: Set[str] = set()
    plain: Set[str] = set()
    for commit, *parents in commits:
        if len(parents) >= 2:
            # 合并提交仅检查与任一父提交不同的合并改动（冲突解决或额外夹带修改）。
            changed = run_git(root, ["diff-tree", "--no-commit-id", "--cc", "-r", "-z", "--name-only", commit], binary=True)
        else:
            changed = run_git(root, ["diff-tree", "--no-commit-id", "--root", "-r", "-z", "--name-only", commit], binary=True)
        if changed.returncode != 0:
            raise RuntimeError(changed.stderr.decode("utf-8", errors="replace"))
        paths = {norm_rel(p.decode("utf-8", errors="replace")) for p in changed.stdout.split(b"\x00") if p}
        if not paths:
            continue
        if commit in pr_exempt:
            exempt.update(paths)
            continue
        msg = run_git(root, ["log", "-1", "--format=%B", commit])
        text = strip_commit_comments(msg.stdout) if msg.returncode == 0 else ""
        (exempt if has_valid_exempt([text], allowed) else plain).update(paths)
    return exempt - plain


def strip_commit_comments(text: str) -> str:
    kept: List[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if re.match(r"^#\s*-+\s*>8\s*-+\s*$", line):
            break
        if not line.startswith("#"):
            kept.append(line)
    return "\n".join(kept)


def read_git_text(root: Path, spec: str) -> Optional[str]:
    proc = run_git(root, ["show", spec], binary=True)
    if proc.returncode != 0 or b"\x00" in proc.stdout[:8192]:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def resolve_scope(rel: str, apps: Sequence[Dict[str, Any]]) -> str:
    n, best, best_len = norm_rel(rel), "__root__", -1
    for app in apps:
        aroot = norm_rel(str(app.get("root") or ""))
        if aroot and (n == aroot or n.startswith(aroot + "/")) and len(aroot) > best_len:
            best, best_len = aroot, len(aroot)
    return best


def classify_path(rel: str, settings: Dict[str, Any]) -> Tuple[str, str, List[int]]:
    """Classify a repo-relative path into ('spec'|'todo'|'ignored'|'mapped_src'|'scope_src', scope, mapping_indices)."""
    apps = settings["apps"]
    scope = resolve_scope(rel, apps)
    in_scope_spec = (scope == "__root__" and under_any(rel, settings["root_specs"])) or (
        scope != "__root__" and under_any(rel, settings["app_specs"].get(scope, []))
    )
    in_mapped_spec = bool(settings["all_mapping_spec_patterns"]) and matches_pattern_or_prefix(
        rel, settings["all_mapping_spec_patterns"]
    )
    if in_scope_spec or in_mapped_spec:
        return "spec", scope, ([1] if in_scope_spec else [])

    in_todo = (scope == "__root__" and under_any(rel, settings["root_todos"])) or (
        scope != "__root__" and under_any(rel, settings["app_todos"].get(scope, []))
    )
    if in_todo:
        return "todo", scope, []

    if under_any(rel, settings["docs_roots"]) or matches_any(rel, NON_SOURCE_META_GLOBS):
        return "ignored", scope, []

    if matches_any(rel, settings["ignore_globs"]):
        return "ignored", scope, []

    matched_indices = [
        idx for idx, (src_pats, _) in enumerate(settings["module_mappings"])
        if matches_pattern_or_prefix(rel, src_pats)
    ]
    if matched_indices:
        return "mapped_src", scope, matched_indices
    if under_any(rel, settings["source_roots"]):
        return "scope_src", scope, []
    return "ignored", scope, []


def hotspot_bucket(rel: str, apps: Sequence[Dict[str, Any]]) -> str:
    n = norm_rel(rel)
    scope = resolve_scope(n, apps)
    if scope != "__root__":
        inner = n[len(scope) + 1 :] if n.startswith(scope + "/") else ""
        parts = [p for p in inner.split("/") if p]
        if len(parts) <= 1:
            return scope
        if len(parts) == 2:
            return f"{scope}/{parts[0]}"
        return f"{scope}/{'/'.join(parts[:2])}"
    parts = [p for p in n.split("/") if p]
    if len(parts) <= 1:
        return "."
    if len(parts) == 2:
        return parts[0]
    return "/".join(parts[:2])


def run_exempt_audit(root: Path, settings: Dict[str, Any], limit: int, as_json: bool) -> int:
    apps = settings["apps"]
    allowed_exempt = settings["allowed_exempt"]

    proc = run_git(root, ["rev-list", "--no-merges", f"--max-count={max(1, limit)}", "HEAD"])
    commits = proc.stdout.split() if proc.returncode == 0 else []

    source_commits = 0
    exempt_commits = 0
    by_type: Counter[str] = Counter()
    hotspot_counts: Counter[str] = Counter()
    hotspot_types: Dict[str, Counter[str]] = {}

    for commit in commits:
        changed = run_git(root, ["diff-tree", "--no-commit-id", "--root", "-r", "-z", "--name-only", commit], binary=True)
        paths = [norm_rel(p.decode("utf-8", errors="replace")) for p in changed.stdout.split(b"\x00") if p] if changed.returncode == 0 else []
        src_paths = [
            p for p in paths
            if classify_path(p, settings)[0] in ("mapped_src", "scope_src")
        ]
        if not src_paths:
            continue
        source_commits += 1
        msg = run_git(root, ["log", "-1", "--format=%B", commit])
        text = strip_commit_comments(msg.stdout) if msg.returncode == 0 else ""
        types = extract_exempt_types(text, allowed_exempt)
        if not types:
            continue
        exempt_commits += 1
        for t in set(types):
            by_type[t] += 1
        buckets = {hotspot_bucket(p, apps) for p in src_paths}
        for bucket in buckets:
            hotspot_counts[bucket] += 1
            hotspot_types.setdefault(bucket, Counter()).update(set(types))

    hotspots = [
        {"directory": d, "exemptCommits": c, "types": dict(sorted(hotspot_types[d].items()))}
        for d, c in hotspot_counts.most_common(15)
    ]
    rate = round(exempt_commits / source_commits, 3) if source_commits else 0.0
    note = "仅统计 Git commit message 中的 Spec-Exempt，不含 PR 正文豁免。"
    payload = {
        "commitsScanned": len(commits),
        "sourceCommits": source_commits,
        "exemptCommits": exempt_commits,
        "exemptRate": rate,
        "byType": dict(sorted(by_type.items())),
        "hotspots": hotspots,
        "note": note,
    }
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"Spec-Exempt 审计（近 {len(commits)} 次非合并提交）：源码提交 {source_commits} 次，豁免 {exempt_commits} 次（占比 {rate * 100:.1f}%）。")
    print(f"  说明: {note}")
    if by_type:
        summary = ", ".join(f"{k}={v}" for k, v in sorted(by_type.items()))
        print(f"  类型分布: {summary}")
    if hotspots:
        print("  高频豁免目录（建议核查是否缺少 Spec 或 moduleMappings）:")
        for item in hotspots:
            t_str = ", ".join(f"{k}:{v}" for k, v in item["types"].items())
            print(f"    - {item['directory']} ({item['exemptCommits']} 次；{t_str})")
    else:
        print("  未发现带 Spec-Exempt 的源码提交。")
    return 0


def main(argv: List[str]) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(description="Verify Spec sync, Todo readiness, or audit Spec-Exempt hotspots.")
    grp = parser.add_mutually_exclusive_group(required=True)
    grp.add_argument("--staged", action="store_true")
    grp.add_argument("--range")
    grp.add_argument("--audit-exempt", action="store_true", help="Audit recent commits for Spec-Exempt hotspots.")
    parser.add_argument("--message", type=Path, default=None)
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=50, help="Max non-merge commits for --audit-exempt (default: 50).")
    parser.add_argument("--json", action="store_true", help="JSON output for --audit-exempt.")
    args = parser.parse_args(argv)

    root = (args.root or Path.cwd()).resolve()
    try:
        if args.audit_exempt:
            cfg, has_cfg = load_config(root, "audit", None, None)
            settings = parse_governance_settings(cfg, has_config=has_cfg)
            return run_exempt_audit(root, settings, args.limit, args.json)

        mode = "staged" if args.staged else "range"
        if mode == "staged" and run_git(root, ["rev-parse", "-q", "--verify", "MERGE_HEAD"]).returncode == 0:
            return 0

        entries, base, head = get_changes(root, mode, args.range)
        if not entries:
            return 0
        texts: List[str] = []
        if args.message and args.message.is_file():
            texts.append(strip_commit_comments(args.message.read_text(encoding="utf-8", errors="replace")))
        if os.environ.get("PR_BODY"):
            texts.append(visible_pr_body(os.environ["PR_BODY"]))
        if os.environ.get("SPEC_EXEMPT"):
            texts.append(os.environ["SPEC_EXEMPT"])

        errors: List[str] = []
        ranges = config_ranges(root, base, head)
        for start, end in ranges:
            cfg, has_cfg = load_config(root, mode, start, end)
            settings = parse_governance_settings(cfg, has_config=has_cfg)
            if not settings["enabled"]:
                continue
            # 仅检查本段触及且最终仍有差异的源码和 Todo，Spec 可以在整个范围内补齐。
            touched = None
            if len(ranges) > 1 and start:
                touched = {path for _, path in diff_entries(root, start, end)}
            errors.extend(check_segment(root, settings, entries, touched, texts, (start, end), head))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    if errors:
        for error in dict.fromkeys(errors):
            print(f"错误: {error}", file=sys.stderr)
        return 1
    print("✓ Spec 与 Todo 检查通过。")
    return 0


def check_segment(
    root: Path, settings: Dict[str, Any], entries: List[Tuple[str, str]], touched: Optional[Set[str]],
    texts: Sequence[str], segment: Tuple[Optional[str], str], head: str,
) -> List[str]:
    module_mappings = settings["module_mappings"]
    allowed_exempt = settings["allowed_exempt"]
    exact_mapping_specs = settings["exact_mapping_specs"]
    strict_todo = settings["strict_todo"]

    spec_changed: Set[str] = set()
    spec_deleted: Set[str] = set()
    changed_spec_paths: Set[str] = set()
    deleted_spec_paths: Set[str] = set()
    changed_meta_specs: Set[str] = set()
    deleted_meta_specs: Set[str] = set()
    todo_files: List[str] = []
    src_by_scope: Dict[str, List[Tuple[str, str]]] = {}
    src_by_mapping: Dict[int, List[Tuple[str, str]]] = {}

    for code, rel in entries:
        kind, scope, extra = classify_path(rel, settings)
        if kind == "spec":
            is_meta_doc = Path(rel).name in ("_template.md", "README.md")
            in_scope_spec = bool(extra)
            if not is_meta_doc:
                if in_scope_spec:
                    (spec_deleted if code == "D" else spec_changed).add(scope)
                (deleted_spec_paths if code == "D" else changed_spec_paths).add(rel)
            elif norm_rel(rel) in exact_mapping_specs:
                # 显式映射到具体 README.md 时，仅满足显式指名该文件的映射，不满足同目录通配映射。
                (deleted_meta_specs if code == "D" else changed_meta_specs).add(norm_rel(rel))
            continue
        if touched is not None and rel not in touched:
            continue
        if kind == "todo":
            if Path(rel).name not in ("_template.md", "README.md") and code != "D" and not is_archived_todo(rel):
                todo_files.append(rel)
            continue
        if kind == "mapped_src":
            for idx in extra:
                src_by_mapping.setdefault(idx, []).append((code, rel))
        elif kind == "scope_src":
            src_by_scope.setdefault(scope, []).append((code, rel))

    # 先判定豁免，再判断删除覆盖（避免同域「合法删除旧功能 + 豁免修补另一文件」误报）。
    whole_exempt = has_valid_exempt(texts, allowed_exempt)
    exempted_files: Set[str] = set()
    if not whole_exempt and head != ":INDEX:" and (src_by_scope or src_by_mapping):
        exempted_files = commit_exempt_files(root, *segment, allowed_exempt)

    def filter_exempt(changes: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        if whole_exempt:
            return []
        return [(code, rel) for code, rel in changes if rel not in exempted_files]

    def spec_covers(sc: str, changes: List[Tuple[str, str]]) -> bool:
        if not changes:
            return True
        if "__root__" in spec_changed or (sc != "__root__" and sc in spec_changed):
            return True
        # 删除 Spec 只在该范围的未豁免源码改动也全是删除时算覆盖（随功能整块移除）。
        deleted = "__root__" in spec_deleted or (sc != "__root__" and sc in spec_deleted)
        return deleted and all(code == "D" for code, _ in changes)

    def mapping_covers(spec_pats: Sequence[str], changes: List[Tuple[str, str]]) -> bool:
        if not changes:
            return True
        exact_pats = {norm_rel(pat) for pat in spec_pats if "*" not in pat and "?" not in pat}
        if any(matches_pattern_or_prefix(p, spec_pats) for p in changed_spec_paths) or any(
            p in exact_pats for p in changed_meta_specs
        ):
            return True
        deleted = any(matches_pattern_or_prefix(p, spec_pats) for p in deleted_spec_paths) or any(
            p in exact_pats for p in deleted_meta_specs
        )
        return deleted and all(code == "D" for code, _ in changes)

    errors: List[str] = []
    allowed_str = "|".join(allowed_exempt.values())

    for idx, raw_changes in sorted(src_by_mapping.items()):
        remaining = filter_exempt(raw_changes)
        src_pats, spec_pats = module_mappings[idx]
        if not mapping_covers(spec_pats, remaining):
            files = [rel for _, rel in remaining]
            errors.append(
                f"改动了映射模块 `{', '.join(src_pats)}` 的源码（{', '.join(files[:4])}），"
                f"但未同步对应 Spec（{', '.join(spec_pats)}）。"
                f"请更新对应模块 Spec，或声明 `Spec-Exempt: <{allowed_str}> | reason=<一句话原因>`。"
            )

    for sc, raw_changes in sorted(src_by_scope.items()):
        remaining = filter_exempt(raw_changes)
        if not spec_covers(sc, remaining):
            files = [rel for _, rel in remaining]
            label = "项目源码" if sc == "__root__" else f"端 `{sc}` 源码"
            hint = ", ".join(settings["root_specs"]) if sc == "__root__" else f"{', '.join(settings['root_specs'])} 或 {', '.join(settings['app_specs'][sc])}"
            errors.append(
                f"改动了{label}（{', '.join(files[:4])}），但未同步 Spec（{hint}）。"
                f"请更新 Spec，或声明 `Spec-Exempt: <{allowed_str}> | reason=<一句话原因>`"
                f"（提交说明里的豁免只覆盖该提交自己的改动，整个 PR 的豁免写在 PR 正文）。"
            )

    for rel in todo_files:
        text = read_git_text(root, f":{rel}" if head == ":INDEX:" else f"{head}:{rel}")
        if not text:
            continue
        non_fenced = iter_non_fenced_lines(text)
        is_ready = any(READY_TO_CLOSE_RE.match(line) for _, line in non_fenced)
        unchecked = [
            idx for idx, line in non_fenced
            if UNCHECKED_TODO_RE.match(line) and not DEFERRED_TAG_RE.search(line)
        ]
        if unchecked and (strict_todo or is_ready):
            errors.append(f"{rel} 仍有 {len(unchecked)} 项未勾选 Todo（首个在第 {unchecked[0]} 行），请勾选或标注 `(deferred: 原因)`。")

    return errors


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
