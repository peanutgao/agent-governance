#!/usr/bin/env python3
"""Portable cross-platform verification scheduler (sync / local sticky-slot / remote CI)."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime
import errno
import hashlib
import json
import math
import os
import random
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple, TypeVar, Union
from urllib.parse import urlsplit

sys.dont_write_bytecode = True

DEFAULT_STATE_DIR = Path.home() / ".local" / "state" / "agents-governance" / "verify"
STATE_DIR_ENV = "AGENTS_GOVERNANCE_VERIFY_STATE_DIR"
CONFIG_FILENAME = "governance.verify.json"

TERMINAL_STATES = frozenset(
    {"passed", "failed", "cancelled", "interrupted", "superseded", "timeout"}
)
ACTIVE_STATES = frozenset({"queued", "running"})
# 取不到工作树同步锁时的退出码：未执行（deferred），不等于通过或失败。
DEFERRED_EXIT_CODE = 75
CI_DISPATCH_LOCK_TIMEOUT = 300.0
VALID_EXECUTORS = frozenset({"local-slot", "ci-dispatch"})
VALID_CI_PROVIDERS = frozenset({"github-actions", "command"})
VALID_MODES = frozenset({"sync", "async"})
VALID_TIERS = frozenset({"V1", "V2", "V3"})
PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

GIT_ENV_STRIP = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
    "GIT_SUPER_PREFIX",
    "GIT_SHALLOW_FILE",
    "GIT_GRAFT_FILE",
)

ERROR_LINE_RE = re.compile(
    r"(?:^|\b)(?:error|failed|failure|exception|traceback|assertionerror|panic|fatal|timed out|timeout)(?:\b|:)",
    re.IGNORECASE,
)

T = TypeVar("T")


class VerifyError(RuntimeError):
    """Structured operational error with explicit process exit code."""

    def __init__(self, message: str, exit_code: int = 1, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code
        self.details = details or {}


class CIPollUnavailable(VerifyError):
    """CI 查询命令本身失败（网络抖动、限流），远端运行状态未知，可稍后重试。"""


# 每次 CI 轮询都调远端 API：默认间隔放宽，避免 `wait` 耗尽 GitHub 限额。
CI_WAIT_POLL_INTERVAL = 15.0
CI_MIN_POLL_INTERVAL = 5.0
LOCAL_WAIT_POLL_INTERVAL = 0.25
CI_WAIT_MAX_CONSECUTIVE_POLL_FAILURES = 3


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat(timespec="microseconds").replace("+00:00", "Z")


def norm_real_path(path: Path) -> Path:
    return Path(os.path.realpath(os.path.expanduser(str(path))))


def norm_cmp_path(path: Path) -> Path:
    return Path(os.path.normcase(os.path.realpath(os.path.expanduser(str(path)))))


def is_inside(child: Path, parent: Path) -> bool:
    c = norm_cmp_path(child)
    p = norm_cmp_path(parent)
    return c == p or p in c.parents


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def remove_tree(path: Path) -> None:
    root = Path(path)
    if not root.exists() and not root.is_symlink():
        return
    if root.is_symlink() or root.is_file():
        root.unlink(missing_ok=True)
        return

    def handle_readonly(func: Callable[[str], Any], failed: str, exc: BaseException) -> None:
        if not isinstance(exc, PermissionError) or func not in (os.unlink, os.rmdir, os.remove):
            raise exc
        target = Path(failed)
        parent = target.parent
        if is_inside(parent, root) and not parent.is_symlink():
            try:
                os.chmod(parent, 0o700)
            except OSError:
                pass
        if is_inside(target, root) and not target.is_symlink():
            try:
                os.chmod(target, 0o700 if target.is_dir() else 0o600)
            except OSError:
                pass
        func(failed)

    if sys.version_info >= (3, 12):
        shutil.rmtree(root, onexc=handle_readonly)
    else:
        def handle_onerror(func: Callable[[str], Any], failed: str, exc_info: Any) -> None:
            handle_readonly(func, failed, exc_info[1])

        shutil.rmtree(root, onerror=handle_onerror)


def sanitized_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = dict(os.environ)
    for key in GIT_ENV_STRIP:
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def git_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    merged: Dict[str, str] = {"GIT_TERMINAL_PROMPT": "0"}
    if extra:
        merged.update(extra)
    return sanitized_env(merged)


def ensure_empty_hooks_dir(state_dir: Path) -> Path:
    hooks_dir = state_dir / "empty-hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    return hooks_dir


def run_git(
    args: Sequence[str],
    *,
    cwd: Optional[Path] = None,
    hooks_dir: Optional[Path] = None,
    env_extra: Optional[Dict[str, str]] = None,
    input_data: Optional[Union[str, bytes]] = None,
    binary: bool = False,
    check: bool = True,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess:
    env = git_env(env_extra)
    if hooks_dir is not None:
        hooks_dir.mkdir(parents=True, exist_ok=True)
    hooks = contextlib.nullcontext(hooks_dir) if hooks_dir is not None else tempfile.TemporaryDirectory(prefix="gov-verify-hooks-")
    with hooks as active_hooks:
        cmd = ["git", "-c", f"core.hooksPath={active_hooks}", *args]
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            input=input_data,
            capture_output=True,
            text=not binary,
            encoding=None if binary else "utf-8",
            errors=None if binary else "replace",
            timeout=timeout,
            check=False,
        )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        raise VerifyError(f"git command failed ({' '.join(args[:4])}): {detail}")
    return proc


@dataclasses.dataclass
class RepoIdentity:
    repo_root: Path
    git_common_dir: Path
    repo_id: str
    worktree_id: str


def discover_repo(repo_arg: Optional[str]) -> RepoIdentity:
    base = Path(repo_arg) if repo_arg else Path.cwd()
    if not base.exists() or not base.is_dir():
        raise VerifyError(f"Repository path does not exist or is not a directory: {base}")
    base_real = norm_real_path(base)

    top_proc = run_git(["rev-parse", "--show-toplevel"], cwd=base_real, check=False)
    if top_proc.returncode != 0:
        raise VerifyError(f"Not a Git repository: {base_real}")
    raw_top = top_proc.stdout.strip()
    if not raw_top:
        raise VerifyError(f"Could not determine Git worktree root for: {base_real}")
    repo_root = norm_real_path(Path(raw_top))

    common_proc = run_git(["rev-parse", "--git-common-dir"], cwd=repo_root, check=False)
    if common_proc.returncode != 0:
        raise VerifyError(f"Could not determine Git common dir for: {repo_root}")
    raw_common = common_proc.stdout.strip()
    common_candidate = Path(raw_common)
    if not common_candidate.is_absolute():
        common_candidate = repo_root / common_candidate
    git_common_dir = norm_real_path(common_candidate)

    repo_id = sha256_hex(os.path.normcase(str(git_common_dir)))[:16]
    worktree_id = sha256_hex(os.path.normcase(str(repo_root)))[:16]
    return RepoIdentity(
        repo_root=repo_root,
        git_common_dir=git_common_dir,
        repo_id=repo_id,
        worktree_id=worktree_id,
    )


def try_discover_repo(repo_arg: Optional[str]) -> Optional[RepoIdentity]:
    try:
        return discover_repo(repo_arg)
    except VerifyError:
        return None


def normalize_safe_rel_path(raw: str, *, allow_dot: bool = False) -> str:
    if not isinstance(raw, str):
        raise ValueError("path must be a string")
    if "\x00" in raw:
        raise ValueError(f"path contains NUL byte: {raw!r}")
    text = raw.replace("\\", "/").strip()
    if not text:
        if allow_dot:
            return "."
        raise ValueError("path must not be empty")
    if text == ".":
        if allow_dot:
            return "."
        raise ValueError("path must not be '.'")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise ValueError(f"path must be relative, not absolute: {raw!r}")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts:
        if allow_dot:
            return "."
        raise ValueError(f"path must not be empty: {raw!r}")
    for part in parts:
        if part == "..":
            raise ValueError(f"path must not contain '..' traversal: {raw!r}")
    return "/".join(parts)


def resolve_safe_cwd(base_root: Path, cwd_rel: str, *, must_exist: bool = True) -> Path:
    norm = normalize_safe_rel_path(cwd_rel, allow_dot=True)
    real_root = norm_real_path(base_root)
    if norm == ".":
        return real_root
    cursor = real_root
    for part in norm.split("/"):
        cursor = cursor / part
        if cursor.is_symlink():
            resolved_link = norm_real_path(cursor)
            if not is_inside(resolved_link, real_root):
                raise VerifyError(f"cwd symlink escapes repository root: {cwd_rel!r}")
    resolved = norm_real_path(real_root / norm)
    if not is_inside(resolved, real_root):
        raise VerifyError(f"cwd escapes repository root: {cwd_rel!r}")
    if must_exist and not resolved.is_dir():
        raise VerifyError(f"cwd directory does not exist inside workspace: {cwd_rel!r}")
    return resolved


def validate_command_list(value: Any, field_name: str, *, allow_empty: bool = False) -> List[str]:
    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be a list of non-empty strings (never a raw shell string)")
    if not allow_empty and len(value) == 0:
        raise ValueError(f"{field_name} must be a non-empty list of strings")
    out: List[str] = []
    for idx, item in enumerate(value):
        if not isinstance(item, str) or not item or "\x00" in item:
            raise ValueError(f"{field_name}[{idx}] must be a non-empty string")
        out.append(item)
    return out


def validate_preserve_paths(value: Any, field_name: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be a list of safe relative paths")
    out: List[str] = []
    seen: Set[str] = set()
    for item in value:
        norm = normalize_safe_rel_path(item, allow_dot=False)
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def validate_str_dict(value: Any, field_name: str) -> Dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be an object mapping strings to strings")
    out: Dict[str, str] = {}
    for k, v in value.items():
        if not isinstance(k, str) or not k or "\x00" in k:
            raise ValueError(f"{field_name} key must be a non-empty string")
        if not isinstance(v, str) or "\x00" in v:
            raise ValueError(f"{field_name}[{k!r}] value must be a string")
        out[k] = v
    return out


def default_profile_mode(profile_name: str) -> str:
    upper = profile_name.upper()
    if upper in ("V2", "V3") or upper.startswith(("V2", "V3")):
        return "async"
    return "sync"


def resolve_executable(
    cmd0: str,
    *,
    cwd: Optional[Path] = None,
    path_env: Optional[str] = None,
) -> Optional[str]:
    if not cmd0:
        return None
    has_sep = (
        os.path.sep in cmd0
        or (os.path.altsep is not None and os.path.altsep in cmd0)
        or cmd0 in (".", "..")
        or cmd0.startswith(("./", "../", ".\\", "..\\"))
    )
    if has_sep:
        p = Path(cmd0)
        if not p.is_absolute():
            base = cwd if cwd is not None else Path.cwd()
            candidate = (base / p).resolve()
        else:
            candidate = p
        if candidate.is_file() and (os.name == "nt" or os.access(str(candidate), os.X_OK)):
            return str(candidate)
        if os.name == "nt":
            found = shutil.which(str(candidate), path=path_env)
            if found:
                return found
        return None
    return shutil.which(cmd0, path=path_env)


def prepare_argv(
    argv: Sequence[str],
    *,
    cwd: Optional[Path] = None,
    path_env: Optional[str] = None,
) -> List[str]:
    if not argv:
        raise VerifyError("Command argv is empty")
    resolved = resolve_executable(argv[0], cwd=cwd, path_env=path_env)
    if resolved is not None:
        return [resolved, *argv[1:]]
    return list(argv)


def load_and_validate_config(
    repo_root: Path,
) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """Load governance.verify.json. Returns (normalized_config, errors, unconfigured_profiles)."""
    cfg_path = repo_root / CONFIG_FILENAME
    errors: List[str] = []
    unconfigured: List[str] = []

    if not cfg_path.is_file():
        return {}, [f"Missing configuration file: {cfg_path}"], []

    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {}, [f"Invalid JSON in {cfg_path}: {exc}"], []

    if not isinstance(raw, dict):
        return {}, [f"{CONFIG_FILENAME} root must be a JSON object"], []

    schema_ver = raw.get("schemaVersion")
    if type(schema_ver) is not int or schema_ver != 1:
        errors.append(f"schemaVersion must be integer 1, got {schema_ver!r}")

    exec_raw = raw.get("executor")
    if exec_raw is None:
        exec_raw = {}
    if not isinstance(exec_raw, dict):
        errors.append("executor must be a JSON object")
        exec_raw = {}

    exec_type = exec_raw.get("type", "local-slot")
    if not isinstance(exec_type, str) or exec_type not in VALID_EXECUTORS:
        errors.append(f"executor.type must be one of {sorted(VALID_EXECUTORS)}, got {exec_type!r}")
        exec_type = "local-slot"

    exec_state_dir = exec_raw.get("stateDir")
    if exec_state_dir is not None and (not isinstance(exec_state_dir, str) or not exec_state_dir.strip()):
        errors.append("executor.stateDir must be a non-empty string when provided")
        exec_state_dir = None

    try:
        exec_preserve = validate_preserve_paths(
            exec_raw.get("preserveUntrackedPaths"), "executor.preserveUntrackedPaths"
        )
    except ValueError as exc:
        errors.append(str(exc))
        exec_preserve = []

    keep_snapshots = exec_raw.get("keepSnapshots", 20)
    if type(keep_snapshots) is not int or keep_snapshots < 1:
        errors.append("executor.keepSnapshots must be a positive integer")
        keep_snapshots = 20

    ci_raw = exec_raw.get("ci")
    ci_cfg: Dict[str, Any] = {}
    if exec_type == "ci-dispatch":
        if not isinstance(ci_raw, dict):
            errors.append("executor.ci must be configured when executor.type is 'ci-dispatch'")
        else:
            ci_cfg = _validate_ci_section(ci_raw, "executor.ci", errors, is_root=True)
    elif ci_raw is not None:
        if not isinstance(ci_raw, dict):
            errors.append("executor.ci must be a JSON object when provided")
        else:
            ci_cfg = _validate_ci_section(ci_raw, "executor.ci", errors, is_root=True)

    profiles_raw = raw.get("profiles")
    if not isinstance(profiles_raw, dict) or not profiles_raw:
        errors.append("profiles must be a non-empty JSON object")
        profiles_raw = {}

    profiles_norm: Dict[str, Dict[str, Any]] = {}
    for prof_name, prof_val in profiles_raw.items():
        if not isinstance(prof_name, str) or not PROFILE_NAME_RE.fullmatch(prof_name):
            errors.append(f"Invalid profile name: {prof_name!r}")
            continue
        if not isinstance(prof_val, dict):
            errors.append(f"profiles.{prof_name} must be a JSON object")
            continue

        configured = prof_val.get("configured", True)
        if not isinstance(configured, bool):
            errors.append(f"profiles.{prof_name}.configured must be a boolean")
            configured = False
        if not configured:
            unconfigured.append(prof_name)

        tier = prof_val.get("tier")
        if "tier" not in prof_val:
            match = re.match(r"^(V[123])(?:[._-]|$)", prof_name.upper())
            tier = match[1] if match else ("V1" if prof_name == "fast-check" else None)
        elif not isinstance(tier, str) or tier not in VALID_TIERS:
            errors.append(f"profiles.{prof_name}.tier must be V1, V2 or V3")
            tier = None

        mode = prof_val.get("mode")
        if mode is None:
            mode = default_profile_mode(tier or prof_name)
        elif not isinstance(mode, str) or mode not in VALID_MODES:
            errors.append(f"profiles.{prof_name}.mode must be 'sync' or 'async', got {mode!r}")
            mode = default_profile_mode(tier or prof_name)
        if tier == "V1" and mode != "sync":
            errors.append(f"profiles.{prof_name}: V1 requires sync mode")

        # Validate command strictly as list of non-empty strings (allow empty list ONLY for unconfigured template).
        cmd_raw = prof_val.get("command")
        if cmd_raw is None:
            if exec_type == "ci-dispatch" and mode == "async":
                cmd_list: List[str] = []
            elif not configured:
                cmd_list = []
            else:
                errors.append(f"profiles.{prof_name}.command is required")
                cmd_list = []
        else:
            try:
                allow_empty_cmd = (not configured) or (exec_type == "ci-dispatch" and mode == "async")
                cmd_list = validate_command_list(
                    cmd_raw, f"profiles.{prof_name}.command", allow_empty=allow_empty_cmd
                )
            except ValueError as exc:
                errors.append(str(exc))
                cmd_list = []

        cwd_raw = prof_val.get("cwd", ".")
        try:
            cwd_norm = normalize_safe_rel_path(cwd_raw, allow_dot=True)
            resolve_safe_cwd(repo_root, cwd_norm, must_exist=False)
        except (ValueError, VerifyError) as exc:
            errors.append(f"profiles.{prof_name}.cwd invalid: {exc}")
            cwd_norm = "."

        default_timeout = 60.0 if tier == "V1" else (300.0 if mode == "sync" else 1800.0)
        timeout_raw = prof_val.get("timeoutSeconds", default_timeout)
        if (
            isinstance(timeout_raw, bool)
            or not isinstance(timeout_raw, (int, float))
            or not 0 < timeout_raw <= sys.float_info.max
        ):
            errors.append(f"profiles.{prof_name}.timeoutSeconds must be a finite positive number")
            timeout_val = default_timeout
        else:
            timeout_val = float(timeout_raw)
        if tier == "V1" and timeout_val > 60:
            errors.append(f"profiles.{prof_name}: V1 timeoutSeconds must be at most 60")

        try:
            prof_env = validate_str_dict(prof_val.get("env"), f"profiles.{prof_name}.env")
        except ValueError as exc:
            errors.append(str(exc))
            prof_env = {}

        try:
            prof_preserve = validate_preserve_paths(
                prof_val.get("preserveUntrackedPaths"), f"profiles.{prof_name}.preserveUntrackedPaths"
            )
        except ValueError as exc:
            errors.append(str(exc))
            prof_preserve = []

        merged_preserve: List[str] = list(exec_preserve)
        for item in prof_preserve:
            if item not in merged_preserve:
                merged_preserve.append(item)

        prof_ci_raw = prof_val.get("ci")
        prof_ci: Dict[str, Any] = {}
        if prof_ci_raw is not None:
            if not isinstance(prof_ci_raw, dict):
                errors.append(f"profiles.{prof_name}.ci must be a JSON object")
            else:
                prof_ci = _validate_ci_section(
                    prof_ci_raw, f"profiles.{prof_name}.ci", errors, is_root=False
                )

        merged_ci = dict(ci_cfg)
        if prof_ci:
            merged_inputs = dict(ci_cfg.get("inputs", {}))
            merged_inputs.update(prof_ci.get("inputs", {}))
            merged_ci.update(prof_ci)
            if merged_inputs:
                merged_ci["inputs"] = merged_inputs

        if exec_type == "ci-dispatch" and mode == "async" and configured:
            provider = merged_ci.get("provider", "")
            if provider == "github-actions" and not merged_ci.get("workflow"):
                errors.append(
                    f"profiles.{prof_name} requires executor.ci.workflow or profiles.{prof_name}.ci.workflow for github-actions"
                )
            elif provider == "command":
                if not merged_ci.get("dispatchCommand"):
                    errors.append(f"profiles.{prof_name} requires dispatchCommand for command CI provider")
                if not merged_ci.get("pollCommand"):
                    errors.append(f"profiles.{prof_name} requires pollCommand for command CI provider")

        desc = prof_val.get("description", "")
        if not isinstance(desc, str):
            errors.append(f"profiles.{prof_name}.description must be a string")
            desc = ""

        profiles_norm[prof_name] = {
            "name": prof_name,
            "description": desc,
            "configured": configured,
            "tier": tier,
            "mode": mode,
            "command": cmd_list,
            "cwd": cwd_norm,
            "timeoutSeconds": timeout_val,
            "env": prof_env,
            "preserveUntrackedPaths": merged_preserve,
            "ci": merged_ci,
        }

    normalized = {
        "schemaVersion": 1,
        "executor": {
            "type": exec_type,
            "stateDir": exec_state_dir,
            "preserveUntrackedPaths": exec_preserve,
            "keepSnapshots": keep_snapshots,
            "ci": ci_cfg,
        },
        "profiles": profiles_norm,
    }
    return normalized, errors, unconfigured


def _validate_ci_section(
    raw: Dict[str, Any], prefix: str, errors: List[str], *, is_root: bool
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    provider = raw.get("provider")
    if is_root:
        if not isinstance(provider, str) or provider not in VALID_CI_PROVIDERS:
            errors.append(f"{prefix}.provider must be one of {sorted(VALID_CI_PROVIDERS)}, got {provider!r}")
            provider = ""
    elif provider is not None:
        if not isinstance(provider, str) or provider not in VALID_CI_PROVIDERS:
            errors.append(f"{prefix}.provider must be one of {sorted(VALID_CI_PROVIDERS)}, got {provider!r}")
            provider = ""
    if provider:
        out["provider"] = provider

    if "cliBinary" in raw:
        val = raw["cliBinary"]
        if not isinstance(val, str) or not val.strip() or "\x00" in val:
            errors.append(f"{prefix}.cliBinary must be a non-empty string")
        else:
            out["cliBinary"] = val.strip()
    elif is_root and provider == "github-actions":
        out["cliBinary"] = "gh"

    if "workflow" in raw:
        val = raw["workflow"]
        if not isinstance(val, str) or not val.strip() or "\x00" in val:
            errors.append(f"{prefix}.workflow must be a non-empty string")
        else:
            out["workflow"] = val.strip()

    if "requireCleanPushed" in raw:
        val = raw["requireCleanPushed"]
        if not isinstance(val, bool):
            errors.append(f"{prefix}.requireCleanPushed must be a boolean")
        else:
            out["requireCleanPushed"] = val
    elif is_root:
        out["requireCleanPushed"] = (provider == "github-actions")

    if "pushSnapshot" in raw:
        val = raw["pushSnapshot"]
        if not isinstance(val, bool):
            errors.append(f"{prefix}.pushSnapshot must be a boolean")
        else:
            out["pushSnapshot"] = val
    elif is_root:
        out["pushSnapshot"] = False

    if "remote" in raw:
        val = raw["remote"]
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{prefix}.remote must be a non-empty string")
        else:
            out["remote"] = val.strip()
    elif is_root:
        out["remote"] = "origin"

    if "targetRef" in raw:
        val = raw["targetRef"]
        if not isinstance(val, str) or "\x00" in val:
            errors.append(f"{prefix}.targetRef must be a string")
        elif val.strip():
            out["targetRef"] = val.strip()

    if "inputs" in raw:
        try:
            out["inputs"] = validate_str_dict(raw["inputs"], f"{prefix}.inputs")
        except ValueError as exc:
            errors.append(str(exc))

    for cmd_field in ("dispatchCommand", "pollCommand", "cancelCommand", "logsCommand"):
        if cmd_field in raw:
            try:
                out[cmd_field] = validate_command_list(raw[cmd_field], f"{prefix}.{cmd_field}")
            except ValueError as exc:
                errors.append(str(exc))

    return out


def resolve_state_dir(
    config: Optional[Dict[str, Any]] = None,
    repo: Optional[RepoIdentity] = None,
) -> Path:
    env_override = os.environ.get(STATE_DIR_ENV, "").strip()
    cfg_dir = None
    if config:
        cfg_dir = (config.get("executor") or {}).get("stateDir")

    if env_override:
        raw_path = Path(os.path.expanduser(env_override))
    elif isinstance(cfg_dir, str) and cfg_dir.strip():
        expanded = Path(os.path.expanduser(cfg_dir.strip()))
        if not expanded.is_absolute() and repo is not None:
            raw_path = repo.repo_root / expanded
        else:
            raw_path = expanded
    else:
        raw_path = DEFAULT_STATE_DIR

    state_dir = norm_real_path(raw_path)
    if repo is not None:
        validate_state_dir_outside_repo(state_dir, repo)
    return state_dir


def validate_state_dir_outside_repo(state_dir: Path, repo: RepoIdentity) -> None:
    forbidden: List[Tuple[str, Path]] = [
        ("target worktree", repo.repo_root),
        ("git common dir", repo.git_common_dir),
    ]
    if repo.git_common_dir.name == ".git":
        forbidden.append(("main repository worktree", repo.git_common_dir.parent))
    for label, root in forbidden:
        if is_inside(state_dir, root):
            raise VerifyError(
                f"State directory {state_dir} must NOT be located inside {label} ({root}); "
                f"set {STATE_DIR_ENV} or executor.stateDir to a path outside the repository."
            )


class KernelLock:
    """Cross-platform non-blocking kernel file lock (fcntl.flock on POSIX, msvcrt.locking on Windows)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: Optional[int] = None

    def try_acquire(self) -> bool:
        if self._fd is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        fd = os.open(str(self.path), flags, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(fd).st_size == 0:
                    os.lseek(fd, 0, os.SEEK_SET)
                    try:
                        os.write(fd, b"0")
                    except OSError:
                        pass
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        os.close(fd)
                        return False
                    raise
            else:
                import fcntl

                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    os.close(fd)
                    return False
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EAGAIN):
                        os.close(fd)
                        return False
                    raise
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is None:
            return
        fd = self._fd
        self._fd = None
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    def probe_free(self) -> bool:
        if self.try_acquire():
            self.release()
            return True
        return False


