"""Render project governance snapshots and check their embedded content digest."""

import argparse
import hashlib
import re
from pathlib import Path

# Keep the original digest input so uncommitted snapshots from older versions remain verifiable.
HASH_SEED = b"416fd18874c6a253af427226a890c03d0b35da8c2d33ceaec46be376de67ef1d"
HEADER = b"> baseline-content-sha256: "
HASH_FIELD = re.compile(rb"^> baseline-content-sha256: (.*)$", re.MULTILINE)


def digest(data: bytes) -> bytes:
    normalized = HASH_FIELD.sub(HEADER + HASH_SEED, data)
    return hashlib.sha256(normalized).hexdigest().encode("ascii")


def render(template: Path, version: str) -> bytes:
    data = template.read_bytes().replace(b"\r\n", b"\n")
    if HASH_FIELD.findall(data) != [b"__BASELINE_HASH__"] or b"__BASELINE_VERSION__" not in data:
        raise ValueError("AI-GOVERNANCE.md 模板需要版本占位符和唯一的哈希占位行。")
    data = data.replace(b"__BASELINE_VERSION__", version.encode("ascii"))
    result = HASH_FIELD.sub(HEADER + digest(data), data)
    if b"__BASELINE_" in result:
        raise ValueError("AI-GOVERNANCE.md 渲染后仍残留占位符。")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--render", nargs=2, metavar=("VERSION", "OUTPUT"))
    args = parser.parse_args()
    if args.render:
        version, output = args.render
        Path(output).write_bytes(render(args.path, version))
    else:
        data = args.path.read_bytes()
        if HASH_FIELD.findall(data) != [digest(data)]:
            raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc))
