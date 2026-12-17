"""Review a narrow set of Claude Code allow rules without copying personal settings."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

SOURCE = "https://claude.dev/blog/rethinking-claude-code-best-practices/"
CANDIDATES = {
    "Bash": "允许任意 Bash 命令",
    "Bash(*)": "允许任意 Bash 命令",
    "Bash(python*)": "允许任意 python 前缀命令",
    "Bash(git *)": "覆盖所有 Git 子命令，包括改写历史",
    "Bash(git push *)": "也可能放行强制推送",
}
for rule, reason in list(CANDIDATES.items()):
    if rule.endswith(" *)"):
        CANDIDATES[rule.replace(" *)", ":*)")] = reason


def settings_path(project):
    if project is not None:
        root = project.resolve(strict=True)
        return root / ".claude" / "settings.local.json"
    home = Path.home().resolve()
    directory = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    if not directory.is_absolute() or ".." in directory.parts or home not in directory.resolve().parents:
        raise ValueError("CLAUDE_CONFIG_DIR 须为用户主目录内的绝对路径。")
    return directory / "settings.json"


def read_settings(path):
    for part in (path.parent, path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("拒绝处理链接或重定向目录。")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("仅支持非硬链接的普通文件。")
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise ValueError("文件不属于当前用户。")
    return (info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns, path.read_bytes())


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("配置含重复键，已停止。")
    return obj


def reject_constant(_):
    raise ValueError("配置包含无效 JSON 数值。")


def member_start(text, start, key):
    # Walk only direct members of a validated object. Preserve unrelated bytes,
    # including numeric literals, escaping, line endings and nested namesakes.
    decoder = json.JSONDecoder()
    pos = start + 1
    while True:
        while text[pos] in " \t\r\n,":
            pos += 1
        name, pos = decoder.raw_decode(text, pos)
        while text[pos] in " \t\r\n:":
            pos += 1
        if name == key:
            return pos
        _, pos = decoder.raw_decode(text, pos)


def replace_allow(path, original, text, remaining):
    start = member_start(text, member_start(text, text.index("{"), "permissions"), "allow")
    _, end = json.JSONDecoder().raw_decode(text, start)
    updated = text[:start] + json.dumps(remaining, ensure_ascii=True) + text[end:]
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(updated.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "posix":
            tmp.chmod(original[2] & 0o600)
        if read_settings(path) != original:
            raise ValueError("确认期间配置已变化，取消写入，请重新检查。")
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def review(path, cleanup):
    print(f"Claude 官方最佳实践建议复查历史 allow 授权。{SOURCE}")
    print(f"检查目标 {str(path)!r}")
    original = read_settings(path)
    if original is None:
        print("未找到配置，跳过。")
        return
    text = original[-1].decode("utf-8")
    config = json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)
    permissions = config.get("permissions", {}) if isinstance(config, dict) else None
    allow = permissions.get("allow", []) if isinstance(permissions, dict) else None
    if not isinstance(allow, list) or not all(isinstance(item, str) for item in allow):
        raise ValueError("配置结构异常，无法安全检查 permissions.allow。")
    matches = [rule for rule in CANDIDATES if rule in allow]
    print(f"本仓匹配 {len(matches)} 类宽泛授权，其他 {sum(r not in CANDIDATES for r in allow)} 条未评估。")
    if not matches:
        return
    for rule in matches:
        print(f"  {rule} × {allow.count(rule)}  {CANDIDATES[rule]}")
    if not cleanup:
        print("只读预览。加 --cleanup 可逐项授权移除。")
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ValueError("清理需要交互终端，拒绝管道或重定向授权。")
    print("移除后可能重新询问权限。仅改 allow 数组，不备份含凭据的配置文件。")
    selected = []
    for rule in matches:
        answer = input(f"移除 {rule} 的全部 {allow.count(rule)} 条记录？[y/N] ")
        if answer.strip().lower() in ("y", "yes"):
            selected.append(rule)
    if not selected:
        print("全部保留。")
        return
    replace_allow(path, original, text, [r for r in allow if r not in selected])
    print("已移除以下授权。如需恢复，请在原文件 permissions.allow 中重新添加对应规则。")
    for rule in selected:
        print(f"  {rule} × {allow.count(rule)}")


def main():
    parser = argparse.ArgumentParser(prog="gov claude", description="复查 Claude Code 历史授权，默认只读。", allow_abbrev=False)
    parser.add_argument("--project", type=Path, help="仅检查指定项目的 .claude/settings.local.json")
    parser.add_argument("--cleanup", action="store_true", help="仅在交互终端逐项授权移除")
    args = parser.parse_args()
    try:
        review(settings_path(args.project), args.cleanup)
    except (KeyboardInterrupt, EOFError):
        print("取消授权。", file=sys.stderr)
        return 130
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError, RuntimeError):
        print("无法安全读取、解析或更新配置，请在本机检查路径、权限及 JSON 格式。", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