def worker_lock_path(state_dir: Path, repo_id: str) -> Path:
    return state_dir / "locks" / f"{repo_id}.worker.lock"


def sync_lock_path(git_common_dir: Path, worktree_id: str) -> Path:
    # 不同窗口可使用不同的状态目录，但必须共用同一把工作树锁。
    return git_common_dir / "gov-verify-locks" / f"{worktree_id}.sync.lock"


def dispatch_lock_path(state_dir: Path, idem_key: str) -> Path:
    return state_dir / "locks" / f"{idem_key}.dispatch.lock"


def acquire_with_timeout(lock: "KernelLock", timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not lock.try_acquire():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


class TerminationGuard:
    """同步构建期间把 SIGTERM / SIGHUP 转成 SystemExit，让 finally 先结束子进程树、再释放锁。

    默认处理会直接结束本进程：独立会话里的构建继续占用工作树，锁却已随进程释放。
    收到信号后忽略后续同类信号，清理不会被再次打断；启动子进程期间收到的信号推迟到拿到进程句柄后处理。
    已被忽略的信号（如 nohup 下的 SIGHUP）保持忽略。SIGKILL 无法拦截；非主线程无法设置处理器时不生效。
    """

    def __init__(self) -> None:
        self._previous: List[Tuple[int, Any]] = []
        self._spawning = False
        self._pending: Optional[int] = None

    def __enter__(self) -> "TerminationGuard":
        if os.name != "nt":
            for signum in (signal.SIGTERM, signal.SIGHUP):
                if signal.getsignal(signum) is signal.SIG_IGN:
                    continue
                try:
                    self._previous.append((signum, signal.signal(signum, self._handle)))
                except ValueError:
                    break
        return self

    def __exit__(self, *_exc: Any) -> None:
        for signum, handler in self._previous:
            signal.signal(signum, handler if handler is not None else signal.SIG_DFL)
        self._previous = []

    def _handle(self, signum: int, _frame: Any) -> None:
        for handled, _ in self._previous:
            signal.signal(handled, signal.SIG_IGN)
        if self._spawning:
            self._pending = signum
            return
        raise SystemExit(128 + signum)

    @contextlib.contextmanager
    def spawning(self) -> Iterator[None]:
        self._spawning = True
        try:
            yield
        finally:
            self._spawning = False
            if self._pending is not None:
                raise SystemExit(128 + self._pending)


def slot_dir_path(state_dir: Path, repo_id: str, generation: int = 1) -> Path:
    return state_dir / "slots" / repo_id / f"slot-{generation}"


def log_file_path(state_dir: Path, job_id: str) -> Path:
    return state_dir / "logs" / f"{job_id}.log"


def db_file_path(state_dir: Path) -> Path:
    return state_dir / "verify.db"


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS repo_slots (
    repo_id TEXT PRIMARY KEY,
    generation INTEGER NOT NULL CHECK (generation >= 1)
);

CREATE TABLE IF NOT EXISTS queue_jobs (
    job_id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    worktree_id TEXT NOT NULL,
    repo_root TEXT NOT NULL,
    git_common_dir TEXT NOT NULL,
    profile TEXT NOT NULL,
    mode TEXT NOT NULL,
    executor TEXT NOT NULL,
    state TEXT NOT NULL,
    durable INTEGER NOT NULL DEFAULT 1,
    evidence_trust TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    tree_hash TEXT NOT NULL DEFAULT '',
    snapshot_commit TEXT NOT NULL DEFAULT '',
    snapshot_ref TEXT NOT NULL DEFAULT '',
    command_json TEXT NOT NULL DEFAULT '[]',
    cwd TEXT NOT NULL DEFAULT '.',
    env_json TEXT NOT NULL DEFAULT '{}',
    timeout_seconds REAL NOT NULL DEFAULT 300.0,
    preserve_untracked_json TEXT NOT NULL DEFAULT '[]',
    keep_snapshots INTEGER NOT NULL DEFAULT 20,
    log_path TEXT NOT NULL DEFAULT '',
    exit_code INTEGER,
    error_summary TEXT NOT NULL DEFAULT '',
    dirty_tracked_after_build INTEGER NOT NULL DEFAULT 0,
    worker_pid INTEGER,
    child_pid INTEGER,
    child_pgid INTEGER,
    ci_provider TEXT NOT NULL DEFAULT '',
    ci_config_json TEXT NOT NULL DEFAULT '{}',
    remote_run_id TEXT NOT NULL DEFAULT '',
    remote_url TEXT NOT NULL DEFAULT '',
    commit_sha TEXT NOT NULL DEFAULT '',
    dispatched_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_queue_jobs_idempotency
    ON queue_jobs (idempotency_key, state);

CREATE INDEX IF NOT EXISTS idx_queue_jobs_repo_state
    ON queue_jobs (repo_id, state, created_at);

CREATE INDEX IF NOT EXISTS idx_queue_jobs_latest_wins
    ON queue_jobs (repo_id, worktree_id, profile, state);
"""


def open_db(state_dir: Path) -> sqlite3.Connection:
    state_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file_path(state_dir)), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    # 多个进程同时首次建库：另一连接持有写事务时，切换 WAL 会直接返回 locked（不走 busy 等待），与建表一并退避重试。
    for attempt in range(8):
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(SCHEMA_SQL)
            break
        except sqlite3.OperationalError as exc:
            if ("locked" in str(exc).lower() or "busy" in str(exc).lower()) and attempt < 7:
                time.sleep(0.02 * (attempt + 1) + random.uniform(0.0, 0.02))
                continue
            raise
    return conn


def run_immediate_tx(conn: sqlite3.Connection, fn: Callable[[sqlite3.Cursor], T]) -> T:
    for attempt in range(15):
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.cursor()
                result = fn(cur)
                conn.execute("COMMIT")
                return result
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt < 14:
                time.sleep(0.02 * (attempt + 1) + random.uniform(0.0, 0.03))
                continue
            raise
    raise VerifyError("SQLite transaction failed after retries due to lock contention")


def row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def fetch_job(conn: sqlite3.Connection, job_id: str) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM queue_jobs WHERE job_id = ?", (job_id,)).fetchone()
    return row_to_dict(row) if row is not None else None


def stored_ci_config(row: Dict[str, Any]) -> Dict[str, Any]:
    try:
        data = json.loads(row["ci_config_json"] or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def checked_ci_evidence(row: Dict[str, Any]) -> Dict[str, Any]:
    if row["ci_provider"] != "github-actions":
        return row
    if row["evidence_trust"] == "remote_ci_unverified":
        return {**row, "remote_run_id": "", "remote_url": ""}
    repository = stored_ci_config(row).get("boundRepository")
    if (
        isinstance(repository, str)
        and row["commit_sha"]
        and github_run_ref(row["remote_url"]) == (repository.lower(), row["remote_run_id"])
    ):
        return row
    return {
        **row,
        "state": "interrupted",
        "evidence_trust": "remote_ci_unverified",
        "exit_code": 1,
        "remote_run_id": "",
        "remote_url": "",
        "error_summary": "Legacy GitHub run binding is unverified. Submit a new job.",
    }


def public_job_payload(row: Dict[str, Any], *, deduplicated: Optional[bool] = None) -> Dict[str, Any]:
    row = checked_ci_evidence(row)
    payload: Dict[str, Any] = {
        "job_id": row["job_id"],
        "repo_id": row["repo_id"],
        "worktree_id": row["worktree_id"],
        "profile": row["profile"],
        "mode": row["mode"],
        "executor": row["executor"],
        "state": row["state"],
        "durable": bool(row["durable"]),
        "evidence_trust": row["evidence_trust"],
        "deduplicated": bool(deduplicated) if deduplicated is not None else False,
        "tree_hash": row["tree_hash"],
        "snapshot_ref": row["snapshot_ref"],
        "log_path": row["log_path"],
        "exit_code": row["exit_code"],
        "dirty_tracked_after_build": bool(row["dirty_tracked_after_build"]),
        "error_summary": row["error_summary"],
        "remote_run_id": row["remote_run_id"],
        "remote_url": row["remote_url"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
    return payload


def new_job_id() -> str:
    return f"job-{time.strftime('%Y%m%d%H%M%S', time.gmtime())}-{uuid.uuid4().hex[:8]}"


def make_idempotency_key(
    repo_id: str, worktree_id: str, tree_hash: str, profile: str, executor_type: str
) -> str:
    return sha256_hex(f"{repo_id}|{worktree_id}|{tree_hash}|{profile}|{executor_type}")


def snapshot_tree_non_invasive(repo_root: Path, hooks_dir: Path) -> Tuple[str, Optional[str]]:
    """Compute working tree git tree hash non-invasively without touching real HEAD/index/files."""
    head_proc = run_git(["rev-parse", "--verify", "-q", "HEAD"], cwd=repo_root, hooks_dir=hooks_dir, check=False)
    head_commit = head_proc.stdout.strip() if head_proc.returncode == 0 else None

    with tempfile.TemporaryDirectory(prefix="gov-verify-idx-") as tmp_dir:
        # IMPORTANT: Do NOT pre-create the index file; Git treats a 0-byte index file as corrupt.
        index_file = str(Path(tmp_dir) / "index")
        idx_env = {"GIT_INDEX_FILE": index_file}
        # 真实索引决定跟踪范围和文件模式。仅传递条目，避免 assume-unchanged 等标记掩盖工作区修改。
        entries = run_git(["ls-files", "--stage", "-z"], cwd=repo_root, hooks_dir=hooks_dir, binary=True)
        run_git(
            ["update-index", "-z", "--index-info"],
            cwd=repo_root,
            hooks_dir=hooks_dir,
            env_extra=idx_env,
            input_data=entries.stdout,
            binary=True,
        )
        run_git(["add", "-A"], cwd=repo_root, hooks_dir=hooks_dir, env_extra=idx_env)
        tree_proc = run_git(["write-tree"], cwd=repo_root, hooks_dir=hooks_dir, env_extra=idx_env)
        tree_hash = tree_proc.stdout.strip()
        if not tree_hash:
            raise VerifyError("git write-tree returned empty tree hash")
    return tree_hash, head_commit


def commit_and_pin_tree(
    repo_root: Path,
    tree_hash: str,
    head_commit: Optional[str],
    job_id: str,
    hooks_dir: Path,
) -> Tuple[str, str]:
    """Create a commit object from tree_hash and pin refs/verification/snapshots/<job_id>."""
    commit_args = ["-c", "commit.gpgsign=false", "commit-tree", tree_hash]
    if head_commit:
        commit_args.extend(["-p", head_commit])
    commit_args.extend(["-m", "verify snapshot"])
    commit_env = {
        "GIT_AUTHOR_NAME": "Verification Snapshot",
        "GIT_AUTHOR_EMAIL": "verify@local.invalid",
        "GIT_COMMITTER_NAME": "Verification Snapshot",
        "GIT_COMMITTER_EMAIL": "verify@local.invalid",
    }
    commit_proc = run_git(commit_args, cwd=repo_root, hooks_dir=hooks_dir, env_extra=commit_env)
    commit_hash = commit_proc.stdout.strip()
    snapshot_ref = f"refs/verification/snapshots/{job_id}"
    run_git(["update-ref", snapshot_ref, commit_hash], cwd=repo_root, hooks_dir=hooks_dir)
    return commit_hash, snapshot_ref


def create_pinned_snapshot(
    repo_root: Path, job_id: str, hooks_dir: Path
) -> Tuple[str, str, str]:
    """Create and pin refs/verification/snapshots/<job_id> non-invasively.

    Returns (tree_hash, commit_hash, snapshot_ref).
    """
    tree_hash, head_commit = snapshot_tree_non_invasive(repo_root, hooks_dir)
    commit_hash, snapshot_ref = commit_and_pin_tree(
        repo_root, tree_hash, head_commit, job_id, hooks_dir
    )
    return tree_hash, commit_hash, snapshot_ref


def delete_snapshot_ref(git_common_dir: Path, snapshot_ref: str, hooks_dir: Path) -> None:
    if not snapshot_ref or not snapshot_ref.startswith("refs/verification/snapshots/"):
        return
    if not git_common_dir.exists():
        return
    run_git(
        ["--git-dir", str(git_common_dir), "update-ref", "-d", snapshot_ref],
        cwd=hooks_dir.parent,
        hooks_dir=hooks_dir,
        check=False,
    )


def terminate_process_tree(pid: Optional[int], pgid: Optional[int] = None) -> None:
    if pid is None or pid <= 0:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return

    target_pgid = pgid if (pgid is not None and pgid > 0) else pid
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(target_pgid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            try:
                os.kill(pid, sig)
            except OSError:
                return
        except OSError:
            return
        if sig == signal.SIGTERM:
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                if not is_process_alive(pid):
                    return
                time.sleep(0.05)


def is_process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return f'"{pid}"' in (proc.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def extract_error_lines(lines: Sequence[str], *, fallback_tail: bool = False) -> List[str]:
    matched: List[str] = []
    seen: Set[str] = set()
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if ERROR_LINE_RE.search(stripped):
            if stripped not in seen:
                seen.add(stripped)
                matched.append(stripped)
    if matched:
        return matched[-20:]
    if fallback_tail:
        non_empty = [line.strip() for line in lines if line.strip()]
        return non_empty[-5:]
    return []


def read_log_tail(log_path: Path, tail: int, *, job_failed: bool = False) -> Tuple[List[str], List[str]]:
    if not log_path.is_file():
        return [], []
    text = log_path.read_text(encoding="utf-8", errors="replace")
    all_lines = text.splitlines()
    tail_lines = all_lines[-tail:] if tail > 0 else []
    error_lines = extract_error_lines(all_lines, fallback_tail=job_failed)
    return tail_lines, error_lines


def summarize_log_error(log_path: Path, default_msg: str) -> str:
    _, err_lines = read_log_tail(log_path, 120, job_failed=True)
    if not err_lines:
        return default_msg
    summary = " | ".join(err_lines[-3:])
    return summary[:500]


def resolve_slot_git_dir(slot_dir: Path) -> Optional[Path]:
    dot_git = slot_dir / ".git"
    if not dot_git.exists():
        return None
    if dot_git.is_dir():
        return dot_git
    try:
        content = dot_git.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if content.startswith("gitdir:"):
        raw = content[len("gitdir:"):].strip()
        cand = Path(raw)
        if not cand.is_absolute():
            cand = slot_dir / cand
        return norm_real_path(cand)
    return None


def clean_stale_slot_locks(slot_dir: Path) -> None:
    git_dir = resolve_slot_git_dir(slot_dir)
    if git_dir is None or not git_dir.is_dir():
        return
    for lock_name in ("index.lock", "HEAD.lock", "shallow.lock"):
        lock_file = git_dir / lock_name
        if lock_file.exists():
            try:
                lock_file.unlink()
            except OSError:
                pass


def retire_slot(cur: sqlite3.Cursor, repo_id: str) -> None:
    # Leave the old path intact. A surviving process can still use absolute paths into it.
    cur.execute(
        """INSERT INTO repo_slots (repo_id, generation) VALUES (?, 2)
           ON CONFLICT(repo_id) DO UPDATE SET generation = generation + 1""",
        (repo_id,),
    )


def sweep_orphaned_running_jobs(conn: sqlite3.Connection, repo_id: str) -> int:
    """Must ONLY be called while holding worker.lock for repo_id."""
    now = utc_now_iso()

    def _tx(cur: sqlite3.Cursor) -> int:
        cur.execute(
            """
            UPDATE queue_jobs
               SET state = 'interrupted',
                   error_summary = CASE
                       WHEN error_summary = '' THEN 'worker exited unexpectedly. Previous build slot retired.'
                       ELSE error_summary
                   END,
                   child_pid = NULL,
                   child_pgid = NULL,
                   finished_at = CASE WHEN finished_at = '' THEN ? ELSE finished_at END,
                   updated_at = ?
             WHERE repo_id = ?
               AND executor = 'local-slot'
               AND state = 'running'
            """,
            (now, now, repo_id),
        )
        affected = cur.rowcount
        if affected:
            # Rotate even if no PID was recorded: the worker may have exited immediately after launch.
            retire_slot(cur, repo_id)
        return affected

    return run_immediate_tx(conn, _tx)


def has_queued_local_jobs(conn: sqlite3.Connection, repo_id: str) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM queue_jobs
         WHERE repo_id = ? AND executor = 'local-slot' AND state = 'queued'
         LIMIT 1
        """,
        (repo_id,),
    ).fetchone()
    return row is not None


def spawn_worker(
    state_dir: Path, repo_id: str, repo_root: Path, git_common_dir: Path
) -> None:
    script_path = Path(__file__).resolve()
    cmd = [
        sys.executable,
        str(script_path),
        "_worker",
        "--state-dir",
        str(state_dir),
        "--repo-id",
        repo_id,
        "--repo-root",
        str(repo_root),
        "--git-common-dir",
        str(git_common_dir),
    ]
    env = sanitized_env({"PYTHONDONTWRITEBYTECODE": "1"})
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": env,
    }
    if os.name == "nt":
        creationflags = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        popen_kwargs["creationflags"] = creationflags
    else:
        popen_kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **popen_kwargs)


