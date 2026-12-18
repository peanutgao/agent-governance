#!/usr/bin/env python3
"""release_meta.py — 统一的发布版本解析与状态判定。

供 update.sh 与 gov 的版本提示复用；bootstrap 启动器在 clone 之前单文件运行，
无法依赖仓库内模块，故保持自包含实现。

子命令:
  check    只读判定目标版本相对本机已装版本的状态，查询失败返回非零
  resolve  解析实际更新目标（ref / sha / version），隐式降级一律拒绝

状态（check）:
  up-to-date          已是最新
  upgrade-available   存在可升级版本
  ahead               本机领先远端发布
  pinned              版本已锁定且目标未变
  remote-unreachable  远端不可达（非零）
  tag-not-found       指定版本不存在（非零）
  no-compatible-tag   无可用 SemVer 标签（非零）
  downgrade-refused   目标低于本机已装版本（非零）
"""

import argparse
import os
import re
import subprocess
import sys

VER_RE = re.compile(r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
TAG_RE = re.compile(r"^refs/tags/(v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*))$")
REF_RE = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")


class RemoteUnreachable(Exception):
    pass


def parse_ver(text):
    match = VER_RE.match((text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def git(repo, *args, timeout=25):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/bin/false")
    try:
        # 先确认这是有效 git 仓，避免 git 把 "origin" 当作相对路径误解析到邻近目录。
        inside = subprocess.run(
            ["git", "-C", repo, "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, timeout=timeout, env=env, check=False,
        )
        if inside.returncode != 0:
            raise RemoteUnreachable(f"非有效治理仓: {repo}")
        configured = subprocess.run(
            ["git", "-C", repo, "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=timeout, env=env, check=False,
        )
        if configured.returncode != 0:
            raise RemoteUnreachable("治理仓未配置 origin 远端")
        return subprocess.run(
            ["git", "-C", repo, *args], capture_output=True, text=True,
            timeout=timeout, env=env, check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as error:
        raise RemoteUnreachable(str(error)) from error


def list_tags(repo):
    proc = git(repo, "ls-remote", "--tags", "origin", "refs/tags/v*")
    if proc.returncode != 0:
        raise RemoteUnreachable(proc.stderr.strip() or "git ls-remote --tags 失败")
    tags = []
    for line in proc.stdout.splitlines():
        parts = line.strip().split("\t")
        if len(parts) != 2 or parts[1].endswith("^{}"):
            continue
        match = TAG_RE.match(parts[1])
        if match:
            tags.append((parse_ver(match.group(1)), match.group(1), parts[0]))
    return tags


def remote_branch_sha(repo, branch="main"):
    proc = git(repo, "ls-remote", "origin", f"refs/heads/{branch}")
    if proc.returncode != 0:
        raise RemoteUnreachable(proc.stderr.strip() or "git ls-remote origin 失败")
    for line in proc.stdout.splitlines():
        parts = line.strip().split("\t")
        if len(parts) == 2 and parts[1] == f"refs/heads/{branch}":
            return parts[0]
    raise RemoteUnreachable(f"远端无 {branch} 分支")


def resolve(repo, ref):
    """返回 (kind, target_ref, target_sha, target_ver_str, error_status)。"""
    if ref == "main":
        sha = remote_branch_sha(repo, "main")
        return "branch", "main", sha, None, None
    if ref == "latest":
        tags = list_tags(repo)
        if not tags:
            return "tag", None, None, None, "no-compatible-tag"
        key, tag, sha = max(tags, key=lambda item: item[0])
        return "tag", tag, sha, tag, None
    if REF_RE.match(ref):
        tags = list_tags(repo)
        for key, tag, sha in tags:
            if tag == ref:
                return "tag", tag, sha, tag, None
        return "tag", None, None, None, "tag-not-found"
    return "invalid", None, None, None, "invalid-ref"


def _shell_quote(value):
    """安全单引号转义：值内单引号用 '\\'' 闭合重开，换行折叠为空格。"""
    text = " ".join(str(value).split())
    return "'" + text.replace("'", "'\\''") + "'"


def emit(status, *, kind="", target_ref="", target_sha="", target_ver="",
         current_ver="", ref="", message=""):
    fields = {
        "STATUS": status, "KIND": kind, "TARGET_REF": target_ref,
        "TARGET_SHA": target_sha, "TARGET_VER": target_ver,
        "CURRENT_VER": current_ver, "REF": ref, "MESSAGE": message,
    }
    for key, value in fields.items():
        print(f"{key}={_shell_quote(value)}")


def downgrade(current, target):
    cur, tgt = parse_ver(current), parse_ver(target)
    return bool(cur and tgt and tgt < cur)


def cmd_check(args):
    current = args.installed.strip() or "unknown"
    try:
        kind, target_ref, target_sha, target_ver, error = resolve(args.repo, args.ref)
    except RemoteUnreachable as exc:
        emit("remote-unreachable", ref=args.ref, current_ver=current,
             message=f"远端不可达，无法判定是否有新版本: {exc}")
        return 2

    if error == "invalid-ref":
        emit(error, ref=args.ref, current_ver=current, message=f"非法的版本引用: {args.ref}")
        return 2
    if error in {"tag-not-found", "no-compatible-tag"}:
        text = "指定版本不存在" if error == "tag-not-found" else "远端无可用 SemVer 标签"
        emit(error, ref=args.ref, current_ver=current, message=f"{text}: {args.ref}")
        return 3

    cur = parse_ver(current)
    # check 是只读判定：目标低于本机时报告 ahead，不阻塞；
    # 真正的降级拒绝发生在 resolve（执行更新）阶段。
    if kind == "branch":
        emit("upgrade-available", kind=kind, target_ref=target_ref, target_sha=target_sha,
             current_ver=current, ref=args.ref,
             message=f"main 远端提交 {target_sha[:12]}，可跟踪更新。")
        return 0

    tgt = parse_ver(target_ver)
    if cur and tgt:
        if tgt > cur:
            status, message = "upgrade-available", f"发现新版本 {target_ver}（本机 {current}）。"
        elif tgt == cur:
            status, message = "up-to-date", f"当前已是 {target_ver}。"
        else:
            status, message = "ahead", f"本机 {current} 领先远端发布 {target_ver}。"
    else:
        status, message = "pinned", f"目标 {target_ref}（本机 {current}）。"
    emit(status, kind=kind, target_ref=target_ref, target_sha=target_sha,
         target_ver=target_ver or "", current_ver=current, ref=args.ref, message=message)
    return 0


def cmd_resolve(args):
    try:
        kind, target_ref, target_sha, target_ver, error = resolve(args.repo, args.ref)
    except RemoteUnreachable as exc:
        emit("remote-unreachable", ref=args.ref, message=f"远端不可达: {exc}")
        return 2

    if error:
        emit(error, ref=args.ref, message=f"无法解析目标版本: {args.ref}")
        return 3

    if downgrade(args.installed, target_ver):
        emit("downgrade-refused", kind=kind, target_ref=target_ref, target_sha=target_sha,
             target_ver=target_ver or "", current_ver=args.installed.strip(), ref=args.ref,
             message=f"目标版本 {target_ver or target_ref} 低于本机已装版本 {args.installed.strip()}，拒绝隐式降级；如需回退请用显式回滚。")
        return 4

    emit("ok", kind=kind, target_ref=target_ref, target_sha=target_sha,
         target_ver=target_ver or "", current_ver=args.installed.strip(), ref=args.ref)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "resolve"))
    parser.add_argument("--repo", required=True, help="治理仓路径")
    parser.add_argument("--ref", default="main", help="main / latest / vX.Y.Z")
    parser.add_argument("--installed", default="", help="本机已装版本（来自 .gov-version）")
    args = parser.parse_args()
    if not REF_RE.match(args.ref) and args.ref not in {"main", "latest"}:
        emit("invalid-ref", ref=args.ref, message=f"非法的版本引用: {args.ref}")
        return 2
    if args.command not in {"check", "resolve"}:
        return 2
    if not os.path.isdir(args.repo):
        emit("invalid-repo", message=f"治理仓路径不存在: {args.repo}")
        return 2
    return cmd_check(args) if args.command == "check" else cmd_resolve(args)


if __name__ == "__main__":
    sys.exit(main())
