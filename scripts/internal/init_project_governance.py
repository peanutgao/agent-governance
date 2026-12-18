#!/usr/bin/env python3
"""Lightweight scaffolding CLI for self-contained single-app and multi-end monorepo AI governance."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

import governance_snapshot

SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
TEMPLATED_FILES = {"AGENTS.md", "docs/overview.md"}
VERIFY_CONFIG = "governance.verify.json"
VERIFY_ENTRY = "scripts/governance/verify.py"
RESERVED_APP_ROOTS = {
    "docs", "scripts", "contracts", "specs", "plans",
    ".git", ".githooks", ".github", ".claude", ".cursor", ".vscode",
}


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


def is_safe_rel(rel: str) -> bool:
    if not rel or "\x00" in rel or "\\" in rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        return False
    return all(part not in ("", ".", "..") for part in rel.split("/"))


def safe_dest(root: Path, rel: str) -> Path:
    if not is_safe_rel(rel):
        raise ValueError(f"非法相对路径: {rel}")
    resolved_root = root.resolve()
    cur = resolved_root
    parts = rel.split("/")
    for index, part in enumerate(parts):
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"拒绝写入软链路径: {cur}")
        if index < len(parts) - 1 and cur.exists() and not cur.is_dir():
            raise ValueError(f"目标父路径不是目录: {cur}")
    resolved = cur.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError(f"路径越界目标目录: {rel}") from exc
    return resolved


def to_lf(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def atomic_write(dest: Path, data: bytes, executable: bool = False) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".gov-init.", dir=str(dest.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        if executable and os.name != "nt":
            os.chmod(tmp, 0o755)
        os.replace(tmp, dest)
        if executable and os.name != "nt":
            os.chmod(dest, 0o755)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def is_executable(rel: str) -> bool:
    return rel.startswith(".githooks/") or (rel.startswith("scripts/governance/") and rel.endswith(".sh"))


def read_version(repo_dir: Path) -> str:
    lines = (repo_dir / "VERSION").read_text(encoding="utf-8").splitlines()
    if len(lines) != 1 or not SEMVER_RE.match(lines[0].strip()):
        raise RuntimeError("VERSION 必须只包含一行严格的 SemVer。")
    return lines[0].strip()


def parse_apps(raw_values: Sequence[str]) -> List[str]:
    out: List[str] = []
    for raw in raw_values:
        for item in raw.split(","):
            rel = norm_rel(item)
            if not rel:
                continue
            if not is_safe_rel(rel):
                raise ValueError(f"非法子端路径: {item}")
            top = rel.split("/", 1)[0]
            if top in RESERVED_APP_ROOTS:
                raise ValueError(f"子端不能使用保留顶层路径 `{top}`: {rel}")
            out.append(rel)
    return out


def validate_apps(existing: Sequence[Dict[str, Any]], new_roots: Sequence[str]) -> List[Dict[str, Any]]:
    new_entries = [
        {"name": r, "root": r, "specRoots": [f"{r}/docs/specs", f"{r}/specs"], "todoRoots": [f"{r}/docs/todos", f"{r}/plans"]}
        for r in new_roots
    ]
    seen_roots: Set[str] = set()
    for app in list(existing) + new_entries:
        r = norm_rel(str(app.get("root") or ""))
        if not is_safe_rel(r):
            raise ValueError(f"非法子端 root: {r}")
        if r in seen_roots:
            raise ValueError(f"重复的子端目录: {r}")
        for prev in seen_roots:
            if r.startswith(prev + "/") or prev.startswith(r + "/"):
                raise ValueError(f"子端目录存在父子嵌套重叠: `{prev}` 与 `{r}`")
        seen_roots.add(r)
    return new_entries


def sanitize_profile_id(app_root: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", norm_rel(app_root).lower()).strip("-")
    if not slug:
        raise ValueError(f"无法为子端路径生成合法验证 profile 标识: {app_root}")
    return slug


def build_app_profile_slugs(apps: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    slug_to_root: Dict[str, str] = {}
    root_to_slug: Dict[str, str] = {}
    for app in apps:
        r = norm_rel(str(app.get("root") or ""))
        if not r:
            continue
        slug = sanitize_profile_id(r)
        prev = slug_to_root.get(slug)
        if prev is not None and prev != r:
            raise ValueError(f"子端验证 profile 标识冲突: `{prev}` 与 `{r}` 均映射为 `{slug}`")
        slug_to_root[slug] = r
        root_to_slug[r] = slug
    return root_to_slug


def build_app_verify_profiles(app_root: str, slug: str) -> Dict[str, Dict[str, Any]]:
    return {
        f"{slug}-fast": {
            "tier": "V1",
            "mode": "sync",
            "configured": False,
            "cwd": app_root,
            "command": [],
            "timeoutSeconds": 60,
            "description": f"{app_root} 改动快检（改动文件 lint / 增量 typecheck / 受影响测试），每个任务当前轮次同步跑通",
        },
        f"{slug}-heavy": {
            "tier": "V3",
            "mode": "async",
            "configured": False,
            "cwd": app_root,
            "command": [],
            "preserveUntrackedPaths": [
                f"{app_root}/DerivedData",
                f"{app_root}/.build",
                f"{app_root}/target",
            ],
            "timeoutSeconds": 2400,
            "description": f"{app_root} 重型全量构建，默认经 verify 入口异步移交（当前 local-slot，有 CI 后切 ci-dispatch）",
        },
    }


def render_verify_config(template: bytes, apps: Sequence[Dict[str, Any]]) -> bytes:
    if not apps:
        return template
    config = json.loads(template.decode("utf-8"))
    profiles = {}
    for root, slug in build_app_profile_slugs(apps).items():
        profiles.update(build_app_verify_profiles(root, slug))
    config["profiles"] = profiles
    return (json.dumps(config, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def verifier_sources(repo_dir: Path, kit_dir: Path) -> Dict[str, Path]:
    return {
        VERIFY_ENTRY: repo_dir / "scripts" / "internal" / "verify.py",
        "scripts/governance/verify.sh": kit_dir / "scripts" / "governance" / "verify.sh",
        "scripts/governance/_python.sh": kit_dir / "scripts" / "governance" / "_python.sh",
    }


def render_apps_routing_section(apps: Sequence[Dict[str, Any]]) -> str:
    if not apps:
        return ""
    lines = [
        "",
        "## 多端入口路由（改动某端前必读本端 AGENTS.md 与选型地图）",
        "",
        "| 子端目录 | 本端入口 | 本端选型与封装地图 | 本端 Spec |",
        "| --- | --- | --- | --- |",
    ]
    for app in apps:
        r = str(app["root"])
        lines.append(f"| `{r}/` | [{r}/AGENTS.md]({r}/AGENTS.md) | [{r}/docs/architecture/tech-stack.md]({r}/docs/architecture/tech-stack.md) | [{r}/docs/specs/README.md]({r}/docs/specs/README.md) |")
    return "\n".join(lines) + "\n"


def render_app_files(project_name: str, app_root: str) -> Dict[str, bytes]:
    up = "../" * len(app_root.split("/"))
    slug = sanitize_profile_id(app_root)
    agents_md = (
        f"# {app_root} — 本端工程规范入口\n\n"
        f"本目录属于 `{project_name}` 的独立端。改动本端代码前请同时遵守顶层共有真源与本端规范。\n\n"
        f"## 必读真源\n\n"
        f"1. 项目总览与术语：[{up}docs/overview.md]({up}docs/overview.md)\n"
        f"2. 跨端共享契约：[{up}docs/contracts/README.md]({up}docs/contracts/README.md)\n"
        f"3. 顶层共享业务 Spec：[{up}docs/specs/README.md]({up}docs/specs/README.md)\n"
        f"4. 公共治理基线：[{up}AI-GOVERNANCE.md]({up}AI-GOVERNANCE.md)\n"
        f"5. 本端选型与封装地图：[docs/architecture/tech-stack.md](docs/architecture/tech-stack.md)\n"
        f"6. 本端专属 Spec：[docs/specs/README.md](docs/specs/README.md)\n"
        f"7. 分层验证配置：[{up}governance.verify.json]({up}governance.verify.json)（本端 profile：`{slug}-fast` / `{slug}-heavy`）\n\n"
        f"## 本端常用命令（按本端技术栈填写）\n\n"
        f"```bash\n"
        f"# 在仓库根目录调用统一验证入口（先配置 governance.verify.json 并将 configured 设为 true）\n"
        f"bash scripts/governance/verify.sh submit --profile {slug}-fast --json\n"
        f"bash scripts/governance/verify.sh submit --profile {slug}-heavy --json\n\n"
        f"# 改动快检（每个任务后，只查改动文件与受影响测试）\n\n"
        f"# 全量 Lint / 测试（提交前跑一次）\n\n"
        f"# 构建\n"
        f"```\n"
    )
    tech_stack = (
        f"# {app_root} — 本端开源选型与封装目录地图\n\n"
        f"跨端共享约束见 `{up}docs/architecture/tech-stack.md`；本文件记录 `{app_root}` 批准的成熟开源库与封装/公共目录。\n\n"
        f"| 能力域 | 批准开源库 | 本端封装 / 公共目录 | 禁止行为（用原生 Linter 拦截） |\n"
        f"| --- | --- | --- | --- |\n"
        f"| Design Token / 组件（UI 端） | _按端填写_ | _如 `{app_root}/.../tokens/`_ | 禁止硬编码色值或绕过组件封装 |\n"
        f"| 网络 / 日志 / 存储封装 | _按端填写_ | _如 `{app_root}/.../infra/`_ | 禁止业务层裸调底层 SDK |\n"
    )
    spec_readme = (
        f"# {app_root} — 本端专属 Spec 索引\n\n"
        f"跨端共享规则写在顶层 `{up}docs/specs/` 与 `{up}docs/contracts/`；本目录只记录 `{app_root}` 端内特有行为、锚点与验收反例（模板见 `{up}docs/specs/_template.md`）。\n\n"
        f"| 模块 | 文档路径 | 状态 | 范围摘要 |\n"
        f"| --- | --- | --- | --- |\n"
        f"| _示例模块_ | `{app_root}/docs/specs/<Module>/<feature>.md` | `draft` | _一句话说明端内业务范围_ |\n"
    )
    return {
        f"{app_root}/AGENTS.md": to_lf(agents_md.encode("utf-8")),
        f"{app_root}/CLAUDE.md": b"@AGENTS.md\n",
        f"{app_root}/docs/architecture/tech-stack.md": to_lf(tech_stack.encode("utf-8")),
        f"{app_root}/docs/specs/README.md": to_lf(spec_readme.encode("utf-8")),
    }


def validate_target(repo_dir: Path, target_raw: Path, *, allow_create: bool) -> Path:
    if target_raw.is_symlink():
        raise ValueError(f"拒绝操作软链目标目录: {target_raw}")
    if not target_raw.exists():
        if not allow_create:
            raise ValueError(f"目标目录不存在: {target_raw}")
        parent = target_raw.parent
        if parent.is_symlink() or not parent.is_dir():
            raise ValueError(f"目标父目录无效或为软链: {parent}")
        resolved = parent.resolve() / target_raw.name
    else:
        if not target_raw.is_dir():
            raise ValueError(f"目标路径不是目录: {target_raw}")
        resolved = target_raw.resolve()
    repo_resolved = repo_dir.resolve()
    if resolved == repo_resolved or repo_resolved in resolved.parents:
        raise ValueError(f"拒绝在治理仓自身内部初始化项目: {resolved}")
    return resolved


def install_project_verifier(argv: List[str], repo_dir: Path) -> int:
    parser = argparse.ArgumentParser(
        prog="bash scripts/gov project verify",
        description="Install or update the verifier in an existing Git project.",
    )
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Preview file changes.")
    parser.add_argument("--replace-verifier", action="store_true", help="Replace a differing verify.py.")
    args = parser.parse_args(argv)

    target = validate_target(repo_dir, args.target, allow_create=False)
    git_dir = safe_dest(target, ".git")
    if not (git_dir.is_dir() or git_dir.is_file()):
        raise ValueError(f"目标必须是现有 Git 工作树的根目录: {target}")
    git_env = {key: value for key, value in os.environ.items() if key not in {
        "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_PREFIX",
    }}
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel", "--git-common-dir"],
        cwd=target, env=git_env, capture_output=True, text=True, encoding="utf-8",
    )
    git_paths = result.stdout.splitlines()
    if result.returncode or len(git_paths) != 2 or Path(git_paths[0]).resolve() != target:
        raise ValueError(f"目标必须是现有 Git 工作树的根目录: {target}")
    source_git = repo_dir / ".git"
    if source_git.is_file():
        source_common = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=repo_dir, env=git_env, capture_output=True, text=True, encoding="utf-8", check=True,
        )
        source_git = repo_dir / source_common.stdout.rstrip("\r\n")
    if source_git.exists() and (target / git_paths[1]).resolve() == source_git.resolve():
        raise ValueError(f"拒绝操作治理仓自身的工作树: {target}")

    kit_dir = repo_dir / "templates" / "project" / "kit"
    sources = verifier_sources(repo_dir, kit_dir)
    destinations = {rel: safe_dest(target, rel) for rel in [VERIFY_CONFIG, *sources]}
    for dest in destinations.values():
        if dest.exists() and not dest.is_file():
            raise ValueError(f"验证文件目标不是常规文件: {dest}")

    plan: Dict[str, bytes] = {}
    current_files = {rel: dest.read_bytes() if dest.exists() else None for rel, dest in destinations.items()}
    if current_files[VERIFY_CONFIG] is None:
        apps = []
        project_cfg = safe_dest(target, "governance.config.json")
        if project_cfg.exists():
            config = json.loads(project_cfg.read_bytes())
            if not isinstance(config, dict):
                raise ValueError(f"治理配置须为 JSON 对象: {project_cfg}")
            apps = config.get("apps", [])
            if not isinstance(apps, list) or not all(isinstance(app, dict) for app in apps):
                raise ValueError(f"治理配置的 apps 须为对象数组: {project_cfg}")
            validate_apps(apps, [])
        plan[VERIFY_CONFIG] = render_verify_config(to_lf((kit_dir / VERIFY_CONFIG).read_bytes()), apps)

    custom = []
    for rel, src in sources.items():
        data = to_lf(src.read_bytes())
        current = current_files[rel]
        if current is None:
            plan[rel] = data
        elif to_lf(current) != data:
            if rel != VERIFY_ENTRY:
                custom.append(rel)
            elif args.replace_verifier:
                plan[rel] = data
            else:
                raise ValueError(f"{rel} 与当前发行版本不同，请先审查差异，再用 --replace-verifier 更新。")

    tag = "[dry-run] " if args.dry_run else ""
    for rel, data in plan.items():
        dest = safe_dest(target, rel)
        before = current_files[rel]
        if not args.dry_run:
            current = dest.read_bytes() if dest.exists() else None
            if current != before:
                raise ValueError(f"验证文件在写入前发生变化: {dest}")
            atomic_write(dest, data, executable=is_executable(rel))
        print(f"{tag}{'安装' if before is None else '替换'} {rel}")
    for rel in custom:
        print(f"{tag}保留自定义入口 {rel}，由项目维护其兼容性。")
    if not plan:
        print(f"{tag}验证器文件无需更新。")
    return 0


def main(argv: List[str]) -> int:
    configure_stdio()
    repo_dir = Path(__file__).resolve().parents[2]
    if argv[:1] == ["verify"]:
        try:
            return install_project_verifier(argv[1:], repo_dir)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 1

    parser = argparse.ArgumentParser(
        prog="bash scripts/gov project init",
        description="Scaffold lightweight self-contained project AI governance.",
    )
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--project-name", default="")
    parser.add_argument("--mode", choices=("personal", "team"), default=None, help="Governance mode: personal (default) or team.")
    parser.add_argument("--apps", action="append", default=[], help="Comma-separated sub-app dirs for monorepo init.")
    parser.add_argument("--add-app", action="append", default=[], help="Add sub-app dir(s) to an initialized repo.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.apps and args.add_app:
        print("错误: --apps 与 --add-app 不能同时使用。", file=sys.stderr)
        return 2
    if args.add_app and args.mode is not None:
        print("错误: --mode 仅用于新建初始化，不能与 --add-app 同时使用（请直接编辑 governance.config.json）。", file=sys.stderr)
        return 2
    mode = args.mode or "personal"

    try:
        version = read_version(repo_dir)
        target = validate_target(repo_dir, args.target, allow_create=not bool(args.add_app))
        project_name = args.project_name.strip() or target.name

        kit_dir = repo_dir / "templates" / "project" / "kit"
        verify_sources = verifier_sources(repo_dir, kit_dir)

        if args.add_app:
            cfg_path = safe_dest(target, "governance.config.json")
            if not cfg_path.is_file():
                raise ValueError(f"{target} 缺少 governance.config.json，请先初始化项目。")
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            existing_apps = cfg.get("apps", [])
            if not isinstance(existing_apps, list):
                raise ValueError("governance.config.json 的 apps 必须是数组。")
            new_roots = parse_apps(args.add_app)
            if not new_roots:
                raise ValueError("--add-app 未提供有效子端路径。")
            new_entries = validate_apps(existing_apps, new_roots)
            all_apps = list(existing_apps) + new_entries
            app_slugs = build_app_profile_slugs(all_apps)
            proj = str(cfg.get("projectName") or project_name)

            files_to_create: Dict[str, bytes] = {}
            for entry in new_entries:
                files_to_create.update(render_app_files(proj, str(entry["root"])))

            verify_cfg_dest = safe_dest(target, "governance.verify.json")
            updated_verify_bytes: Optional[bytes] = None
            if verify_cfg_dest.exists():
                if not verify_cfg_dest.is_file():
                    raise ValueError(f"{verify_cfg_dest} 不是常规文件，无法更新验证配置。")
                verify_cfg = json.loads(verify_cfg_dest.read_text(encoding="utf-8"))
                if not isinstance(verify_cfg, dict):
                    raise ValueError("governance.verify.json 顶层必须是 JSON 对象。")
                profiles = verify_cfg.setdefault("profiles", {})
                if not isinstance(profiles, dict):
                    raise ValueError("governance.verify.json 的 profiles 必须是 JSON 对象。")
                for entry in new_entries:
                    r = str(entry["root"])
                    for pname, pval in build_app_verify_profiles(r, app_slugs[r]).items():
                        profile = profiles.setdefault(pname, pval)
                        cwd = profile.get("cwd") if isinstance(profile, dict) else None
                        if not isinstance(cwd, str) or norm_rel(cwd) != r or profile.get("tier") != pval["tier"]:
                            raise ValueError(
                                f"已有验证 profile {pname} 与新增子端冲突，要求 cwd={r}、tier={pval['tier']}。"
                            )
                updated_verify_bytes = (json.dumps(verify_cfg, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            else:
                files_to_create[VERIFY_CONFIG] = render_verify_config(
                    to_lf((kit_dir / VERIFY_CONFIG).read_bytes()), all_apps,
                )

            for rel, src in verify_sources.items():
                dest = safe_dest(target, rel)
                if not dest.exists():
                    files_to_create[rel] = to_lf(src.read_bytes())

            for rel in files_to_create:
                safe_dest(target, rel)

            cfg["layout"] = "monorepo"
            cfg.setdefault("apps", []).extend(new_entries)
            for entry in new_entries:
                if entry["root"] not in cfg.setdefault("sourceRoots", []):
                    cfg["sourceRoots"].append(entry["root"])

            created, skipped = 0, 0
            for rel, data in sorted(files_to_create.items()):
                dest = safe_dest(target, rel)
                if dest.exists():
                    skipped += 1
                else:
                    created += 1
                    if not args.dry_run:
                        atomic_write(dest, data, executable=is_executable(rel))
            if not args.dry_run:
                if updated_verify_bytes is not None:
                    atomic_write(verify_cfg_dest, updated_verify_bytes)
                atomic_write(cfg_path, (json.dumps(cfg, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))

            tag = "[dry-run] " if args.dry_run else ""
            print(f"{tag}✓ 已追加子端 ({', '.join(new_roots)})：新建 {created} 项，保留既有 {skipped} 项。")
            print("  - 请在根 AGENTS.md 多端路由表、governance.verify.json 与 docs/overview.md 补充新端配置。")
            print("  - 新端 V1 未配置真实命令时，模板 CI 的 Project V1 检查将失败。")
            return 0

        if (target / "governance.config.json").exists():
            raise ValueError(f"{target} 已初始化（存在 governance.config.json）；追加子端请用 --add-app，更新 AI-GOVERNANCE.md 请用 scripts/gov project sync。")

        init_roots = parse_apps(args.apps) if args.apps else []
        app_entries = validate_apps([], init_roots) if init_roots else []
        routing_md = render_apps_routing_section(app_entries)

        files: Dict[str, bytes] = {}
        for p in sorted(kit_dir.rglob("*")):
            if p.is_dir() or p.name == ".DS_Store" or "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
                continue
            rel = p.relative_to(kit_dir).as_posix()
            data = to_lf(p.read_bytes())
            if rel in TEMPLATED_FILES:
                text = data.decode("utf-8").replace("__PROJECT_NAME__", project_name).replace("__APPS_ROUTING_SECTION__", routing_md)
                data = text.encode("utf-8")
            files[rel] = data

        cfg = json.loads(files["governance.config.json"])
        cfg["projectName"] = project_name
        gov_cfg = cfg.setdefault("governance", {})
        gov_cfg["mode"] = mode
        if mode == "team":
            gov_cfg["approval"] = {
                "requiredReviewers": 1,
                "allowSelfApproval": False,
                "requireCodeowners": True,
            }
        else:
            gov_cfg["approval"] = {
                "requiredReviewers": 0,
                "allowSelfApproval": True,
                "requireCodeowners": False,
            }
        if app_entries:
            cfg["layout"] = "monorepo"
            cfg["apps"] = app_entries
            for entry in app_entries:
                if entry["root"] not in cfg["sourceRoots"]:
                    cfg["sourceRoots"].append(entry["root"])
            files[VERIFY_CONFIG] = render_verify_config(files[VERIFY_CONFIG], app_entries)

            for entry in app_entries:
                files.update(render_app_files(project_name, str(entry["root"])))

        files["governance.config.json"] = (json.dumps(cfg, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        files["AI-GOVERNANCE.md"] = governance_snapshot.render(repo_dir / "templates/project/AI-GOVERNANCE.md", version)
        files["scripts/governance/check-commit-attribution.sh"] = to_lf(
            (repo_dir / "scripts" / "check-commit-attribution.sh").read_bytes()
        )
        files[VERIFY_ENTRY] = to_lf(verify_sources[VERIFY_ENTRY].read_bytes())

        if target.exists():
            for rel in files:
                safe_dest(target, rel)

        created, skipped = 0, 0
        if not args.dry_run:
            target.mkdir(parents=True, exist_ok=True)
        for rel, data in sorted(files.items()):
            dest = safe_dest(target, rel) if target.exists() else target / rel
            if dest.exists():
                skipped += 1
            else:
                created += 1
                if not args.dry_run:
                    atomic_write(dest, data, executable=is_executable(rel))

        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}✓ 已初始化项目治理骨架 (baseline-version={version}, mode={mode}): {target}（新建 {created} 项，保留既有 {skipped} 项）")
        if not args.dry_run:
            print("  - 在 AGENTS.md 与 governance.verify.json 填写真实 V1 命令并设 configured=true，否则模板 CI 的 Project V1 检查将失败。")
            if mode == "team":
                print("  - 团队模式：将 .github/CODEOWNERS 的 @team-leads 替换为真实负责人，并在远端分支保护开启必过检查与 CODEOWNERS 审批。")
            else:
                print("  - 个人模式（personal）：后续扩到团队只需在 governance.config.json 将 governance.mode 改为 team 并替换 .github/CODEOWNERS。")
            print("  - 运行 `bash scripts/governance/install-hooks.sh` 启用本地 commit-msg 门禁。")
        return 0
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