def prepare_sticky_slot(
    slot_dir: Path,
    git_common_dir: Path,
    snapshot_commit: str,
    preserve_untracked: Sequence[str],
    hooks_dir: Path,
) -> Path:
    slot_dir.parent.mkdir(parents=True, exist_ok=True)

    valid_worktree = False
    if slot_dir.is_dir() and (slot_dir / ".git").exists():
        check_wt = run_git(
            ["rev-parse", "--is-inside-work-tree"],
            cwd=slot_dir,
            hooks_dir=hooks_dir,
            check=False,
        )
        if check_wt.returncode == 0 and check_wt.stdout.strip() == "true":
            common_check = run_git(
                ["rev-parse", "--git-common-dir"],
                cwd=slot_dir,
                hooks_dir=hooks_dir,
                check=False,
            )
            if common_check.returncode == 0:
                raw_c = common_check.stdout.strip()
                c_path = Path(raw_c) if Path(raw_c).is_absolute() else (slot_dir / raw_c)
                if norm_cmp_path(c_path) == norm_cmp_path(git_common_dir):
                    valid_worktree = True

    if not valid_worktree:
        if slot_dir.exists() or slot_dir.is_symlink():
            remove_tree(slot_dir)
        # 不跑 `git worktree prune`：它会清掉用户自己暂时不可达的 worktree（如外置盘未挂载）。
        # `worktree add --force` 已能接管本槽残留的失效登记。
        run_git(
            [
                "--git-dir",
                str(git_common_dir),
                "worktree",
                "add",
                "--force",
                "--detach",
                str(slot_dir),
                snapshot_commit,
            ],
            cwd=slot_dir.parent,
            hooks_dir=hooks_dir,
        )
        return slot_dir

    clean_stale_slot_locks(slot_dir)
    checkout_proc = run_git(
        ["checkout", "--detach", "--force", snapshot_commit],
        cwd=slot_dir,
        hooks_dir=hooks_dir,
        check=False,
    )
    if checkout_proc.returncode != 0:
        # Attempt clean of non-preserved untracked files and retry once.
        _run_slot_clean(slot_dir, preserve_untracked, hooks_dir)
        checkout_retry = run_git(
            ["checkout", "--detach", "--force", snapshot_commit],
            cwd=slot_dir,
            hooks_dir=hooks_dir,
            check=False,
        )
        if checkout_retry.returncode != 0:
            # Last resort: rebuild the current slot cleanly.
            remove_tree(slot_dir)
            run_git(
                [
                    "--git-dir",
                    str(git_common_dir),
                    "worktree",
                    "add",
                    "--force",
                    "--detach",
                    str(slot_dir),
                    snapshot_commit,
                ],
                cwd=slot_dir.parent,
                hooks_dir=hooks_dir,
            )
            return slot_dir

    _run_slot_clean(slot_dir, preserve_untracked, hooks_dir)
    return slot_dir


def _run_slot_clean(slot_dir: Path, preserve_untracked: Sequence[str], hooks_dir: Path) -> None:
    clean_args: List[str] = ["clean", "-fd"]
    for item in preserve_untracked:
        norm = normalize_safe_rel_path(item, allow_dot=False)
        clean_args.extend(["-e", f"/{norm}"])
    run_git(clean_args, cwd=slot_dir, hooks_dir=hooks_dir)


def prune_old_snapshots(
    conn: sqlite3.Connection, state_dir: Path, repo_id: str, keep_snapshots: int
) -> None:
    hooks_dir = ensure_empty_hooks_dir(state_dir)
    rows = conn.execute(
        """
        SELECT snapshot_ref, state, git_common_dir
          FROM queue_jobs
         WHERE repo_id = ? AND snapshot_ref LIKE 'refs/verification/snapshots/%'
         ORDER BY rowid DESC
        """,
        (repo_id,),
    ).fetchall()
    if not rows:
        return
    git_common_dir = Path(rows[0]["git_common_dir"])
    if not git_common_dir.exists():
        return

    active_refs: Set[str] = set()
    completed_refs: List[str] = []
    seen_completed: Set[str] = set()
    for r in rows:
        ref = r["snapshot_ref"]
        if r["state"] in ACTIVE_STATES:
            active_refs.add(ref)
        elif ref not in seen_completed:
            seen_completed.add(ref)
            completed_refs.append(ref)

    keep_limit = max(1, keep_snapshots)
    keep_set = active_refs | set(completed_refs[:keep_limit])
    known_prunable = set(completed_refs[keep_limit:]) - keep_set

    list_proc = run_git(
        [
            "--git-dir",
            str(git_common_dir),
            "for-each-ref",
            "--format=%(refname)\t%(committerdate:unix)",
            "refs/verification/snapshots/",
        ],
        cwd=hooks_dir.parent,
        hooks_dir=hooks_dir,
        check=False,
    )
    if list_proc.returncode != 0 or not (list_proc.stdout or "").strip():
        return

    now_unix = int(time.time())
    to_delete: List[str] = []
    for line in list_proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 1)
        ref = parts[0].strip()
        if not ref.startswith("refs/verification/snapshots/") or ref in keep_set:
            continue
        if ref in known_prunable:
            to_delete.append(ref)
            continue
        # Untracked orphan snapshot ref: only prune if older than 60s to avoid racing an in-flight submit.
        try:
            commit_ts = int(parts[1].strip()) if len(parts) > 1 and parts[1].strip() else 0
        except ValueError:
            commit_ts = 0
        if commit_ts > 0 and (now_unix - commit_ts) > 60:
            to_delete.append(ref)

    if not to_delete:
        return
    stdin_payload = "".join(f"delete {ref}\n" for ref in sorted(to_delete))
    run_git(
        ["--git-dir", str(git_common_dir), "update-ref", "--stdin"],
        cwd=hooks_dir.parent,
        hooks_dir=hooks_dir,
        input_data=stdin_payload,
        check=False,
    )


