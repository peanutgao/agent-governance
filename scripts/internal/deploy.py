#!/usr/bin/env python3
"""deploy.py — 整机安装事务编排。

把规则分发（distribute.sh）、Skills 同步（skills.py）、退役清理串成一次可恢复的部署：
  1. 获取部署锁，写 installation.json = in-progress
  2. 记录分发前的最新快照名
  3. 分发规则（distribute 自身有整组快照）
  4. 同步 Skills（--keep-conflicts 默认保护手改）
  5. 清理退役 Skills
  6. 验收：distribute --check + skills status
  7. 成功 → installation.json = complete；失败 → 逆序补偿（skills rollback + distribute --rollback）

installation.json 是整机是否安装成功的真相源；.gov-version 只代表规则分发版本。
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
from skills_store import lock_file, write_json, read_json, remove_tree

REPO = Path(__file__).resolve().parents[2]
INTERNAL = REPO / "scripts" / "internal"


def device_home():
    # 仅用于隔离测试：正常运行时取真实 HOME。
    override = os.environ.get("AGENTS_GOVERNANCE_TEST_HOME", "")
    return Path(override).resolve() if override else Path.home()


def state_root():
    return device_home() / ".local" / "state" / "agents-governance"


def installation_path():
    return state_root() / "installation.json"


def run(cmd):
    proc = subprocess.run(cmd, cwd=str(REPO), text=True, check=False)
    return proc.returncode


def version():
    return (REPO / "VERSION").read_text(encoding="utf-8").strip()


def gov_version_path():
    return device_home() / ".codex" / ".gov-version"


def snapshot_names():
    root = device_home() / ".codex" / ".gov-backup"
    if not root.is_dir():
        return set()
    return {p.name for p in root.iterdir() if p.is_dir() and not p.is_symlink() and p.name[:1].isdigit()}


def write_state(status, **extra):
    data = {
        "status": status,
        "version": version(),
        "repo": str(REPO),
        "updated": int(time.time()),
    }
    data.update(extra)
    write_json(installation_path(), data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("personal", "team", "core"))
    parser.add_argument("--overwrite-all", action="store_true")
    parser.add_argument("--skip-clean", action="store_true", help="update 流程自带 clean 时使用")
    args = parser.parse_args()

    state_root().mkdir(mode=0o700, parents=True, exist_ok=True)
    py = sys.executable
    installed_before = ""
    if gov_version_path().is_file():
        installed_before = gov_version_path().read_text(encoding="utf-8").strip()

    with (state_root() / "deploy.lock").open("a+b") as lock:
        try:
            lock_file(lock)
        except BlockingIOError:
            print("错误: 已有安装/更新事务正在执行。", file=sys.stderr)
            return 1

        write_state("in-progress", mode=args.mode, stage="distribute",
                    installed_before=installed_before)
        snaps_before = snapshot_names()

        # 阶段 1：规则分发。
        code = run(["bash", str(INTERNAL / "distribute.sh")])
        if code != 0:
            write_state("failed", mode=args.mode, stage="distribute", exit=code)
            print("错误: 规则分发失败，未进入 Skills 阶段。", file=sys.stderr)
            return code

        dist_changed = bool(snapshot_names() - snaps_before)

        # 阶段 2：Skills 同步（默认保护手改）。
        write_state("in-progress", mode=args.mode, stage="skills",
                    installed_before=installed_before, distribute_changed=dist_changed)
        sync_cmd = [py, "-B", str(INTERNAL / "skills.py"), "sync"]
        test_home = os.environ.get("AGENTS_GOVERNANCE_TEST_HOME", "")
        if test_home:
            sync_cmd.extend(["--home", test_home])
        if args.overwrite_all:
            sync_cmd.append("--overwrite-all")
        else:
            sync_cmd.append("--keep-conflicts")
        if args.mode:
            sync_cmd.extend(["--mode", args.mode])
        code = run(sync_cmd)
        if code != 0:
            return compensate(code, args.mode, dist_changed, "skills-sync")

        # 阶段 3：退役清理。
        if not args.skip_clean:
            write_state("in-progress", mode=args.mode, stage="clean",
                        installed_before=installed_before, distribute_changed=dist_changed)
            clean_cmd = [py, "-B", str(INTERNAL / "skills.py"), "clean"]
            if os.environ.get("AGENTS_GOVERNANCE_TEST_HOME"):
                clean_cmd.extend(["--home", os.environ["AGENTS_GOVERNANCE_TEST_HOME"]])
            code = run(clean_cmd)
            if code != 0:
                return compensate(code, args.mode, dist_changed, "clean")

        # 验收。
        write_state("in-progress", mode=args.mode, stage="verify",
                    installed_before=installed_before, distribute_changed=dist_changed)
        code = run(["bash", str(INTERNAL / "distribute.sh"), "--check"])
        if code != 0:
            return compensate(code, args.mode, dist_changed, "verify-distribute")

        write_state("complete", mode=args.mode, stage="done",
                    installed_before=installed_before, distribute_changed=dist_changed)
        print("==> 整机安装验收通过。")
    return 0


def compensate(code, mode, dist_changed, failed_stage):
    print(f"错误: 部署在 {failed_stage} 阶段失败（exit {code}），开始逆序补偿。", file=sys.stderr)
    write_state("compensating", mode=mode, stage=failed_stage, exit=code)
    # Skills 事务有自身 pending/recover，先尝试回滚一次（若本次无变更则无副作用地报错，忽略）。
    rb_cmd = [sys.executable, "-B", str(INTERNAL / "skills.py"), "rollback"]
    if os.environ.get("AGENTS_GOVERNANCE_TEST_HOME"):
        rb_cmd.extend(["--home", os.environ["AGENTS_GOVERNANCE_TEST_HOME"]])
    run(rb_cmd)
    # 仅当本次分发确实产生新快照时回滚规则，避免误回滚到更早的状态。
    if dist_changed:
        run(["bash", str(INTERNAL / "distribute.sh"), "--rollback"])
    write_state("failed", mode=mode, stage=failed_stage, exit=code, compensated=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
