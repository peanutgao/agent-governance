#!/usr/bin/env python3
"""project_upgrade.py — 项目治理升级的只读预览（不修改业务仓）。

子命令:
  status   列出项目治理各组件的当前版本/一致性
  upgrade  对比项目治理骨架与当前 kit 基线，输出可安全升级项与需人工合并项

原则：设备更新不自动修改业务仓；upgrade 默认 dry-run，绝不写入目标项目。
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import init_project_governance as ipg

REPO = Path(__file__).resolve().parents[2]


def sha256(data):
    return hashlib.sha256(data).hexdigest()[:12]


def project_target(raw):
    target = Path(raw).expanduser().resolve()
    if not target.is_dir():
        raise ValueError(f"目标项目目录不存在: {target}")
    return target


def baseline_files(target):
    """构造项目治理骨架的期望文件（键为目标相对路径）。"""
    kit_dir = REPO / "templates" / "project" / "kit"
    sources = ipg.verifier_sources(REPO, kit_dir)
    files = {}
    for rel, src in sources.items():
        files[rel] = ipg.to_lf(src.read_bytes())
    rendered = ipg.governance_snapshot.render(
        REPO / "templates/project/AI-GOVERNANCE.md",
        ipg.read_version(REPO),
    )
    files["AI-GOVERNANCE.md"] = rendered if isinstance(rendered, bytes) else rendered.encode("utf-8")
    files["scripts/governance/check-commit-attribution.sh"] = ipg.to_lf(
        (REPO / "scripts/check-commit-attribution.sh").read_bytes()
    )
    return files


def cmd_status(args):
    target = project_target(args.target)
    expected = baseline_files(target)
    cfg_path = target / "governance.config.json"
    cfg = {}
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except ValueError:
            cfg = {}

    print(f"项目治理状态: {target}")
    print(f"  基线版本     {(REPO / 'VERSION').read_text(encoding='utf-8').strip()}")
    print(f"  项目版本     {cfg.get('baselineVersion', cfg.get('version', '未记录'))}")
    print(f"  治理模式     {cfg.get('governance', {}).get('mode', cfg.get('mode', '未记录'))}")
    for rel in sorted(expected):
        path = target / rel
        state = "缺失" if not path.is_file() else (
            "一致" if ipg.to_lf(path.read_bytes()) == expected[rel] else "有差异"
        )
        print(f"  {rel:<48} {state}")
    for rel in ("scripts/governance/install-hooks.sh", ".github/CODEOWNERS"):
        path = target / rel
        print(f"  {rel:<48} {'存在' if path.exists() else '缺失'}")
    return 0


def cmd_upgrade(args):
    target = project_target(args.target)
    expected = baseline_files(target)
    safe, manual, missing = [], [], []
    for rel in sorted(expected):
        path = target / rel
        dest = ipg.safe_dest(target, rel)
        if not dest.is_file():
            missing.append(rel)
            continue
        current = ipg.to_lf(dest.read_bytes())
        if current == expected[rel]:
            continue
        # 能明确由模板再生成、且不含项目专属标记的，列为可安全升级；其余需人工合并。
        if rel == "AI-GOVERNANCE.md" or "governance.config" in rel:
            manual.append(rel)
        else:
            safe.append(rel)

    print(f"项目治理升级预览（dry-run，不修改业务仓）: {target}")
    print("\n可安全升级（模板再生成）:")
    for rel in safe or ["  （无）"]:
        print(f"  - {rel}")
    print("\n需人工合并（项目专属内容）:")
    for rel in manual or ["  （无）"]:
        print(f"  - {rel}")
    print("\n缺失（可初始化）:")
    for rel in missing or ["  （无）"]:
        print(f"  - {rel}")
    print("\n实际应用请使用对应 project 子命令并逐仓评审，设备命令不会静默改写业务仓。")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "upgrade"):
        p = sub.add_parser(name)
        p.add_argument("--target", required=True)
    args = parser.parse_args()
    try:
        return cmd_status(args) if args.command == "status" else cmd_upgrade(args)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