def substitute_tokens(argv: Sequence[str], tokens: Dict[str, str]) -> List[str]:
    if not tokens:
        return list(argv)
    pattern = re.compile("|".join(re.escape(k) for k in tokens.keys()))
    return [pattern.sub(lambda m: tokens[m.group(0)], arg) for arg in argv]


@dataclasses.dataclass
class JobContext:
    repo: RepoIdentity
    state_dir: Path
    config: Dict[str, Any]
    profile: Dict[str, Any]
    mode: str
    conn: sqlite3.Connection


class BaseExecutor:
    executor_type: str = ""
    evidence_trust: str = ""

    def __init__(self, state_dir: Path, conn: sqlite3.Connection) -> None:
        self.state_dir = state_dir
        self.conn = conn

    def dispatch(self, job_ctx: JobContext) -> Tuple[Dict[str, Any], bool]:
        raise NotImplementedError

    def poll(self, job_row: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def cancel(self, job_row: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        raise NotImplementedError

    def fetch_logs(self, job_row: Dict[str, Any], tail: int = 120) -> Dict[str, Any]:
        raise NotImplementedError


class SyncExecutor(BaseExecutor):
    executor_type = "sync"
    evidence_trust = "local_dev"

    def dispatch(self, job_ctx: JobContext) -> Tuple[Dict[str, Any], bool]:
        # 同步验证直接在真实工作树里运行：同一工作树串行，取不到锁标 deferred，不排队重试。
        lock = KernelLock(sync_lock_path(job_ctx.repo.git_common_dir, job_ctx.repo.worktree_id))
        if not lock.try_acquire():
            raise VerifyError(
                "Another synchronous verification is running in this worktree; this run is deferred "
                "(not executed, not passed). Submit again after it finishes.",
                exit_code=DEFERRED_EXIT_CODE,
                details={"state": "deferred"},
            )
        try:
            return self._dispatch_locked(job_ctx)
        finally:
            lock.release()

    def _dispatch_locked(self, job_ctx: JobContext) -> Tuple[Dict[str, Any], bool]:
        job_id = new_job_id()
        log_path = log_file_path(self.state_dir, job_id)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        run_cwd = resolve_safe_cwd(job_ctx.repo.repo_root, job_ctx.profile["cwd"], must_exist=True)
        run_env = sanitized_env(job_ctx.profile["env"])
        argv = prepare_argv(job_ctx.profile["command"], cwd=run_cwd, path_env=run_env.get("PATH"))
        timeout_sec = float(job_ctx.profile["timeoutSeconds"])

        created_at = utc_now_iso()
        started_at = created_at
        popen_kwargs: Dict[str, Any] = {
            "cwd": str(run_cwd),
            "env": run_env,
            "stdin": subprocess.DEVNULL,
            "stderr": subprocess.STDOUT,
            "close_fds": True,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True

        timed_out = False
        exit_code: Optional[int] = None
        launch_error = ""
        proc: Optional[subprocess.Popen] = None

        with open(log_path, "wb") as log_fh, TerminationGuard() as guard:
            try:
                with guard.spawning():
                    proc = subprocess.Popen(argv, stdout=log_fh, **popen_kwargs)
                # With start_new_session=True (setsid), pgid == proc.pid on POSIX without racing fast exit.
                pgid = proc.pid
                try:
                    exit_code = proc.wait(timeout=timeout_sec)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    terminate_process_tree(proc.pid, pgid)
                    try:
                        exit_code = proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        exit_code = None
            except OSError as exc:
                launch_error = f"Failed to start command {argv[0]!r}: {exc}"
                log_fh.write((launch_error + "\n").encode("utf-8", errors="replace"))
                exit_code = 127
            finally:
                if proc is not None and proc.poll() is None:
                    terminate_process_tree(proc.pid, proc.pid)
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        pass

        finished_at = utc_now_iso()
        if timed_out:
            state = "timeout"
            error_summary = f"command timed out after {timeout_sec:g}s"
        elif launch_error:
            state = "failed"
            error_summary = launch_error
        elif exit_code == 0:
            state = "passed"
            error_summary = ""
        else:
            state = "failed"
            error_summary = summarize_log_error(log_path, f"command exited with code {exit_code}")

        idem_key = make_idempotency_key(
            job_ctx.repo.repo_id, job_ctx.repo.worktree_id, job_id, job_ctx.profile["name"], self.executor_type
        )

        def _insert(cur: sqlite3.Cursor) -> None:
            cur.execute(
                """
                INSERT INTO queue_jobs (
                    job_id, repo_id, worktree_id, repo_root, git_common_dir,
                    profile, mode, executor, state, durable, evidence_trust,
                    idempotency_key, tree_hash, snapshot_commit, snapshot_ref,
                    command_json, cwd, env_json, timeout_seconds,
                    preserve_untracked_json, keep_snapshots, log_path,
                    exit_code, error_summary, dirty_tracked_after_build,
                    created_at, started_at, finished_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, '', '', '', ?, ?, ?, ?, '[]', 20, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    job_ctx.repo.repo_id,
                    job_ctx.repo.worktree_id,
                    str(job_ctx.repo.repo_root),
                    str(job_ctx.repo.git_common_dir),
                    job_ctx.profile["name"],
                    "sync",
                    self.executor_type,
                    state,
                    self.evidence_trust,
                    idem_key,
                    json.dumps(job_ctx.profile["command"], ensure_ascii=False),
                    job_ctx.profile["cwd"],
                    json.dumps(job_ctx.profile["env"], ensure_ascii=False),
                    timeout_sec,
                    str(log_path),
                    exit_code,
                    error_summary,
                    created_at,
                    started_at,
                    finished_at,
                    finished_at,
                ),
            )

        run_immediate_tx(self.conn, _insert)
        row = fetch_job(self.conn, job_id)
        assert row is not None
        return row, False

    def poll(self, job_row: Dict[str, Any]) -> Dict[str, Any]:
        return job_row

    def cancel(self, job_row: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        raise VerifyError(f"Job {job_row['job_id']} is already in terminal state '{job_row['state']}'")

    def fetch_logs(self, job_row: Dict[str, Any], tail: int = 120) -> Dict[str, Any]:
        log_path = Path(job_row["log_path"]) if job_row["log_path"] else log_file_path(self.state_dir, job_row["job_id"])
        lines, err_lines = read_log_tail(log_path, tail, job_failed=(job_row["state"] != "passed"))
        return {
            "job_id": job_row["job_id"],
            "state": job_row["state"],
            "executor": job_row["executor"],
            "log_path": str(log_path),
            "remote_url": job_row["remote_url"],
            "tail": tail,
            "lines": lines,
            "error_summary_lines": err_lines,
        }


class LocalStickySlotExecutor(BaseExecutor):
    executor_type = "local-slot"
    evidence_trust = "local_dev"

    def dispatch(self, job_ctx: JobContext) -> Tuple[Dict[str, Any], bool]:
        hooks_dir = ensure_empty_hooks_dir(self.state_dir)
        # Validate cwd exists in the source repo before queueing.
        resolve_safe_cwd(job_ctx.repo.repo_root, job_ctx.profile["cwd"], must_exist=True)

        candidate_job_id = new_job_id()
        tree_hash, commit_hash, snapshot_ref = create_pinned_snapshot(
            job_ctx.repo.repo_root, candidate_job_id, hooks_dir
        )
        idem_key = make_idempotency_key(
            job_ctx.repo.repo_id,
            job_ctx.repo.worktree_id,
            tree_hash,
            job_ctx.profile["name"],
            self.executor_type,
        )
        now = utc_now_iso()
        log_path = log_file_path(self.state_dir, candidate_job_id)
        keep_snapshots = int((job_ctx.config.get("executor") or {}).get("keepSnapshots", 20))

        # Recover orphaned jobs before checking for an active duplicate.
        pre_lock = KernelLock(worker_lock_path(self.state_dir, job_ctx.repo.repo_id))
        if pre_lock.try_acquire():
            try:
                sweep_orphaned_running_jobs(self.conn, job_ctx.repo.repo_id)
            finally:
                pre_lock.release()

        def _enqueue_tx(cur: sqlite3.Cursor) -> Tuple[str, bool]:
            existing = cur.execute(
                """
                SELECT job_id FROM queue_jobs
                 WHERE idempotency_key = ?
                   AND state IN ('queued', 'running')
                 ORDER BY rowid DESC
                 LIMIT 1
                """,
                (idem_key,),
            ).fetchone()
            chosen_id = str(existing["job_id"]) if existing is not None else candidate_job_id

            # Latest-wins: supersede older queued (NEVER running!) jobs of same (repo, worktree, profile).
            cur.execute(
                """
                UPDATE queue_jobs
                   SET state = 'superseded',
                       error_summary = ?,
                       finished_at = ?,
                       updated_at = ?
                 WHERE repo_id = ?
                   AND worktree_id = ?
                   AND profile = ?
                   AND executor = 'local-slot'
                   AND state = 'queued'
                   AND job_id != ?
                """,
                (
                    f"superseded by {chosen_id}",
                    now,
                    now,
                    job_ctx.repo.repo_id,
                    job_ctx.repo.worktree_id,
                    job_ctx.profile["name"],
                    chosen_id,
                ),
            )
            if existing is not None:
                return chosen_id, True

            cur.execute(
                """
                INSERT INTO queue_jobs (
                    job_id, repo_id, worktree_id, repo_root, git_common_dir,
                    profile, mode, executor, state, durable, evidence_trust,
                    idempotency_key, tree_hash, snapshot_commit, snapshot_ref,
                    command_json, cwd, env_json, timeout_seconds,
                    preserve_untracked_json, keep_snapshots, log_path,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'async', 'local-slot', 'queued', 1, 'local_dev',
                          ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate_job_id,
                    job_ctx.repo.repo_id,
                    job_ctx.repo.worktree_id,
                    str(job_ctx.repo.repo_root),
                    str(job_ctx.repo.git_common_dir),
                    job_ctx.profile["name"],
                    idem_key,
                    tree_hash,
                    commit_hash,
                    snapshot_ref,
                    json.dumps(job_ctx.profile["command"], ensure_ascii=False),
                    job_ctx.profile["cwd"],
                    json.dumps(job_ctx.profile["env"], ensure_ascii=False),
                    float(job_ctx.profile["timeoutSeconds"]),
                    json.dumps(job_ctx.profile["preserveUntrackedPaths"], ensure_ascii=False),
                    keep_snapshots,
                    str(log_path),
                    now,
                    now,
                ),
            )
            return candidate_job_id, False

        chosen_job_id, deduplicated = run_immediate_tx(self.conn, _enqueue_tx)
        if deduplicated:
            delete_snapshot_ref(job_ctx.repo.git_common_dir, snapshot_ref, hooks_dir)

        row = fetch_job(self.conn, chosen_job_id)
        assert row is not None

        if row["state"] == "queued":
            # Lost-wakeup-free handshake: row is ALREADY committed; now probe lock.
            lock = KernelLock(worker_lock_path(self.state_dir, job_ctx.repo.repo_id))
            if lock.probe_free():
                spawn_worker(
                    self.state_dir,
                    job_ctx.repo.repo_id,
                    job_ctx.repo.repo_root,
                    job_ctx.repo.git_common_dir,
                )
        return row, deduplicated

    def poll(self, job_row: Dict[str, Any]) -> Dict[str, Any]:
        if job_row["state"] in TERMINAL_STATES:
            return job_row
        repo_id = job_row["repo_id"]
        lock = KernelLock(worker_lock_path(self.state_dir, repo_id))
        need_spawn = False
        if lock.try_acquire():
            try:
                # Hold worker.lock while sweeping so no concurrent worker can race!
                sweep_orphaned_running_jobs(self.conn, repo_id)
                need_spawn = has_queued_local_jobs(self.conn, repo_id)
            finally:
                lock.release()
        if need_spawn:
            spawn_worker(
                self.state_dir,
                repo_id,
                Path(job_row["repo_root"]),
                Path(job_row["git_common_dir"]),
            )
        refreshed = fetch_job(self.conn, job_row["job_id"])
        assert refreshed is not None
        return refreshed

    def cancel(self, job_row: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        job_id = job_row["job_id"]
        repo_id = job_row["repo_id"]
        now = utc_now_iso()

        # Attempt direct atomic cancellation of a queued job WITHOUT polling/spawning a worker.
        def _cancel_queued(cur: sqlite3.Cursor) -> int:
            cur.execute(
                """
                UPDATE queue_jobs
                   SET state = 'cancelled',
                       error_summary = 'cancelled by user',
                       finished_at = ?,
                       updated_at = ?
                 WHERE job_id = ? AND state = 'queued'
                """,
                (now, now, job_id),
            )
            return cur.rowcount

        if run_immediate_tx(self.conn, _cancel_queued) == 1:
            updated = fetch_job(self.conn, job_id)
            assert updated is not None
            return updated

        current = fetch_job(self.conn, job_id)
        assert current is not None
        if current["state"] == "running":
            # Reconcile dead worker orphans without spawning a new worker.
            lock = KernelLock(worker_lock_path(self.state_dir, repo_id))
            if lock.try_acquire():
                try:
                    sweep_orphaned_running_jobs(self.conn, repo_id)
                finally:
                    lock.release()
            current = fetch_job(self.conn, job_id)
            assert current is not None

        state = current["state"]
        if state == "cancelled":
            return current
        if state in TERMINAL_STATES:
            raise VerifyError(f"Job {job_id} is already in terminal state '{state}'")

        # Running job requires --force.
        if state == "running" and not force:
            raise VerifyError(
                f"Job {job_id} is currently running; refusing to cancel without --force "
                f"to protect incremental build cache integrity. Re-run with --force to terminate it."
            )

        def _mark_cancelled(cur: sqlite3.Cursor) -> str:
            row = cur.execute(
                "SELECT state FROM queue_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                return "missing"
            cur_state = str(row["state"])
            if cur_state == "cancelled":
                return "cancelled"
            if cur_state in TERMINAL_STATES:
                return cur_state
            if cur_state == "queued":
                cur.execute(
                    """
                    UPDATE queue_jobs
                       SET state = 'cancelled',
                           error_summary = 'cancelled by user',
                           finished_at = ?,
                           updated_at = ?
                     WHERE job_id = ? AND state = 'queued'
                    """,
                    (now, now, job_id),
                )
                return "cancelled"
            if cur_state == "running":
                cur.execute(
                    """
                    UPDATE queue_jobs
                       SET state = 'cancelled',
                           error_summary = 'force-cancelled by user',
                           finished_at = ?,
                           updated_at = ?
                     WHERE job_id = ? AND state = 'running'
                    """,
                    (now, now, job_id),
                )
                # The worker still owns the captured slot and its child handle.
                # A crash before it observes cancellation cannot expose that slot to a new job.
                retire_slot(cur, repo_id)
                return "cancelled"
            return cur_state

        prior_state = run_immediate_tx(self.conn, _mark_cancelled)
        if prior_state == "missing":
            raise VerifyError(f"Job not found: {job_id}")
        if prior_state in TERMINAL_STATES and prior_state != "cancelled":
            raise VerifyError(f"Job {job_id} is already in terminal state '{prior_state}'")

        updated = fetch_job(self.conn, job_id)
        assert updated is not None
        return updated

    def fetch_logs(self, job_row: Dict[str, Any], tail: int = 120) -> Dict[str, Any]:
        log_path = Path(job_row["log_path"]) if job_row["log_path"] else log_file_path(self.state_dir, job_row["job_id"])
        lines, err_lines = read_log_tail(log_path, tail, job_failed=(job_row["state"] not in ("passed", "queued", "running")))
        return {
            "job_id": job_row["job_id"],
            "state": job_row["state"],
            "executor": job_row["executor"],
            "log_path": str(log_path),
            "remote_url": job_row["remote_url"],
            "tail": tail,
            "lines": lines,
            "error_summary_lines": err_lines,
        }


def github_remote_repository(repo_root: Path, remote: str, hooks_dir: Path) -> str:
    result = run_git(["config", "--get", f"remote.{remote}.url"], cwd=repo_root, hooks_dir=hooks_dir, check=False)
    raw_url = result.stdout.strip()
    if "://" in raw_url:
        url = urlsplit(raw_url)
        host, path = url.hostname or "", url.path.lstrip("/")
    else:
        ssh = re.fullmatch(r"(?:[^@:/\s]+@)?([^:/\s]+):(.+)", raw_url)
        host, path = ssh.groups() if ssh else ("", "")
    path = path.rstrip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host) or not re.fullmatch(r"[\w.-]+/[\w.-]+", path, re.ASCII):
        raise VerifyError(f"GitHub Actions requires a hosted owner/repository URL for Git remote {remote!r}.")
    return f"{host.lower()}/{path}"


def github_run_ref(url: str) -> Optional[Tuple[str, str]]:
    match = re.fullmatch(r"https://([A-Za-z0-9.-]+/[\w.-]+/[\w.-]+)/actions/runs/([1-9][0-9]*)", url, re.ASCII)
    return (match[1].lower(), match[2]) if match else None


class CIExecutor(BaseExecutor):
    executor_type = "ci-dispatch"
    evidence_trust = "remote_ci_trusted"

    def _verify_clean_and_pushed(
        self, repo: RepoIdentity, ci_cfg: Dict[str, Any], hooks_dir: Path
    ) -> Tuple[str, str, str]:
        """Verify clean working tree and pushed commit. Returns (commit_sha, tree_hash, dispatch_ref)."""
        head_proc = run_git(["rev-parse", "--verify", "-q", "HEAD"], cwd=repo.repo_root, hooks_dir=hooks_dir, check=False)
        if head_proc.returncode != 0 or not head_proc.stdout.strip():
            raise VerifyError("CI dispatch requires at least one commit (unborn HEAD cannot be dispatched).")
        commit_sha = head_proc.stdout.strip()
        tree_proc = run_git(["rev-parse", f"{commit_sha}^{{tree}}"], cwd=repo.repo_root, hooks_dir=hooks_dir)
        tree_hash = tree_proc.stdout.strip()

        status_proc = run_git(["status", "--porcelain", "--untracked-files=all"], cwd=repo.repo_root, hooks_dir=hooks_dir)
        if status_proc.stdout.strip():
            raise VerifyError(
                "Working tree is dirty (uncommitted or untracked changes exist). "
                "Commit and push before dispatching to remote CI, or enable executor.ci.pushSnapshot."
            )

        remote = str(ci_cfg.get("remote") or "origin")
        target_ref = str(ci_cfg.get("targetRef") or "").strip()
        if target_ref:
            dispatch_ref = target_ref
        else:
            branch_proc = run_git(
                ["symbolic-ref", "--short", "-q", "HEAD"],
                cwd=repo.repo_root,
                hooks_dir=hooks_dir,
                check=False,
            )
            if branch_proc.returncode != 0 or not branch_proc.stdout.strip():
                raise VerifyError(
                    "HEAD is detached and executor.ci.targetRef is not set; "
                    "checkout a pushed branch or set targetRef."
                )
            dispatch_ref = branch_proc.stdout.strip()

        remote_sha: Optional[str] = None
        ref_proc = run_git(
            ["rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{dispatch_ref}"],
            cwd=repo.repo_root,
            hooks_dir=hooks_dir,
            check=False,
        )
        if ref_proc.returncode == 0 and ref_proc.stdout.strip():
            remote_sha = ref_proc.stdout.strip()

        if remote_sha is None:
            ls_proc = run_git(
                ["ls-remote", remote, f"refs/heads/{dispatch_ref}", dispatch_ref],
                cwd=repo.repo_root,
                hooks_dir=hooks_dir,
                check=False,
            )
            if ls_proc.returncode == 0 and ls_proc.stdout.strip():
                remote_sha = ls_proc.stdout.strip().splitlines()[0].split()[0]

        if not remote_sha:
            raise VerifyError(
                f"Branch/ref '{dispatch_ref}' has no matching remote ref on '{remote}'. "
                f"Push your branch before dispatching to remote CI."
            )
        if remote_sha != commit_sha:
            raise VerifyError(
                f"Local HEAD ({commit_sha[:12]}) does not match remote '{remote}/{dispatch_ref}' ({remote_sha[:12]}). "
                f"Push your commits before dispatching to remote CI."
            )
        return commit_sha, tree_hash, dispatch_ref

    def _run_external(
        self, argv: Sequence[str], *, cwd: Path, timeout: float = 120.0
    ) -> subprocess.CompletedProcess:
        run_env = sanitized_env()
        cmd = prepare_argv(argv, cwd=cwd, path_env=run_env.get("PATH"))
        try:
            return subprocess.run(
                cmd,
                cwd=str(cwd),
                env=run_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except OSError as exc:
            raise VerifyError(f"Failed to invoke external CI command {argv[0]!r}: {exc}") from exc

    def dispatch(self, job_ctx: JobContext) -> Tuple[Dict[str, Any], bool]:
        ci_cfg = dict(job_ctx.profile.get("ci") or {})
        provider = str(ci_cfg.get("provider") or "")
        if provider not in VALID_CI_PROVIDERS:
            raise VerifyError(f"Unsupported CI provider: {provider!r}")

        hooks_dir = ensure_empty_hooks_dir(self.state_dir)
        job_id = new_job_id()
        push_snapshot = bool(ci_cfg.get("pushSnapshot", False))
        require_clean = bool(ci_cfg.get("requireCleanPushed", provider == "github-actions"))
        remote = str(ci_cfg.get("remote") or "origin")
        if provider == "github-actions":
            if not require_clean and not push_snapshot:
                raise VerifyError("GitHub Actions requires clean pushed source or an explicitly pushed snapshot.")
            if push_snapshot and ci_cfg.get("targetRef"):
                raise VerifyError("GitHub Actions cannot combine pushSnapshot and targetRef. Dispatch must use the snapshot ref.")
            ci_cfg["boundRepository"] = github_remote_repository(job_ctx.repo.repo_root, remote, hooks_dir)
        head_commit: Optional[str] = None
        commit_sha = ""
        dispatch_ref = ""
        snapshot_ref = ""

        # Compute tree_hash BEFORE pushing anything so dedup hits never leak remote refs.
        if push_snapshot:
            tree_hash, head_commit = snapshot_tree_non_invasive(job_ctx.repo.repo_root, hooks_dir)
        elif require_clean:
            commit_sha, tree_hash, dispatch_ref = self._verify_clean_and_pushed(
                job_ctx.repo, ci_cfg, hooks_dir
            )
            snapshot_ref = dispatch_ref
        else:
            tree_hash, head_commit = snapshot_tree_non_invasive(job_ctx.repo.repo_root, hooks_dir)
            commit_sha = head_commit or ""
            dispatch_ref = str(ci_cfg.get("targetRef") or "HEAD")
            snapshot_ref = dispatch_ref

        idem_key = make_idempotency_key(
            job_ctx.repo.repo_id,
            job_ctx.repo.worktree_id,
            tree_hash,
            job_ctx.profile["name"],
            self.executor_type,
        )

        # 从查重到登记全程持有同 key 派发锁，并发的相同提交只派发一次。等过锁的提交只复用已登记的任务：
        # 持锁方没有登记任务（派发失败，或结果不确定、可能已产生远端运行）时不再自行派发。
        dispatch_lock = KernelLock(dispatch_lock_path(self.state_dir, idem_key))
        contended = not dispatch_lock.try_acquire()
        if contended and not acquire_with_timeout(dispatch_lock, CI_DISPATCH_LOCK_TIMEOUT):
            raise VerifyError(
                "An identical CI dispatch is still in progress; this run is deferred (not dispatched, not passed). "
                "Check `status` before submitting again.",
                exit_code=DEFERRED_EXIT_CODE,
                details={"state": "deferred"},
            )
        try:
            # Deduplicate before pushing snapshot or calling remote CI API.
            existing = self.conn.execute(
                """
                SELECT * FROM queue_jobs
                 WHERE idempotency_key = ?
                   AND state IN ('queued', 'running')
                 ORDER BY rowid DESC
                 LIMIT 1
                """,
                (idem_key,),
            ).fetchone()
            if existing is not None:
                active = checked_ci_evidence(row_to_dict(existing))
                if (
                    active["state"] in ACTIVE_STATES
                    and active["ci_provider"] == provider
                    and (
                        push_snapshot
                        or (active["commit_sha"], active["snapshot_ref"]) == (commit_sha, snapshot_ref)
                    )
                    and stored_ci_config(active) == ci_cfg
                ):
                    return active, True
            if contended:
                raise VerifyError(
                    "A concurrent identical CI dispatch ended without a recorded run (it failed, or its result is "
                    "uncertain and a remote run may exist); this run is deferred. Check `status` and the CI provider "
                    "before submitting again.",
                    exit_code=DEFERRED_EXIT_CODE,
                    details={"state": "deferred"},
                )

            pushed_remote_ref = False
            local_pinned_ref = ""
            dispatch_accepted = False
            try:
                if push_snapshot:
                    commit_sha, snapshot_ref = commit_and_pin_tree(
                        job_ctx.repo.repo_root, tree_hash, head_commit, job_id, hooks_dir
                    )
                    local_pinned_ref = snapshot_ref
                    run_git(
                        ["push", remote, f"{snapshot_ref}:{snapshot_ref}"],
                        cwd=job_ctx.repo.repo_root,
                        hooks_dir=hooks_dir,
                    )
                    pushed_remote_ref = True
                    dispatch_ref = str(ci_cfg.get("targetRef") or snapshot_ref)

                dispatched_at = utc_now_iso()
                log_path = log_file_path(self.state_dir, job_id)
                log_path.parent.mkdir(parents=True, exist_ok=True)
                remote_run_id = ""
                remote_url = ""
                initial_state = "queued"

                tokens = {
                    "{job_id}": job_id,
                    "{profile}": job_ctx.profile["name"],
                    "{tree_hash}": tree_hash,
                    "{snapshot_ref}": snapshot_ref,
                    "{commit_sha}": commit_sha,
                    "{run_id}": "",
                    "{repo_root}": str(job_ctx.repo.repo_root),
                }

                if provider == "github-actions":
                    cli_bin = str(ci_cfg.get("cliBinary") or "gh")
                    workflow = str(ci_cfg.get("workflow") or "")
                    if not workflow:
                        raise VerifyError("github-actions CI provider requires 'workflow'")
                    bound_repository = ci_cfg["boundRepository"]
                    argv = [cli_bin, "workflow", "run", workflow, "--ref", dispatch_ref, "--repo", bound_repository]
                    inputs = ci_cfg.get("inputs") or {}
                    for k in sorted(inputs.keys()):
                        rendered_val = substitute_tokens([str(inputs[k])], tokens)[0]
                        argv.extend(["-f", f"{k}={rendered_val}"])
                    try:
                        proc = self._run_external(argv, cwd=job_ctx.repo.repo_root)
                    except subprocess.TimeoutExpired as exc:
                        dispatch_accepted = True
                        raise VerifyError("GitHub Actions dispatch timed out and may have started. Check the workflow before retrying.") from exc
                    combined = (proc.stdout or "") + (proc.stderr or "")
                    log_path.write_text(combined, encoding="utf-8")
                    if proc.returncode != 0:
                        raise VerifyError(f"CI workflow dispatch failed ({cli_bin}): {combined.strip()}")
                    dispatch_accepted = True
                    remote_url = proc.stdout.strip()
                    run_ref = github_run_ref(remote_url)
                    if run_ref is None or run_ref[0] != bound_repository.lower():
                        raise VerifyError(
                            "GitHub Actions did not return an exact run URL for the configured repository. "
                            "The workflow may already have started. Check it before retrying and use a gh version that returns run URLs."
                        )
                    remote_run_id = run_ref[1]
                else:
                    dispatch_cmd = ci_cfg.get("dispatchCommand") or []
                    if not dispatch_cmd:
                        raise VerifyError("command CI provider requires 'dispatchCommand'")
                    argv = substitute_tokens(dispatch_cmd, tokens)
                    proc = self._run_external(argv, cwd=job_ctx.repo.repo_root)
                    combined = (proc.stdout or "") + (proc.stderr or "")
                    log_path.write_text(combined, encoding="utf-8")
                    if proc.returncode != 0:
                        raise VerifyError(f"CI dispatchCommand failed (exit {proc.returncode}): {combined.strip()}")
                    try:
                        parsed = json.loads((proc.stdout or "").strip())
                    except Exception as exc:
                        raise VerifyError(f"CI dispatchCommand must output JSON on stdout: {exc}") from exc
                    if not isinstance(parsed, dict) or not str(parsed.get("run_id") or "").strip():
                        raise VerifyError("CI dispatchCommand JSON output must contain non-empty 'run_id'")
                    remote_run_id = str(parsed["run_id"]).strip()
                    remote_url = str(parsed.get("url") or "").strip()
                    if parsed.get("state") in ("queued", "running"):
                        initial_state = str(parsed["state"])

                now = utc_now_iso()

                def _insert_ci(cur: sqlite3.Cursor) -> None:
                    cur.execute(
                        """
                        INSERT INTO queue_jobs (
                            job_id, repo_id, worktree_id, repo_root, git_common_dir,
                            profile, mode, executor, state, durable, evidence_trust,
                            idempotency_key, tree_hash, snapshot_commit, snapshot_ref,
                            command_json, cwd, env_json, timeout_seconds,
                            preserve_untracked_json, keep_snapshots, log_path,
                            ci_provider, ci_config_json, remote_run_id, remote_url,
                            commit_sha, dispatched_at, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'async', 'ci-dispatch', ?, 1, 'remote_ci_trusted',
                                  ?, ?, ?, ?, ?, ?, ?, ?, '[]', 20, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            job_id,
                            job_ctx.repo.repo_id,
                            job_ctx.repo.worktree_id,
                            str(job_ctx.repo.repo_root),
                            str(job_ctx.repo.git_common_dir),
                            job_ctx.profile["name"],
                            initial_state,
                            idem_key,
                            tree_hash,
                            commit_sha,
                            snapshot_ref,
                            json.dumps(job_ctx.profile["command"], ensure_ascii=False),
                            job_ctx.profile["cwd"],
                            json.dumps(job_ctx.profile["env"], ensure_ascii=False),
                            float(job_ctx.profile["timeoutSeconds"]),
                            str(log_path),
                            provider,
                            json.dumps(ci_cfg, ensure_ascii=False),
                            remote_run_id,
                            remote_url,
                            commit_sha,
                            dispatched_at,
                            now,
                            now,
                        ),
                    )

                run_immediate_tx(self.conn, _insert_ci)
            except Exception:
                if not dispatch_accepted and local_pinned_ref:
                    delete_snapshot_ref(job_ctx.repo.git_common_dir, local_pinned_ref, hooks_dir)
                if not dispatch_accepted and pushed_remote_ref and local_pinned_ref:
                    run_git(
                        ["push", remote, f":{local_pinned_ref}"],
                        cwd=job_ctx.repo.repo_root,
                        hooks_dir=hooks_dir,
                        check=False,
                    )
                raise

            row = fetch_job(self.conn, job_id)
            assert row is not None
            return row, False
        finally:
            dispatch_lock.release()

    def _map_gh_state(self, status: str, conclusion: str) -> str:
        st = (status or "").lower()
        conc = (conclusion or "").lower()
        if st in ("queued", "waiting", "pending", "requested", ""):
            return "queued"
        if st == "in_progress":
            return "running"
        if st == "completed":
            if conc == "success":
                return "passed"
            if conc in ("cancelled", "skipped"):
                return "cancelled"
            if conc == "timed_out":
                return "timeout"
            return "failed"
        return "running"

    def _work_cwd(self, job_row: Dict[str, Any]) -> Path:
        rr = Path(job_row["repo_root"])
        return rr if rr.is_dir() else self.state_dir

    def _poll_external(self, argv: Sequence[str], *, cwd: Path, timeout: float) -> subprocess.CompletedProcess:
        try:
            return self._run_external(argv, cwd=cwd, timeout=min(120.0, timeout))
        except subprocess.TimeoutExpired as exc:
            raise CIPollUnavailable("CI poll timed out") from exc

    def poll(self, job_row: Dict[str, Any], *, timeout: float = 120.0) -> Dict[str, Any]:
        job_row = checked_ci_evidence(job_row)
        if job_row["state"] in TERMINAL_STATES:
            return job_row
        ci_cfg = stored_ci_config(job_row)
        provider = job_row["ci_provider"] or str(ci_cfg.get("provider") or "")
        cwd = self._work_cwd(job_row)
        now = utc_now_iso()

        if provider == "github-actions":
            cli_bin = str(ci_cfg.get("cliBinary") or "gh")
            repository = ci_cfg["boundRepository"]
            run_id = job_row["remote_run_id"]
            remote_url = job_row["remote_url"]
            argv = [
                cli_bin, "run", "view", run_id, "--repo", repository,
                "--json", "databaseId,headSha,event,status,conclusion,url",
            ]
            proc = self._poll_external(argv, cwd=cwd, timeout=timeout)
            if proc.returncode != 0:
                raise CIPollUnavailable(f"CI poll failed ({cli_bin} run view): {(proc.stderr or proc.stdout).strip()}")
            try:
                info = json.loads((proc.stdout or "{}").strip())
            except ValueError as exc:
                raise VerifyError(f"Invalid JSON from {cli_bin} run view: {exc}") from exc
            if not isinstance(info, dict):
                raise VerifyError(f"Expected JSON object from {cli_bin} run view")
            if (
                str(info.get("databaseId")) != run_id
                or github_run_ref(str(info.get("url") or "")) != (repository.lower(), run_id)
                or info.get("event") != "workflow_dispatch"
                or info.get("headSha") != job_row["commit_sha"]
            ):
                summary = f"GitHub Actions run {run_id} does not match the dispatched run ID, repository, event and commit."
                self._update_ci_poll_result(
                    job_row["job_id"], "interrupted", run_id, remote_url, summary, now,
                    evidence_trust="remote_ci_unverified",
                )
                raise VerifyError(summary)
            new_state = self._map_gh_state(str(info.get("status") or ""), str(info.get("conclusion") or ""))
            summary = job_row["error_summary"]
            if new_state in ("failed", "timeout", "cancelled") and not summary:
                summary = f"github-actions conclusion: {info.get('conclusion') or new_state}"

            self._update_ci_poll_result(job_row["job_id"], new_state, run_id, remote_url, summary, now)
            refreshed = fetch_job(self.conn, job_row["job_id"])
            assert refreshed is not None
            return refreshed

        if provider == "command":
            poll_cmd = ci_cfg.get("pollCommand") or []
            if not poll_cmd:
                raise VerifyError("command CI provider requires 'pollCommand'")
            tokens = {
                "{job_id}": job_row["job_id"],
                "{profile}": job_row["profile"],
                "{tree_hash}": job_row["tree_hash"],
                "{snapshot_ref}": job_row["snapshot_ref"],
                "{commit_sha}": job_row["commit_sha"],
                "{run_id}": job_row["remote_run_id"],
                "{repo_root}": job_row["repo_root"],
            }
            argv = substitute_tokens(poll_cmd, tokens)
            proc = self._poll_external(argv, cwd=cwd, timeout=timeout)
            if proc.returncode != 0:
                raise CIPollUnavailable(
                    f"CI pollCommand failed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
                )
            try:
                info = json.loads((proc.stdout or "{}").strip())
            except Exception as exc:
                raise VerifyError(f"CI pollCommand must output JSON on stdout: {exc}") from exc
            if not isinstance(info, dict):
                raise VerifyError("CI pollCommand JSON output must be an object")
            new_state = str(info.get("state") or "").strip()
            if new_state not in (ACTIVE_STATES | TERMINAL_STATES):
                raise VerifyError(f"CI pollCommand returned invalid state: {new_state!r}")
            remote_url = str(info.get("url") or job_row["remote_url"] or "")
            summary = str(info.get("summary") or job_row["error_summary"] or "")
            self._update_ci_poll_result(
                job_row["job_id"], new_state, job_row["remote_run_id"], remote_url, summary, now
            )
            refreshed = fetch_job(self.conn, job_row["job_id"])
            assert refreshed is not None
            return refreshed

        raise VerifyError(f"Unsupported CI provider: {provider!r}")

    def _update_ci_poll_result(
        self,
        job_id: str,
        new_state: str,
        remote_run_id: str,
        remote_url: str,
        summary: str,
        now: str,
        *,
        evidence_trust: Optional[str] = None,
    ) -> None:
        def _tx(cur: sqlite3.Cursor) -> None:
            row = cur.execute(
                "SELECT state, started_at, finished_at FROM queue_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if row is None or row["state"] in TERMINAL_STATES:
                return
            started_at = row["started_at"]
            if not started_at and new_state in ("running", *TERMINAL_STATES):
                started_at = now
            finished_at = row["finished_at"]
            if not finished_at and new_state in TERMINAL_STATES:
                finished_at = now
            exit_code = 0 if new_state == "passed" else (1 if new_state in TERMINAL_STATES else None)
            cur.execute(
                """
                UPDATE queue_jobs
                   SET state = ?,
                       remote_run_id = ?,
                       remote_url = ?,
                       error_summary = ?,
                       evidence_trust = COALESCE(?, evidence_trust),
                       exit_code = COALESCE(?, exit_code),
                       started_at = ?,
                       finished_at = ?,
                       updated_at = ?
                 WHERE job_id = ? AND state NOT IN ('passed', 'failed', 'cancelled', 'interrupted', 'superseded', 'timeout')
                """,
                (
                    new_state,
                    remote_run_id,
                    remote_url,
                    summary,
                    evidence_trust,
                    exit_code,
                    started_at,
                    finished_at,
                    now,
                    job_id,
                ),
            )

        run_immediate_tx(self.conn, _tx)

    def cancel(self, job_row: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        current = self.poll(job_row)
        job_id = current["job_id"]
        state = current["state"]
        if state == "cancelled":
            return current
        if state in TERMINAL_STATES:
            raise VerifyError(f"Job {job_id} is already in terminal state '{state}'")
        if state == "running" and not force:
            raise VerifyError(
                f"Job {job_id} is currently running on remote CI; re-run with --force to cancel it."
            )

        ci_cfg = stored_ci_config(current)
        provider = current["ci_provider"] or str(ci_cfg.get("provider") or "")
        cwd = self._work_cwd(current)

        if provider == "github-actions":
            cli_bin = str(ci_cfg.get("cliBinary") or "gh")
            remote_run_id = current["remote_run_id"]
            proc = self._run_external(
                [cli_bin, "run", "cancel", remote_run_id, "--repo", ci_cfg["boundRepository"]], cwd=cwd
            )
            if proc.returncode != 0:
                raise VerifyError(f"CI cancel failed ({cli_bin} run cancel): {(proc.stderr or proc.stdout).strip()}")
        elif provider == "command":
            cancel_cmd = ci_cfg.get("cancelCommand") or []
            if not cancel_cmd:
                raise VerifyError("command CI provider has no cancelCommand configured")
            tokens = {
                "{job_id}": current["job_id"],
                "{profile}": current["profile"],
                "{tree_hash}": current["tree_hash"],
                "{snapshot_ref}": current["snapshot_ref"],
                "{commit_sha}": current["commit_sha"],
                "{run_id}": current["remote_run_id"],
                "{repo_root}": current["repo_root"],
            }
            proc = self._run_external(substitute_tokens(cancel_cmd, tokens), cwd=cwd)
            if proc.returncode != 0:
                raise VerifyError(
                    f"CI cancelCommand failed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
                )
        else:
            raise VerifyError(f"Unsupported CI provider: {provider!r}")

        now = utc_now_iso()
        self._update_ci_poll_result(
            job_id,
            "cancelled",
            current["remote_run_id"],
            current["remote_url"],
            "cancelled by user",
            now,
        )
        updated = fetch_job(self.conn, job_id)
        assert updated is not None
        return updated

    def fetch_logs(self, job_row: Dict[str, Any], tail: int = 120) -> Dict[str, Any]:
        current = checked_ci_evidence(job_row)
        if not current["remote_run_id"] and current["state"] not in TERMINAL_STATES:
            try:
                current = self.poll(current)
            except VerifyError:
                pass
        ci_cfg = stored_ci_config(current)
        provider = current["ci_provider"] or str(ci_cfg.get("provider") or "")
        cwd = self._work_cwd(current)
        log_path = Path(current["log_path"]) if current["log_path"] else log_file_path(self.state_dir, current["job_id"])
        log_path.parent.mkdir(parents=True, exist_ok=True)

        fetched_text: Optional[str] = None
        if provider == "github-actions" and current["remote_run_id"]:
            cli_bin = str(ci_cfg.get("cliBinary") or "gh")
            rid = current["remote_run_id"]
            argv = [cli_bin, "run", "view", rid, "--repo", ci_cfg["boundRepository"]]
            proc = self._run_external([*argv, "--log-failed"], cwd=cwd)
            if proc.returncode == 0 and (proc.stdout or "").strip():
                fetched_text = proc.stdout
            else:
                fallback = self._run_external([*argv, "--log"], cwd=cwd)
                if fallback.returncode == 0:
                    fetched_text = fallback.stdout or fallback.stderr or ""
        elif provider == "command":
            logs_cmd = ci_cfg.get("logsCommand") or []
            if logs_cmd:
                tokens = {
                    "{job_id}": current["job_id"],
                    "{profile}": current["profile"],
                    "{tree_hash}": current["tree_hash"],
                    "{snapshot_ref}": current["snapshot_ref"],
                    "{commit_sha}": current["commit_sha"],
                    "{run_id}": current["remote_run_id"],
                    "{repo_root}": current["repo_root"],
                }
                proc = self._run_external(substitute_tokens(logs_cmd, tokens), cwd=cwd)
                if proc.returncode == 0:
                    fetched_text = proc.stdout if proc.stdout else proc.stderr

        if fetched_text is not None:
            log_path.write_text(fetched_text, encoding="utf-8")

        lines, err_lines = read_log_tail(log_path, tail, job_failed=(current["state"] not in ("passed", "queued", "running")))
        return {
            "job_id": current["job_id"],
            "state": current["state"],
            "executor": current["executor"],
            "log_path": str(log_path),
            "remote_url": current["remote_url"],
            "tail": tail,
            "lines": lines,
            "error_summary_lines": err_lines,
        }


def executor_for_job(state_dir: Path, conn: sqlite3.Connection, job_row: Dict[str, Any]) -> BaseExecutor:
    ex_type = job_row["executor"]
    if ex_type == "sync":
        return SyncExecutor(state_dir, conn)
    if ex_type == "local-slot":
        return LocalStickySlotExecutor(state_dir, conn)
    if ex_type == "ci-dispatch":
        return CIExecutor(state_dir, conn)
    raise VerifyError(f"Unknown executor type in database: {ex_type!r}")


# ----------------------------
# Internal Self-Draining Worker
# ----------------------------


def claim_next_queued_job(
    conn: sqlite3.Connection, repo_id: str, worker_pid: int
) -> Optional[Dict[str, Any]]:
    now = utc_now_iso()

    def _claim(cur: sqlite3.Cursor) -> Optional[Dict[str, Any]]:
        row = cur.execute(
            """
            SELECT * FROM queue_jobs
             WHERE repo_id = ?
               AND executor = 'local-slot'
               AND state = 'queued'
             ORDER BY rowid ASC
             LIMIT 1
            """,
            (repo_id,),
        ).fetchone()
        if row is None:
            return None
        cur.execute(
            """
            UPDATE queue_jobs
               SET state = 'running',
                   worker_pid = ?,
                   started_at = ?,
                   updated_at = ?
             WHERE job_id = ? AND state = 'queued'
            """,
            (worker_pid, now, now, row["job_id"]),
        )
        if cur.rowcount != 1:
            return None
        claimed = cur.execute("SELECT * FROM queue_jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
        assert claimed is not None
        slot = cur.execute("SELECT generation FROM repo_slots WHERE repo_id = ?", (repo_id,)).fetchone()
        return {**row_to_dict(claimed), "slot_generation": int(slot["generation"]) if slot else 1}

    return run_immediate_tx(conn, _claim)


def _is_job_cancelled(conn: sqlite3.Connection, job_id: str) -> bool:
    row = conn.execute("SELECT state FROM queue_jobs WHERE job_id = ?", (job_id,)).fetchone()
    return row is not None and row["state"] == "cancelled"


def execute_slot_job(conn: sqlite3.Connection, state_dir: Path, job: Dict[str, Any]) -> None:
    job_id = job["job_id"]
    repo_id = job["repo_id"]
    git_common_dir = Path(job["git_common_dir"])
    snapshot_commit = job["snapshot_commit"]
    hooks_dir = ensure_empty_hooks_dir(state_dir)
    log_path = Path(job["log_path"]) if job["log_path"] else log_file_path(state_dir, job_id)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    command = json.loads(job["command_json"] or "[]")
    env_overrides = json.loads(job["env_json"] or "{}")
    preserve_untracked = json.loads(job["preserve_untracked_json"] or "[]")
    timeout_sec = float(job["timeout_seconds"] or 1800.0)
    cwd_rel = job["cwd"] or "."

    dirty_tracked = False
    timed_out = False
    cancelled_externally = False
    exit_code: Optional[int] = None
    error_summary = ""
    proc: Optional[subprocess.Popen] = None

    try:
        if _is_job_cancelled(conn, job_id):
            return

        slot_dir = prepare_sticky_slot(
            slot_dir_path(state_dir, repo_id, job["slot_generation"]),
            git_common_dir,
            snapshot_commit,
            preserve_untracked,
            hooks_dir,
        )
        run_cwd = resolve_safe_cwd(slot_dir, cwd_rel, must_exist=True)
        run_env = sanitized_env(env_overrides)
        argv = prepare_argv(command, cwd=run_cwd, path_env=run_env.get("PATH"))

        popen_kwargs: Dict[str, Any] = {
            "cwd": str(run_cwd),
            "env": run_env,
            "stdin": subprocess.DEVNULL,
            "stderr": subprocess.STDOUT,
            "close_fds": True,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True

        with open(log_path, "wb") as log_fh:
            try:
                if _is_job_cancelled(conn, job_id):
                    return
                proc = subprocess.Popen(argv, stdout=log_fh, **popen_kwargs)
                # With start_new_session=True (setsid), pgid == proc.pid on POSIX without racing fast exit.
                pgid = proc.pid

                def _record_child(cur: sqlite3.Cursor) -> bool:
                    row = cur.execute("SELECT state FROM queue_jobs WHERE job_id = ?", (job_id,)).fetchone()
                    if row is None or row["state"] != "running":
                        return False
                    cur.execute(
                        "UPDATE queue_jobs SET child_pid = ?, child_pgid = ?, updated_at = ? WHERE job_id = ?",
                        (proc.pid, pgid, utc_now_iso(), job_id),
                    )
                    return True

                still_running = run_immediate_tx(conn, _record_child)
                if not still_running:
                    cancelled_externally = True
                    terminate_process_tree(proc.pid, pgid)
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        pass
                    return

                start_mono = time.monotonic()
                last_cancel_check = start_mono
                while True:
                    rc = proc.poll()
                    if rc is not None:
                        exit_code = rc
                        break
                    now_mono = time.monotonic()
                    if now_mono - start_mono >= timeout_sec:
                        timed_out = True
                        terminate_process_tree(proc.pid, pgid)
                        try:
                            exit_code = proc.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            exit_code = None
                        break
                    if now_mono - last_cancel_check >= 0.25:
                        last_cancel_check = now_mono
                        if _is_job_cancelled(conn, job_id):
                            cancelled_externally = True
                            terminate_process_tree(proc.pid, pgid)
                            try:
                                proc.wait(timeout=3.0)
                            except subprocess.TimeoutExpired:
                                pass
                            break
                    time.sleep(0.05)
            finally:
                if proc is not None and proc.poll() is None:
                    terminate_process_tree(proc.pid, proc.pid)
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        pass

        if cancelled_externally:
            return

        if not timed_out:
            status_proc = run_git(
                ["status", "--porcelain", "--untracked-files=no"],
                cwd=slot_dir,
                hooks_dir=hooks_dir,
                check=False,
            )
            dirty_tracked = bool((status_proc.stdout or "").strip())

        if timed_out:
            final_state = "timeout"
            error_summary = f"command timed out after {timeout_sec:g}s"
        elif exit_code == 0:
            final_state = "passed"
            error_summary = ""
        else:
            final_state = "failed"
            error_summary = summarize_log_error(log_path, f"command exited with code {exit_code}")

    except Exception as exc:
        final_state = "failed"
        error_summary = f"worker execution error: {exc}"[:500]
        try:
            with open(log_path, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(f"\n[verify worker error] {exc}\n")
        except OSError:
            pass

    finished_at = utc_now_iso()

    def _finalize(cur: sqlite3.Cursor) -> None:
        # Only transition rows that are still 'running' (never overwrite external 'cancelled').
        cur.execute(
            """
            UPDATE queue_jobs
               SET state = ?,
                   exit_code = ?,
                   error_summary = ?,
                   dirty_tracked_after_build = ?,
                   child_pid = NULL,
                   child_pgid = NULL,
                   finished_at = ?,
                   updated_at = ?
             WHERE job_id = ? AND state = 'running'
            """,
            (
                final_state,
                exit_code,
                error_summary,
                1 if dirty_tracked else 0,
                finished_at,
                finished_at,
                job_id,
            ),
        )
        if cur.rowcount and (timed_out or (proc is not None and exit_code is None)):
            retire_slot(cur, repo_id)

    run_immediate_tx(conn, _finalize)


def run_worker_loop(
    state_dir: Path, repo_id: str, repo_root: Path, git_common_dir: Optional[Path]
) -> int:
    _ = (repo_root, git_common_dir)
    conn = open_db(state_dir)
    lock = KernelLock(worker_lock_path(state_dir, repo_id))
    try:
        while True:
            if not lock.try_acquire():
                return 0
            try:
                sweep_orphaned_running_jobs(conn, repo_id)
                while True:
                    job = claim_next_queued_job(conn, repo_id, os.getpid())
                    if job is None:
                        break
                    execute_slot_job(conn, state_dir, job)
                    keep = int(job.get("keep_snapshots") or 20)
                    try:
                        prune_old_snapshots(conn, state_dir, repo_id, keep)
                    except Exception:
                        pass
            finally:
                lock.release()

            # Lost-wakeup barrier: after releasing lock, re-check SQLite for any newly queued job.
            if not has_queued_local_jobs(conn, repo_id):
                return 0
    finally:
        conn.close()


# ----------------------------
# CLI Subcommand Handlers
# ----------------------------


def emit_output(payload: Dict[str, Any], *, as_json: bool, human_lines: Sequence[str]) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for line in human_lines:
            print(line)


def format_job_human(p: Dict[str, Any]) -> List[str]:
    lines = [
        f"job_id: {p['job_id']}",
        f"profile: {p['profile']}  mode: {p['mode']}  executor: {p['executor']}  state: {p['state']}",
        f"evidence_trust: {p['evidence_trust']}  durable: {p['durable']}  deduplicated: {p['deduplicated']}",
    ]
    if p.get("tree_hash"):
        lines.append(f"tree_hash: {p['tree_hash']}  snapshot_ref: {p.get('snapshot_ref', '')}")
    if p.get("exit_code") is not None:
        lines.append(f"exit_code: {p['exit_code']}")
    if p.get("dirty_tracked_after_build"):
        lines.append("warning: tracked files were modified inside slot during build (dirty_tracked_after_build=true)")
    if p.get("remote_run_id") or p.get("remote_url"):
        lines.append(f"remote_run_id: {p.get('remote_run_id', '')}  remote_url: {p.get('remote_url', '')}")
    if p.get("log_path"):
        lines.append(f"log_path: {p['log_path']}")
    if p.get("error_summary"):
        lines.append(f"error_summary: {p['error_summary']}")
    return lines


def resolve_state_dir_for_lookup(repo_arg: Optional[str]) -> Tuple[Path, Optional[RepoIdentity]]:
    if repo_arg is not None:
        repo: Optional[RepoIdentity] = discover_repo(repo_arg)
    else:
        repo = try_discover_repo(None)
    cfg: Optional[Dict[str, Any]] = None
    if repo is not None:
        loaded, _, _ = load_and_validate_config(repo.repo_root)
        if loaded:
            cfg = loaded
    state_dir = resolve_state_dir(cfg, repo)
    return state_dir, repo


def cmd_submit(args: argparse.Namespace) -> int:
    repo = discover_repo(args.repo)
    config, errors, _ = load_and_validate_config(repo.repo_root)
    if errors:
        raise VerifyError(
            f"Invalid {CONFIG_FILENAME}:\n" + "\n".join(f"  - {e}" for e in errors)
        )
    profiles = config["profiles"]
    if args.subcommand == "check-v1":
        names = [name for name, profile in profiles.items() if profile["tier"] == "V1"]
        if not names:
            raise VerifyError("No V1 profiles configured. Define a synchronous V1 check.")
        for name in names:
            profile = profiles[name]
            command = profile["command"]
            if not profile["configured"] or (command[:1] == ["echo"] and len(command) == 2
                                             and command[1].startswith("Replace with real V1 ")):
                raise VerifyError(f"Configure a real V1 command for {name!r} before running check-v1.")
        for name in names:
            result = submit_profile(repo, config, name, "sync", False)
            if result:
                return result
        return 0
    return submit_profile(repo, config, args.profile, args.mode, args.as_json)


def submit_profile(repo: RepoIdentity, config: Dict[str, Any], name: str, mode: str, as_json: bool) -> int:
    state_dir = resolve_state_dir(config, repo)
    profiles = config["profiles"]
    if name not in profiles:
        available = ", ".join(sorted(profiles.keys()))
        raise VerifyError(f"Profile {name!r} not found in {CONFIG_FILENAME}. Available: {available}")

    profile = profiles[name]
    if not profile["configured"]:
        raise VerifyError(
            f"Profile {name!r} is not configured (\"configured\": false in {CONFIG_FILENAME}). "
            f"Configure real verification commands for {name!r} and set \"configured\": true before submitting."
        )

    effective_mode = profile["mode"] if mode == "auto" else mode
    if profile["tier"] == "V1" and effective_mode != "sync":
        raise VerifyError(f"Profile {name!r}: V1 requires sync mode.")
    if effective_mode == "sync" and not profile["command"]:
        raise VerifyError(f"Profile {name!r} has an empty command list and cannot run in sync mode.")

    exec_type = config["executor"]["type"]
    if effective_mode == "async" and exec_type == "local-slot" and not profile["command"]:
        raise VerifyError(f"Profile {name!r} has an empty command list and cannot run on local-slot.")

    conn = open_db(state_dir)
    try:
        ctx = JobContext(
            repo=repo,
            state_dir=state_dir,
            config=config,
            profile=profile,
            mode=effective_mode,
            conn=conn,
        )
        if effective_mode == "sync":
            executor: BaseExecutor = SyncExecutor(state_dir, conn)
        elif exec_type == "local-slot":
            executor = LocalStickySlotExecutor(state_dir, conn)
        elif exec_type == "ci-dispatch":
            executor = CIExecutor(state_dir, conn)
        else:
            raise VerifyError(f"Unsupported executor type: {exec_type!r}")

        row, deduplicated = executor.dispatch(ctx)
        payload = public_job_payload(row, deduplicated=deduplicated)
        emit_output(payload, as_json=as_json, human_lines=format_job_human(payload))

        if effective_mode == "sync":
            if row["state"] == "passed":
                return 0
            return 124 if row["state"] == "timeout" else 1
        return 0 if payload["durable"] else 1
    finally:
        conn.close()


def cmd_status(args: argparse.Namespace) -> int:
    state_dir, _ = resolve_state_dir_for_lookup(args.repo)
    conn = open_db(state_dir)
    try:
        row = fetch_job(conn, args.job_id)
        if row is None:
            raise VerifyError(f"Job not found: {args.job_id}")
        executor = executor_for_job(state_dir, conn, row)
        updated = executor.poll(row)
        payload = public_job_payload(updated)
        emit_output(payload, as_json=args.as_json, human_lines=format_job_human(payload))
        return 0
    finally:
        conn.close()


def cmd_logs(args: argparse.Namespace) -> int:
    if args.tail < 0:
        raise VerifyError("--tail must be a non-negative integer", exit_code=2)
    state_dir, _ = resolve_state_dir_for_lookup(args.repo)
    conn = open_db(state_dir)
    try:
        row = fetch_job(conn, args.job_id)
        if row is None:
            raise VerifyError(f"Job not found: {args.job_id}")
        executor = executor_for_job(state_dir, conn, row)
        result = executor.fetch_logs(row, tail=args.tail)
        human = [
            f"job_id: {result['job_id']}  state: {result['state']}  executor: {result['executor']}",
            f"log_path: {result['log_path']}",
        ]
        if result.get("remote_url"):
            human.append(f"remote_url: {result['remote_url']}")
        if result["error_summary_lines"]:
            human.append("--- error summary ---")
            human.extend(result["error_summary_lines"])
        human.append(f"--- tail ({len(result['lines'])} lines) ---")
        human.extend(result["lines"])
        emit_output(result, as_json=args.as_json, human_lines=human)
        return 0
    finally:
        conn.close()


def cmd_cancel(args: argparse.Namespace) -> int:
    state_dir, _ = resolve_state_dir_for_lookup(args.repo)
    conn = open_db(state_dir)
    try:
        row = fetch_job(conn, args.job_id)
        if row is None:
            raise VerifyError(f"Job not found: {args.job_id}")
        executor = executor_for_job(state_dir, conn, row)
        updated = executor.cancel(row, force=bool(args.force))
        payload = public_job_payload(updated)
        emit_output(payload, as_json=args.as_json, human_lines=format_job_human(payload))
        return 0
    finally:
        conn.close()


def cmd_wait(args: argparse.Namespace) -> int:
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise VerifyError("--timeout must be positive and finite", exit_code=2)
    if args.poll_interval is not None and (not math.isfinite(args.poll_interval) or args.poll_interval <= 0):
        raise VerifyError("--poll-interval must be positive and finite", exit_code=2)
    state_dir, _ = resolve_state_dir_for_lookup(args.repo)
    conn = open_db(state_dir)
    try:
        row = fetch_job(conn, args.job_id)
        if row is None:
            raise VerifyError(f"Job not found: {args.job_id}")
        executor = executor_for_job(state_dir, conn, row)
        interval = args.poll_interval or LOCAL_WAIT_POLL_INTERVAL
        if isinstance(executor, CIExecutor):
            interval = max(CI_MIN_POLL_INTERVAL, args.poll_interval or CI_WAIT_POLL_INTERVAL)
        deadline = time.monotonic() + args.timeout
        poll_failures = 0
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                if isinstance(executor, CIExecutor):
                    row = executor.poll(row, timeout=remaining)
                else:
                    row = executor.poll(row)
            except CIPollUnavailable:
                poll_failures += 1
                if time.monotonic() >= deadline:
                    break
                if poll_failures >= CI_WAIT_MAX_CONSECUTIVE_POLL_FAILURES:
                    raise
            else:
                poll_failures = 0
                if row["state"] in TERMINAL_STATES:
                    payload = public_job_payload(row)
                    emit_output(payload, as_json=args.as_json, human_lines=format_job_human(payload))
                    return 0 if row["state"] == "passed" else 1
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(interval * (2 ** poll_failures), remaining))

        payload = public_job_payload(row)
        payload["wait_timed_out"] = True
        human = format_job_human(payload) + [f"wait timed out after {args.timeout:g}s"]
        emit_output(payload, as_json=args.as_json, human_lines=human)
        return 124
    finally:
        conn.close()


def cmd_list(args: argparse.Namespace) -> int:
    if args.limit < 1:
        raise VerifyError("--limit must be a positive integer", exit_code=2)
    state_dir, repo = resolve_state_dir_for_lookup(args.repo)
    if not args.show_all and repo is None:
        raise VerifyError("Not inside a Git repository; pass --repo <path> or --all.")
    conn = open_db(state_dir)
    try:
        if args.show_all:
            rows = conn.execute(
                "SELECT * FROM queue_jobs ORDER BY rowid DESC LIMIT ?",
                (args.limit,),
            ).fetchall()
        else:
            assert repo is not None
            rows = conn.execute(
                "SELECT * FROM queue_jobs WHERE repo_id = ? ORDER BY rowid DESC LIMIT ?",
                (repo.repo_id, args.limit),
            ).fetchall()
        jobs = [public_job_payload(row_to_dict(r)) for r in rows]
        payload: Dict[str, Any] = {
            "repo_id": repo.repo_id if (repo and not args.show_all) else None,
            "count": len(jobs),
            "jobs": jobs,
        }
        human = [f"jobs ({len(jobs)}):"]
        for j in jobs:
            human.append(
                f"  {j['job_id']}  {j['profile']:<6}  {j['executor']:<11}  {j['state']:<11}  {j['created_at']}"
            )
        emit_output(payload, as_json=args.as_json, human_lines=human)
        return 0
    finally:
        conn.close()


def inspect_governance_config(repo_root: Path) -> Tuple[Optional[Dict[str, Any]], List[str], List[str]]:
    cfg_path = repo_root / "governance.config.json"
    if not cfg_path.exists():
        return None, [], []
    errors: List[str] = []
    warnings: List[str] = []
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, [f"Invalid governance.config.json: {exc}"], []
    if not isinstance(raw, dict):
        return None, ["governance.config.json root must be a JSON object."], []

    gov = raw.get("governance")
    if gov is None:
        gov = {}
    elif not isinstance(gov, dict):
        return None, ["governance.config.json 'governance' must be a JSON object."], []

    mode = gov.get("mode", "personal")
    if mode not in ("personal", "team"):
        errors.append(f"governance.mode must be 'personal' or 'team', got {mode!r}.")
        mode = "personal"

    default_reviewers = 1 if mode == "team" else 0
    default_self_approve = mode == "personal"
    default_codeowners = mode == "team"

    approval = gov.get("approval", {})
    if not isinstance(approval, dict):
        errors.append("governance.approval must be a JSON object.")
        approval = {}
    req_reviewers = approval.get("requiredReviewers", default_reviewers)
    if isinstance(req_reviewers, bool) or not isinstance(req_reviewers, int) or req_reviewers < 0:
        errors.append("governance.approval.requiredReviewers must be a non-negative integer.")
        req_reviewers = default_reviewers
    allow_self = approval.get("allowSelfApproval", default_self_approve)
    if not isinstance(allow_self, bool):
        errors.append("governance.approval.allowSelfApproval must be a boolean.")
        allow_self = default_self_approve
    req_codeowners = approval.get("requireCodeowners", default_codeowners)
    if not isinstance(req_codeowners, bool):
        errors.append("governance.approval.requireCodeowners must be a boolean.")
        req_codeowners = default_codeowners

    guardrails = gov.get("guardrails", {})
    if not isinstance(guardrails, dict):
        errors.append("governance.guardrails must be a JSON object.")
        guardrails = {}
    guardrail_scope = guardrails.get("scope", "project")
    if guardrail_scope not in ("project", "org"):
        errors.append(f"governance.guardrails.scope must be 'project' or 'org', got {guardrail_scope!r}.")
        guardrail_scope = "project"

    metrics = gov.get("metrics", {})
    if not isinstance(metrics, dict):
        errors.append("governance.metrics must be a JSON object.")
        metrics = {}
    metrics_enabled = metrics.get("enabled", False)
    if not isinstance(metrics_enabled, bool):
        errors.append("governance.metrics.enabled must be a boolean.")
        metrics_enabled = False

    commit_check = gov.get("commitCheck", {})
    if not isinstance(commit_check, dict):
        errors.append("governance.commitCheck must be a JSON object.")
        commit_check = {}
    allowed_bots = commit_check.get("allowedBots", [])
    if not isinstance(allowed_bots, list) or not all(
        isinstance(x, str) and x.strip() and x == x.strip() and "@" in x and not any(ch.isspace() for ch in x)
        for x in allowed_bots
    ):
        errors.append("governance.commitCheck.allowedBots must be an array of valid email strings.")
        allowed_bots = []
    pr_label = commit_check.get("prLabel", {})
    if not isinstance(pr_label, dict):
        errors.append("governance.commitCheck.prLabel must be a JSON object.")
        pr_label = {}
    pr_label_enabled = pr_label.get("enabled", False)
    if not isinstance(pr_label_enabled, bool):
        errors.append("governance.commitCheck.prLabel.enabled must be a boolean.")
        pr_label_enabled = False
    pr_label_name = pr_label.get("name", "ai-assisted")
    if not isinstance(pr_label_name, str) or not pr_label_name.strip():
        errors.append("governance.commitCheck.prLabel.name must be a non-empty string.")
        pr_label_name = "ai-assisted"

    claude_settings = repo_root / ".claude" / "settings.json"
    if claude_settings.is_file():
        try:
            cs_raw = json.loads(claude_settings.read_text(encoding="utf-8"))
            if not isinstance(cs_raw, dict):
                errors.append(".claude/settings.json root must be a JSON object.")
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"Invalid .claude/settings.json: {exc}")
    elif guardrail_scope == "project" and mode == "team":
        warnings.append("Team mode with project guardrails expects .claude/settings.json.")

    if mode == "personal":
        if req_reviewers > 0 and not allow_self:
            warnings.append(
                "Personal mode with requiredReviewers > 0 and allowSelfApproval=false may self-block PR merges on GitHub."
            )
        if guardrail_scope == "org":
            warnings.append("Personal mode usually uses guardrails.scope='project' (org requires MDM/system paths).")
        if metrics_enabled:
            warnings.append("Personal mode usually keeps governance.metrics.enabled=false.")
    else:
        if req_reviewers < 1 or allow_self:
            warnings.append(
                "Team mode recommends governance.approval.requiredReviewers >= 1 and allowSelfApproval=false."
            )
        if req_codeowners:
            codeowners = repo_root / ".github" / "CODEOWNERS"
            if not codeowners.is_file():
                warnings.append("Team mode with requireCodeowners=true is missing .github/CODEOWNERS.")
            else:
                try:
                    co_text = codeowners.read_text(encoding="utf-8", errors="replace")
                    if "@team-leads" in co_text:
                        warnings.append(
                            ".github/CODEOWNERS still contains placeholder '@team-leads'; replace with real owners before enforcing team branch protection."
                        )
                except OSError as exc:
                    warnings.append(f"Unable to read .github/CODEOWNERS: {exc}")

    summary: Dict[str, Any] = {
        "mode": mode,
        "required_reviewers": req_reviewers,
        "allow_self_approval": allow_self,
        "require_codeowners": req_codeowners,
        "guardrails_scope": guardrail_scope,
        "metrics_enabled": metrics_enabled,
        "allowed_bots": len(allowed_bots),
        "pr_label_enabled": pr_label_enabled,
        "pr_label_name": pr_label_name,
    }
    return summary, errors, warnings


def cmd_doctor(args: argparse.Namespace) -> int:
    errors: List[str] = []
    warnings: List[str] = []
    unconfigured_profiles: List[str] = []

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 9)
    if not py_ok:
        errors.append(f"Python >= 3.9 required, got {py_ver}")

    git_bin = resolve_executable("git")
    git_available = git_bin is not None
    git_version = ""
    if git_available:
        gv = run_git(["--version"], check=False)
        if gv.returncode == 0:
            git_version = gv.stdout.strip()
        else:
            git_available = False
            errors.append("git binary found on PATH but 'git --version' failed")
    else:
        errors.append("git binary not found on PATH")

    repo: Optional[RepoIdentity] = None
    if git_available:
        try:
            repo = discover_repo(args.repo)
        except VerifyError as exc:
            errors.append(exc.message)

    config: Dict[str, Any] = {}
    config_valid = False
    config_path = ""
    executor_type = ""
    governance_summary: Optional[Dict[str, Any]] = None
    if repo is not None:
        config_path = str(repo.repo_root / CONFIG_FILENAME)
        config, cfg_errors, unconfigured_profiles = load_and_validate_config(repo.repo_root)
        if cfg_errors:
            errors.extend(cfg_errors)
        else:
            config_valid = True
        executor_type = str((config.get("executor") or {}).get("type") or "")
        for prof in unconfigured_profiles:
            warnings.append(
                f"Profile {prof!r} has \"configured\": false; submit will fail closed until real commands are configured."
            )
        governance_summary, gov_errors, gov_warnings = inspect_governance_config(repo.repo_root)
        errors.extend(gov_errors)
        warnings.extend(gov_warnings)

    state_dir: Optional[Path] = None
    state_dir_safe = False
    state_dir_writable = False
    sqlite_wal = False

    try:
        state_dir = resolve_state_dir(config if config else None, repo)
        state_dir_safe = True
    except VerifyError as exc:
        errors.append(exc.message)

    if state_dir is not None and state_dir_safe:
        try:
            state_dir.mkdir(parents=True, exist_ok=True)
            probe = state_dir / f".doctor-write-{uuid.uuid4().hex[:8]}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            state_dir_writable = True
        except OSError as exc:
            errors.append(f"State directory is not writable ({state_dir}): {exc}")

    if state_dir is not None and state_dir_writable:
        try:
            conn = open_db(state_dir)
            try:
                mode_row = conn.execute("PRAGMA journal_mode;").fetchone()
                mode_str = str(mode_row[0]).lower() if mode_row else ""
                sqlite_wal = mode_str == "wal"
                if not sqlite_wal:
                    errors.append(f"SQLite WAL mode expected, got journal_mode={mode_str!r}")
            finally:
                conn.close()
        except Exception as exc:
            errors.append(f"SQLite WAL verification failed: {exc}")

    ci_cli_ok: Optional[bool] = None
    if config_valid and executor_type == "ci-dispatch":
        ci_cfg = (config.get("executor") or {}).get("ci") or {}
        provider = str(ci_cfg.get("provider") or "")
        ci_cli_ok = True
        doctor_cwd = repo.repo_root if repo is not None else None
        doctor_path = os.environ.get("PATH")
        if provider == "github-actions":
            cli_bin = str(ci_cfg.get("cliBinary") or "gh")
            if resolve_executable(cli_bin, cwd=doctor_cwd, path_env=doctor_path) is None:
                ci_cli_ok = False
                errors.append(f"Configured CI CLI binary not found on PATH: {cli_bin!r}")
        elif provider == "command":
            checked: Set[str] = set()
            cmd_sources: List[List[str]] = []
            for key in ("dispatchCommand", "pollCommand", "cancelCommand", "logsCommand"):
                if isinstance(ci_cfg.get(key), list) and ci_cfg[key]:
                    cmd_sources.append(ci_cfg[key])
            for prof in (config.get("profiles") or {}).values():
                pci = prof.get("ci") or {}
                for key in ("dispatchCommand", "pollCommand", "cancelCommand", "logsCommand"):
                    if isinstance(pci.get(key), list) and pci[key]:
                        cmd_sources.append(pci[key])
            for argv in cmd_sources:
                bin_name = argv[0]
                if bin_name in checked:
                    continue
                checked.add(bin_name)
                if resolve_executable(bin_name, cwd=doctor_cwd, path_env=doctor_path) is None:
                    ci_cli_ok = False
                    errors.append(f"Configured CI command executable not found on PATH: {bin_name!r}")

    ok = len(errors) == 0
    payload: Dict[str, Any] = {
        "ok": ok,
        "python_version": py_ver,
        "python_ok": py_ok,
        "git_available": git_available,
        "git_version": git_version,
        "git_repo": repo is not None,
        "repo_root": str(repo.repo_root) if repo else "",
        "repo_id": repo.repo_id if repo else "",
        "worktree_id": repo.worktree_id if repo else "",
        "config_path": config_path,
        "config_valid": config_valid,
        "executor_type": executor_type,
        "state_dir": str(state_dir) if state_dir else "",
        "state_dir_safe": state_dir_safe,
        "state_dir_writable": state_dir_writable,
        "sqlite_wal": sqlite_wal,
        "ci_cli_ok": ci_cli_ok,
        "profiles": sorted((config.get("profiles") or {}).keys()) if config else [],
        "unconfigured_profiles": sorted(unconfigured_profiles),
        "governance": governance_summary,
        "warnings": warnings,
        "errors": errors,
    }
    human = [
        f"doctor: {'OK' if ok else 'FAILED'}",
        f"python: {py_ver}  git: {git_version or 'missing'}  sqlite_wal: {sqlite_wal}",
        f"repo_root: {payload['repo_root'] or '(none)'}  executor: {executor_type or '(none)'}",
        f"state_dir: {payload['state_dir'] or '(invalid)'}  safe: {state_dir_safe}  writable: {state_dir_writable}",
    ]
    if governance_summary is not None:
        human.append(
            f"governance: mode={governance_summary['mode']}  guardrails={governance_summary['guardrails_scope']}  "
            f"reviewers={governance_summary['required_reviewers']}  metrics={governance_summary['metrics_enabled']}"
        )
    if unconfigured_profiles:
        human.append(f"unconfigured_profiles: {', '.join(sorted(unconfigured_profiles))}")
    for w in warnings:
        human.append(f"warning: {w}")
    for e in errors:
        human.append(f"error: {e}")
    emit_output(payload, as_json=args.as_json, human_lines=human)
    return 0 if ok else 1


def cmd_worker(args: argparse.Namespace) -> int:
    state_dir = norm_real_path(Path(args.state_dir))
    repo_root = norm_real_path(Path(args.repo_root))
    git_common = norm_real_path(Path(args.git_common_dir)) if args.git_common_dir else None
    return run_worker_loop(state_dir, args.repo_id, repo_root, git_common)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify.py",
        description="Portable cross-platform verification scheduler (sync / local sticky-slot / remote CI).",
    )
    sub = parser.add_subparsers(dest="subcommand", metavar="<subcommand>")

    p_submit = sub.add_parser("submit", help="Submit a verification profile job.")
    p_submit.add_argument("--profile", required=True, help="Profile name in governance.verify.json.")
    p_submit.add_argument("--repo", default=None, help="Target repository path (default: current directory).")
    p_submit.add_argument("--mode", choices=("auto", "async", "sync"), default="auto", help="Execution mode.")
    p_submit.add_argument("--force", action="store_true", help="Compatibility option; completed jobs always run again.")
    p_submit.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    p_submit.set_defaults(handler=cmd_submit)

    p_v1 = sub.add_parser("check-v1", help="Run all configured V1 checks synchronously, failing on missing setup.")
    p_v1.add_argument("--repo", default=None, help="Target repository path (default: current directory).")
    p_v1.set_defaults(handler=cmd_submit)

    p_status = sub.add_parser("status", help="Inspect current job status (polling executor if active).")
    p_status.add_argument("job_id", help="Job ID.")
    p_status.add_argument("--repo", default=None, help="Target repository path.")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    p_status.set_defaults(handler=cmd_status)

    p_logs = sub.add_parser("logs", help="Display job log tail and extracted error summary.")
    p_logs.add_argument("job_id", help="Job ID.")
    p_logs.add_argument("--repo", default=None, help="Target repository path.")
    p_logs.add_argument("--tail", type=int, default=120, help="Number of tail lines to print.")
    p_logs.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    p_logs.set_defaults(handler=cmd_logs)

    p_cancel = sub.add_parser("cancel", help="Cancel a queued job (or running job with --force).")
    p_cancel.add_argument("job_id", help="Job ID.")
    p_cancel.add_argument("--repo", default=None, help="Target repository path.")
    p_cancel.add_argument("--force", action="store_true", help="Required to terminate an active running job.")
    p_cancel.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    p_cancel.set_defaults(handler=cmd_cancel)

    p_wait = sub.add_parser("wait", help="Wait for a job to reach a terminal state.")
    p_wait.add_argument("job_id", help="Job ID.")
    p_wait.add_argument("--repo", default=None, help="Target repository path.")
    p_wait.add_argument("--timeout", type=float, default=1800.0, help="Maximum wait time in seconds.")
    p_wait.add_argument(
        "--poll-interval",
        type=float,
        default=None,
        help=f"Poll interval in seconds (default {LOCAL_WAIT_POLL_INTERVAL:g}; CI jobs {CI_WAIT_POLL_INTERVAL:g}, minimum {CI_MIN_POLL_INTERVAL:g}).",
    )
    p_wait.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    p_wait.set_defaults(handler=cmd_wait)

    p_list = sub.add_parser("list", help="List recent verification jobs.")
    p_list.add_argument("--repo", default=None, help="Target repository path.")
    p_list.add_argument("--limit", type=int, default=20, help="Maximum number of jobs to return.")
    p_list.add_argument("--all", action="store_true", dest="show_all", help="List jobs across all repositories.")
    p_list.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    p_list.set_defaults(handler=cmd_list)

    p_doctor = sub.add_parser("doctor", help="Validate environment, schema, state dir, and executor config.")
    p_doctor.add_argument("--repo", default=None, help="Target repository path.")
    p_doctor.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    p_doctor.set_defaults(handler=cmd_doctor)

    p_worker = sub.add_parser("_worker")
    p_worker.add_argument("--state-dir", required=True)
    p_worker.add_argument("--repo-id", required=True)
    p_worker.add_argument("--repo-root", required=True)
    p_worker.add_argument("--git-common-dir", default=None)
    p_worker.set_defaults(handler=cmd_worker)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_stdio()
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "subcommand", None):
        parser.print_usage(sys.stderr)
        return 2
    try:
        return int(args.handler(args))
    except VerifyError as exc:
        if getattr(args, "as_json", False):
            err_payload: Dict[str, Any] = {"ok": False, "error": exc.message}
            if exc.details:
                err_payload.update(exc.details)
            print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        else:
            print(f"error: {exc.message}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
