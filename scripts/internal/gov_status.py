#!/usr/bin/env python3
"""gov_status.py — 统一状态、版本、诊断与修复入口。

子命令:
  status    整机状态：版本、渠道、规则、Skills、冲突、历史遗留、未完成事务
  version   显示安装版本、发布渠道、目标提交
  doctor    只读诊断：逐项检查并给出复查命令
  repair    修复安装：恢复中断的 Skills 事务、重建部署锁状态
  rollback  整体回滚：回退最近一次成功部署的规则与 Skills

退出码：status/doctor 在检测到异常时返回 1（可 --quiet 仅看输出）。
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[2]
INTERNAL = REPO / "scripts" / "internal"


def _home():
    override = os.environ.get("AGENTS_GOVERNANCE_TEST_HOME", "")
    return Path(override).resolve() if override else Path.home()


STATE = _home() / ".local" / "state" / "agents-governance"
INSTALLATION = STATE / "installation.json"
SKILL_STATE = STATE / "skills" / "state.json"
LEGACY_SKILL_STATE = _home() / ".local" / "state" / "agent-governance" / "skills" / "state.json"
GOV_VERSION = _home() / ".codex" / ".gov-version"


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run(cmd):
    return subprocess.run(cmd, cwd=str(REPO), text=True, capture_output=True, check=False)


def installation():
    return read_json(INSTALLATION) or {}


def shell_out(cmd):
    proc = run(cmd)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def cmd_status(args):
    inst = installation()
    version_file = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    installed = GOV_VERSION.read_text(encoding="utf-8").strip() if GOV_VERSION.is_file() else "未安装"

    rules_code, _ = shell_out(["bash", str(INTERNAL / "distribute.sh"), "--check"])
    state = read_json(SKILL_STATE) or {}
    managed = state.get("managed") or {}
    skills_ready = "正常" if managed else "未安装"

    pending = STATE / "skills" / "pending.json"
    pending_tx = "有" if pending.exists() else "无"

    legacy = 0
    legacy_state = read_json(LEGACY_SKILL_STATE) or {}
    if legacy_state.get("managed"):
        legacy = len(legacy_state["managed"])

    rows = [
        ("安装版本", installed),
        ("仓库版本", version_file),
        ("发布渠道", inst.get("channel", "未记录")),
        ("安装模式", str(inst.get("mode") or "未记录")),
        ("整机状态", inst.get("status", "未知")),
        ("规则分发", "一致" if rules_code == 0 else "不一致"),
        ("Skills", skills_ready),
        ("受管路径", str(len(managed))),
        ("历史遗留", f"{legacy} 条" if legacy else "无"),
        ("待恢复事务", pending_tx),
    ]
    width = max(len(k) for k, _ in rows)
    print("Agents Governance")
    for key, value in rows:
        print(f"  {key:<{width}}  {value}")

    healthy = (
        rules_code == 0
        and inst.get("status") == "complete"
        and pending_tx == "无"
        and not legacy
    )
    print(f"\n整体状态  {'正常' if healthy else '需关注'}")
    if args.json:
        print(json.dumps({
            "installed": installed, "repo_version": version_file,
            "channel": inst.get("channel"), "mode": inst.get("mode"),
            "install_status": inst.get("status"), "rules": rules_code == 0,
            "managed": len(managed), "legacy": legacy,
            "pending": pending_tx != "无", "healthy": healthy,
        }, ensure_ascii=False))
    return 0 if (healthy or args.allow_unhealthy) else 1


def cmd_version(args):
    inst = installation()
    installed = GOV_VERSION.read_text(encoding="utf-8").strip() if GOV_VERSION.is_file() else "未安装"
    print(f"安装版本: {installed}")
    print(f"发布渠道: {inst.get('channel', '未记录')}")
    print(f"安装模式: {inst.get('mode', '未记录')}")
    print(f"仓库版本: {(REPO / 'VERSION').read_text(encoding='utf-8').strip()}")
    if inst.get("updated"):
        import time
        print(f"最近更新: {time.strftime('%Y-%m-%d', time.localtime(inst['updated']))}")
    return 0


def cmd_doctor(args):
    problems = []
    checks = [
        ("规则一致性", ["bash", str(INTERNAL / "distribute.sh"), "--check"]),
    ]
    for label, cmd in checks:
        code, _ = shell_out(cmd)
        if code != 0:
            problems.append(label)
            print(f"✗ {label}: 不一致（复查: bash scripts/gov distribute --check）")
        else:
            print(f"✓ {label}")

    inst = installation()
    if inst.get("status") == "complete":
        print("✓ 整机安装记录")
    else:
        problems.append("整机安装记录")
        print(f"✗ 整机安装记录: {inst.get('status', '缺失')}（复查: bash scripts/gov install）")

    pending = STATE / "skills" / "pending.json"
    if pending.exists():
        problems.append("未完成事务")
        print("✗ 未完成事务（修复: bash scripts/gov repair）")
    else:
        print("✓ 无未完成事务")

    if problems:
        print(f"\n发现 {len(problems)} 项需关注。")
        return 1 if not args.allow_unhealthy else 0
    print("\n诊断通过。")
    return 0


def cmd_repair(args):
    py = sys.executable
    cmd = [py, "-B", str(INTERNAL / "skills.py"), "rollback"]
    proc = run(cmd)
    if proc.returncode == 0:
        print("已恢复 Skills 事务。")
        return 0
    # rollback 失败可能只是没有事务；重新执行 install 重建整机状态。
    print("无待恢复事务或恢复失败，重新执行安装以重建状态。", file=sys.stderr)
    return run(["bash", str(INTERNAL / "deploy.py")]).returncode


def cmd_rollback(args):
    py = sys.executable
    sk = [py, "-B", str(INTERNAL / "skills.py"), "rollback"]
    if run(sk).returncode != 0:
        print("提示: Skills 无最近事务可回退。", file=sys.stderr)
    dist = ["bash", str(INTERNAL / "distribute.sh"), "--rollback"]
    if run(dist).returncode != 0:
        print("错误: 规则回滚失败。", file=sys.stderr)
        return 1
    print("已回退最近一次部署的规则与 Skills。")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_status = sub.add_parser("status")
    p_status.add_argument("--json", action="store_true")
    p_status.add_argument("--allow-unhealthy", action="store_true")
    p_doctor = sub.add_parser("doctor")
    p_doctor.add_argument("--allow-unhealthy", action="store_true")
    sub.add_parser("version")
    sub.add_parser("repair")
    sub.add_parser("rollback")
    args = parser.parse_args()
    handlers = {
        "status": cmd_status, "version": cmd_version, "doctor": cmd_doctor,
        "repair": cmd_repair, "rollback": cmd_rollback,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
