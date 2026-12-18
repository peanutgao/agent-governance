import concurrent.futures
import contextlib
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[1]
VERIFY_SCRIPT = REPO / "scripts" / "internal" / "verify.py"
sys.path.insert(0, str(REPO / "scripts" / "internal"))
import verify as verify_mod  # noqa: E402


def _can_create_symlinks() -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "src"
        src.mkdir()
        link = Path(tmp) / "link"
        try:
            link.symlink_to(src, target_is_directory=True)
            return True
        except OSError:
            return False


SYMLINKS_SUPPORTED = _can_create_symlinks()


def run_git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    for k in verify_mod.GIT_ENV_STRIP:
        env.pop(k, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def init_git_repo(path: Path, *, initial_commit: bool = True, files: Optional[Dict[str, str]] = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    run_git(path, "init", "-b", "main")
    run_git(path, "config", "user.name", "Test User")
    run_git(path, "config", "user.email", "test@local.invalid")
    run_git(path, "config", "commit.gpgsign", "false")
    if files:
        for rel, content in files.items():
            fp = path / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
    if initial_commit:
        if not files:
            (path / "README.md").write_text("hello\n", encoding="utf-8")
        run_git(path, "add", "-A")
        run_git(path, "commit", "-m", "initial commit")
    return path


def write_verify_config(repo: Path, config: Dict[str, Any]) -> Path:
    cfg_path = repo / "governance.verify.json"
    cfg_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg_path


def py_cmd(code: str) -> List[str]:
    return [sys.executable, "-c", code]


def wait_for_worker_idle(state_dir: Path, repo_id: str, timeout: float = 15.0) -> None:
    lock = verify_mod.KernelLock(verify_mod.worker_lock_path(state_dir, repo_id))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if lock.probe_free():
            return
        time.sleep(0.05)
    raise AssertionError(f"Worker lock remained held for repo_id={repo_id} after {timeout}s")


def wait_for_all_workers_idle(state_dir: Path, timeout: float = 15.0) -> None:
    locks_dir = state_dir / "locks"
    if not locks_dir.is_dir():
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        busy = False
        for lf in locks_dir.glob("*.worker.lock"):
            if not verify_mod.KernelLock(lf).probe_free():
                busy = True
                break
        if not busy:
            return
        time.sleep(0.05)


class VerifyTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="gov-verify-test-")
        self.sandbox = Path(os.path.realpath(self._tmp.name))
        self.state_dir = self.sandbox / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)

        def _cleanup() -> None:
            wait_for_all_workers_idle(self.state_dir, timeout=15.0)
            self._tmp.cleanup()

        self.addCleanup(_cleanup)

    def run_cli(
        self,
        *args: str,
        cwd: Optional[Path] = None,
        env_extra: Optional[Dict[str, str]] = None,
        use_default_state_dir: bool = True,
        expected_code: Optional[int] = None,
    ) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if use_default_state_dir:
            env[verify_mod.STATE_DIR_ENV] = str(self.state_dir)
        else:
            env.pop(verify_mod.STATE_DIR_ENV, None)
        if env_extra:
            for k, v in env_extra.items():
                if v is None:
                    env.pop(k, None)
                else:
                    env[k] = v
        proc = subprocess.run(
            [sys.executable, str(VERIFY_SCRIPT), *args],
            cwd=str(cwd or self.sandbox),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        if expected_code is not None:
            self.assertEqual(
                proc.returncode,
                expected_code,
                f"Expected exit {expected_code}, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
        return proc

    def run_json(
        self,
        *args: str,
        cwd: Optional[Path] = None,
        env_extra: Optional[Dict[str, str]] = None,
        use_default_state_dir: bool = True,
        expected_code: Optional[int] = 0,
    ) -> Tuple[Dict[str, Any], subprocess.CompletedProcess]:
        proc = self.run_cli(
            *args,
            "--json",
            cwd=cwd,
            env_extra=env_extra,
            use_default_state_dir=use_default_state_dir,
            expected_code=expected_code,
        )
        try:
            data = json.loads(proc.stdout)
        except Exception as exc:
            self.fail(f"Expected valid JSON stdout, got error {exc}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return data, proc


class TestVerifyCore(VerifyTestBase):
    def test_01_cli_help_and_unknown_args(self) -> None:
        h = self.run_cli("-h", expected_code=0)
        self.assertNotIn("_worker", h.stdout)
        self.run_cli("submit", "--help", expected_code=0)
        self.run_cli("doctor", "--help", expected_code=0)
        self.run_cli("nonexistent-subcmd", expected_code=2)
        self.run_cli("submit", "--unknown-flag", expected_code=2)

        # Verify standalone portability: copying verify.py elsewhere resolves target repo from cwd/--repo, never __file__.
        standalone = self.sandbox / "portable-bin" / "gov-verify.py"
        standalone.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(VERIFY_SCRIPT, standalone)
        repo = init_git_repo(self.sandbox / "repo-portable")
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {"V1": {"mode": "sync", "command": py_cmd("print('portable-ok')")}},
            },
        )
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env[verify_mod.STATE_DIR_ENV] = str(self.state_dir)
        proc = subprocess.run(
            [sys.executable, str(standalone), "submit", "--profile", "V1", "--json"],
            cwd=str(repo),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["state"], "passed")

        # Unknown job_id returns exit 1 cleanly; list --all works outside a git repo.
        self.run_cli("status", "job-does-not-exist", expected_code=1)
        all_jobs, _ = self.run_json("list", "--all", cwd=self.sandbox, expected_code=0)
        self.assertGreaterEqual(all_jobs["count"], 1)

    def test_02_doctor_valid_unconfigured_invalid_and_state_dir_inside_repo(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-doc")
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V1": {"mode": "sync", "configured": True, "command": py_cmd("print('ok')")},
                    "V2": {"mode": "async", "configured": False, "command": ["echo", "replace-me"]},
                },
            },
        )
        doc, _ = self.run_json("doctor", "--repo", str(repo), expected_code=0)
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["git_available"])
        self.assertTrue(doc["sqlite_wal"])
        self.assertTrue(doc["config_valid"])
        self.assertEqual(doc["unconfigured_profiles"], ["V2"])

        # Submitting unconfigured profile MUST fail closed (exit 1).
        fail_data, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=1)
        self.assertFalse(fail_data["ok"])
        self.assertIn("configured", fail_data["error"])

        # State dir inside repo via env MUST be rejected.
        inside_env = {verify_mod.STATE_DIR_ENV: str(repo / ".verify-state")}
        bad_doc, _ = self.run_json("doctor", "--repo", str(repo), env_extra=inside_env, expected_code=1)
        self.assertFalse(bad_doc["state_dir_safe"])
        self.run_json("submit", "--profile", "V1", "--repo", str(repo), env_extra=inside_env, expected_code=1)

        # State dir inside repo via executor.stateDir MUST be rejected when env is unset.
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot", "stateDir": str(repo / "nested-state")},
                "profiles": {
                    "V1": {"mode": "sync", "configured": True, "command": py_cmd("print('ok')")},
                },
            },
        )
        bad_cfg_doc, _ = self.run_json(
            "doctor", "--repo", str(repo), use_default_state_dir=False, expected_code=1
        )
        self.assertFalse(bad_cfg_doc["state_dir_safe"])

        # Invalid schema: wrong schemaVersion, raw shell string command, traversal cwd.
        write_verify_config(
            repo,
            {
                "schemaVersion": 2,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V1": {"mode": "sync", "command": "echo shell-string-forbidden", "cwd": "../outside"},
                },
            },
        )
        inv_doc, _ = self.run_json("doctor", "--repo", str(repo), expected_code=1)
        self.assertFalse(inv_doc["config_valid"])
        self.assertTrue(any("schemaVersion" in e for e in inv_doc["errors"]))
        self.assertTrue(any("list" in e for e in inv_doc["errors"]))
        self.assertTrue(any(".." in e for e in inv_doc["errors"]))

        # Symlink cwd escaping repo root MUST be rejected.
        if SYMLINKS_SUPPORTED:
            outside = self.sandbox / "outside-dir"
            outside.mkdir()
            (repo / "escape_link").symlink_to(outside, target_is_directory=True)
            write_verify_config(
                repo,
                {
                    "schemaVersion": 1,
                    "executor": {"type": "local-slot"},
                    "profiles": {
                        "V1": {"mode": "sync", "command": py_cmd("print('x')"), "cwd": "escape_link"},
                    },
                },
            )
            sym_doc, _ = self.run_json("doctor", "--repo", str(repo), expected_code=1)
            self.assertFalse(sym_doc["config_valid"])
            self.assertTrue(any("escape" in e.lower() for e in sym_doc["errors"]))

    def test_03_sync_mode_pass_fail_and_timeout(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-sync")
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V1": {
                        "mode": "sync",
                        "command": py_cmd("print('sync-pass-marker')"),
                        "timeoutSeconds": 30,
                    },
                    "V1_FAIL": {
                        "mode": "sync",
                        "command": py_cmd("import sys; print('Error: unit test boom'); sys.exit(3)"),
                        "timeoutSeconds": 30,
                    },
                    "V1_TIMEOUT": {
                        "mode": "sync",
                        "command": py_cmd("import time; time.sleep(15)"),
                        "timeoutSeconds": 0.4,
                    },
                },
            },
        )

        passed, _ = self.run_json("submit", "--profile", "V1", "--repo", str(repo), expected_code=0)
        self.assertEqual(passed["state"], "passed")
        self.assertEqual(passed["executor"], "sync")
        self.assertEqual(passed["evidence_trust"], "local_dev")
        self.assertIn("sync-pass-marker", Path(passed["log_path"]).read_text(encoding="utf-8"))

        failed, proc_fail = self.run_json("submit", "--profile", "V1_FAIL", "--repo", str(repo), expected_code=None)
        self.assertNotEqual(proc_fail.returncode, 0)
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(failed["exit_code"], 3)
        logs, _ = self.run_json("logs", failed["job_id"], "--repo", str(repo), expected_code=0)
        self.assertTrue(any("unit test boom" in line for line in logs["error_summary_lines"]))

        t0 = time.monotonic()
        timed, proc_to = self.run_json("submit", "--profile", "V1_TIMEOUT", "--repo", str(repo), expected_code=None)
        elapsed = time.monotonic() - t0
        self.assertNotEqual(proc_to.returncode, 0)
        self.assertEqual(timed["state"], "timeout")
        self.assertLess(elapsed, 8.0)

    def test_project_v1_gate(self) -> None:
        repo = init_git_repo(self.sandbox / "gate")
        profiles = {"heavy": {"tier": "V3", "configured": False}}
        config = {"schemaVersion": 1, "profiles": profiles}

        def gate(expected_success):
            write_verify_config(repo, config)
            result = self.run_cli("check-v1", "--repo", str(repo))
            self.assertEqual(result.returncode == 0, expected_success, result.stderr)

        gate(False)
        profiles["fast-check"] = {"configured": False, "command": []}
        gate(False)
        profiles["fast-check"] = {"command": ["echo", "Replace with real V1 fast check (<=60s)"]}
        gate(False)
        profiles["fast-check"]["command"] = py_cmd("open('ran', 'a').write('a')")
        profiles["app-fast"] = {"tier": "V1", "configured": False}
        gate(False)
        self.assertFalse((repo / "ran").exists())
        profiles["app-fast"] = {"tier": "V1", "command": py_cmd("raise SystemExit(7)")}
        gate(False)
        self.assertEqual((repo / "ran").read_text(), "a")
        profiles["app-fast"]["command"] = py_cmd("open('ran', 'a').write('b')")
        gate(True)
        self.assertEqual((repo / "ran").read_text(), "aab")

    def test_v1_enforces_synchronous_mode_and_time_budget(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-v1")
        command = py_cmd("print('fast check passed')")
        for name, fields in (("fast-check", {"tier": "V1"}), ("V1_FAST", {})):
            config = {"schemaVersion": 1, "profiles": {name: {**fields, "command": command}}}
            with self.subTest(profile=name):
                write_verify_config(repo, config)
                passed, _ = self.run_json("submit", "--profile", name, "--repo", str(repo))
                self.assertEqual((passed["state"], passed["executor"]), ("passed", "sync"))
                with contextlib.closing(sqlite3.connect(str(verify_mod.db_file_path(self.state_dir)))) as conn:
                    timeout = conn.execute(
                        "SELECT timeout_seconds FROM queue_jobs WHERE job_id = ?", (passed["job_id"],)
                    ).fetchone()
                self.assertEqual(timeout, (60.0,))

                overridden, _ = self.run_json(
                    "submit", "--profile", name, "--mode", "async", "--repo", str(repo), expected_code=1
                )
                self.assertIn("V1", overridden["error"])

                for invalid in ({"mode": "async"}, {"timeoutSeconds": 61}):
                    config["profiles"][name] = {**fields, "command": command, **invalid}
                    write_verify_config(repo, config)
                    invalid_profile, _ = self.run_json(
                        "submit", "--profile", name, "--repo", str(repo), expected_code=1
                    )
                    self.assertIn("V1", invalid_profile["error"])

    def test_04_non_invasive_dirty_worktree_and_unborn_head_snapshot(self) -> None:
        repo = init_git_repo(
            self.sandbox / "repo-dirty",
            files={
                ".gitignore": "ignored.log\nforced.cfg\n",
                "tracked_mod.txt": "base-mod\n",
                "tracked_staged.txt": "base-staged\n",
                "tracked_del.txt": "base-del\n",
                "tracked_rm.txt": "base-rm\n",
            },
        )
        # Force-added ignored new file and a staged deletion must both be reflected in the snapshot.
        (repo / "forced.cfg").write_text("forced-content\n", encoding="utf-8")
        run_git(repo, "add", "-f", "forced.cfg")
        run_git(repo, "rm", "-q", "tracked_rm.txt")
        # Create dirty working tree with modified, staged-divergent, untracked, deleted, and ignored files.
        (repo / "tracked_mod.txt").write_text("worktree-mod-content\n", encoding="utf-8")
        (repo / "tracked_staged.txt").write_text("staged-only-version\n", encoding="utf-8")
        run_git(repo, "add", "tracked_staged.txt")
        (repo / "tracked_staged.txt").write_text("worktree-after-stage-version\n", encoding="utf-8")
        (repo / "new_staged.txt").write_text("new-staged-file\n", encoding="utf-8")
        run_git(repo, "add", "new_staged.txt")
        (repo / "untracked.txt").write_text("brand-new-untracked\n", encoding="utf-8")
        (repo / "tracked_del.txt").unlink()
        (repo / "ignored.log").write_text("must-not-snapshot\n", encoding="utf-8")

        inspect_code = (
            "from pathlib import Path; import json; "
            "out = {"
            "'tracked_mod': Path('tracked_mod.txt').read_text().strip(), "
            "'tracked_staged': Path('tracked_staged.txt').read_text().strip(), "
            "'new_staged': Path('new_staged.txt').read_text().strip(), "
            "'untracked': Path('untracked.txt').read_text().strip(), "
            "'del_exists': Path('tracked_del.txt').exists(), "
            "'ignored_exists': Path('ignored.log').exists(), "
            "'forced': Path('forced.cfg').read_text().strip() if Path('forced.cfg').exists() else None, "
            "'rm_exists': Path('tracked_rm.txt').exists()"
            "}; print('SNAP_JSON:' + json.dumps(out, sort_keys=True))"
        )
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {"V2": {"mode": "async", "command": py_cmd(inspect_code)}},
            },
        )

        # Capture exact pre-submit git state.
        head_before = run_git(repo, "rev-parse", "HEAD").stdout
        status_before = run_git(repo, "status", "--porcelain").stdout
        diff_before = run_git(repo, "diff").stdout
        cached_before = run_git(repo, "diff", "--cached").stdout
        index_hash_before = hashlib.sha256((repo / ".git" / "index").read_bytes()).hexdigest()

        sub, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        self.assertTrue(sub["durable"])
        self.assertEqual(sub["evidence_trust"], "local_dev")
        waited, _ = self.run_json("wait", sub["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(waited["state"], "passed")
        wait_for_worker_idle(self.state_dir, sub["repo_id"])

        # Verify snapshot captured working tree accurately.
        log_text = Path(waited["log_path"]).read_text(encoding="utf-8")
        marker = [ln for ln in log_text.splitlines() if ln.startswith("SNAP_JSON:")][-1]
        snap_obs = json.loads(marker[len("SNAP_JSON:"):])
        self.assertEqual(snap_obs["tracked_mod"], "worktree-mod-content")
        self.assertEqual(snap_obs["tracked_staged"], "worktree-after-stage-version")
        self.assertEqual(snap_obs["new_staged"], "new-staged-file")
        self.assertEqual(snap_obs["untracked"], "brand-new-untracked")
        self.assertFalse(snap_obs["del_exists"])
        self.assertFalse(snap_obs["ignored_exists"])
        self.assertEqual(snap_obs["forced"], "forced-content")
        self.assertFalse(snap_obs["rm_exists"])

        # Dev worktree HEAD, index, diffs, and status MUST be 100% untouched!
        self.assertEqual(run_git(repo, "rev-parse", "HEAD").stdout, head_before)
        self.assertEqual(run_git(repo, "status", "--porcelain").stdout, status_before)
        self.assertEqual(run_git(repo, "diff").stdout, diff_before)
        self.assertEqual(run_git(repo, "diff", "--cached").stdout, cached_before)
        self.assertEqual(
            hashlib.sha256((repo / ".git" / "index").read_bytes()).hexdigest(),
            index_hash_before,
        )

        # Unborn HEAD (0 commits) MUST also snapshot and execute cleanly.
        unborn = init_git_repo(self.sandbox / "repo-unborn", initial_commit=False)
        (unborn / "seed.txt").write_text("unborn-seed\n", encoding="utf-8")
        write_verify_config(
            unborn,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V2": {
                        "mode": "async",
                        "command": py_cmd("from pathlib import Path; assert Path('seed.txt').read_text().strip() == 'unborn-seed'; print('UNBORN_OK')"),
                    }
                },
            },
        )
        unborn_status_before = run_git(unborn, "status", "--porcelain").stdout
        sub_u, _ = self.run_json("submit", "--profile", "V2", "--repo", str(unborn), expected_code=0)
        wait_u, _ = self.run_json("wait", sub_u["job_id"], "--repo", str(unborn), expected_code=0)
        self.assertEqual(wait_u["state"], "passed")
        wait_for_worker_idle(self.state_dir, sub_u["repo_id"])
        self.assertIn("UNBORN_OK", Path(wait_u["log_path"]).read_text(encoding="utf-8"))
        # Still unborn HEAD!
        self.assertNotEqual(run_git(unborn, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode, 0)
        self.assertEqual(run_git(unborn, "status", "--porcelain").stdout, unborn_status_before)

    def test_rebuild_missing_slot_preserves_unmounted_worktree(self) -> None:
        repo = init_git_repo(self.sandbox / "repo")
        external = self.sandbox / "external"
        run_git(repo, "worktree", "add", "--detach", str(external))
        external.rename(self.sandbox / "offline")
        slot = self.state_dir / "slot"
        commit = run_git(repo, "rev-parse", "HEAD").stdout.strip()
        for attempt in range(2):
            verify_mod.prepare_sticky_slot(slot, repo / ".git", commit, [], self.state_dir / "hooks")
            self.assertEqual(run_git(slot, "rev-parse", "HEAD").stdout.strip(), commit)
            if not attempt:
                slot.rename(self.state_dir / "offline-slot")
        paths = run_git(repo, "worktree", "list", "--porcelain").stdout.splitlines()
        self.assertIn(f"worktree {external.as_posix()}", paths)
        self.assertEqual(paths.count(f"worktree {slot.as_posix()}"), 1)

    def test_snapshot_uses_current_tracking_and_worktree_content(self) -> None:
        repo = init_git_repo(
            self.sandbox / "repo-index",
            files={"local.cfg": "original\n", "run.sh": "original\n"},
        )
        run_git(repo, "rm", "--cached", "local.cfg")
        (repo / ".gitignore").write_text("*.cfg\n", encoding="utf-8")
        (repo / "local.cfg").write_text("local only\n", encoding="utf-8")
        (repo / "sample[1].cfg").write_text("tracked\n", encoding="utf-8")
        (repo / "sample1.cfg").write_text("ignored\n", encoding="utf-8")
        replaced = repo / "file.cfg"
        replaced.write_text("tracked\n", encoding="utf-8")
        run_git(repo, "--literal-pathspecs", "add", "-f", "sample[1].cfg", "file.cfg")
        replaced.unlink()
        replaced.mkdir()
        (replaced / "nested.txt").write_text("ignored\n", encoding="utf-8")

        run_git(repo, "config", "core.filemode", "false")
        run_git(repo, "update-index", "--chmod=+x", "run.sh")
        run_git(repo, "update-index", "--assume-unchanged", "run.sh")
        (repo / "run.sh").write_text("worktree\n", encoding="utf-8")
        if os.name != "nt":
            (repo / "line\rbreak.cfg").write_text("tracked\n", encoding="utf-8")
            run_git(repo, "add", "-f", "line\rbreak.cfg")

        tree, _ = verify_mod.snapshot_tree_non_invasive(repo, self.state_dir / "hooks")
        names = run_git(repo, "ls-tree", "-r", "--name-only", tree).stdout.splitlines()
        self.assertNotIn("local.cfg", names)
        self.assertNotIn("sample1.cfg", names)
        self.assertNotIn("file.cfg/nested.txt", names)
        self.assertIn("sample[1].cfg", names)
        self.assertTrue(run_git(repo, "ls-tree", tree, "run.sh").stdout.startswith("100755 "))
        self.assertEqual(run_git(repo, "show", f"{tree}:run.sh").stdout, "worktree\n")
        if os.name != "nt":
            self.assertEqual(run_git(repo, "show", f"{tree}:line\rbreak.cfg").stdout, "tracked\n")

    def test_05_snapshot_immutability_after_edits_and_worktree_removal(self) -> None:
        main_repo = init_git_repo(self.sandbox / "repo-imm", files={"marker.txt": "base\n"})
        wt1 = self.sandbox / "repo-imm-wt1"
        run_git(main_repo, "worktree", "add", "-b", "feat-wt1", str(wt1))

        gate = self.sandbox / "imm-gate.txt"
        started = self.sandbox / "imm-started.txt"
        code = (
            "import time\n"
            "from pathlib import Path\n"
            f"Path({str(started)!r}).write_text('started', encoding='utf-8')\n"
            "deadline = time.monotonic() + 20\n"
            f"while not Path({str(gate)!r}).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.05)\n"
            "print('MARKER:' + Path('marker.txt').read_text(encoding='utf-8').strip())\n"
        )
        (wt1 / "marker.txt").write_text("snap-v1-immutable\n", encoding="utf-8")
        write_verify_config(
            wt1,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {"V2": {"mode": "async", "command": py_cmd(code)}},
            },
        )

        sub, _ = self.run_json("submit", "--profile", "V2", "--repo", str(wt1), expected_code=0)
        # Immediately mutate wt1 and then remove wt1 entirely!
        (wt1 / "marker.txt").write_text("mutated-after-submit\n", encoding="utf-8")
        run_git(main_repo, "worktree", "remove", "--force", str(wt1))
        self.assertFalse(wt1.exists())

        # Release gate so the slot job finishes.
        gate.write_text("go", encoding="utf-8")
        waited, _ = self.run_json("wait", sub["job_id"], "--repo", str(main_repo), expected_code=0)
        self.assertEqual(waited["state"], "passed")
        wait_for_worker_idle(self.state_dir, sub["repo_id"])
        self.assertIn("MARKER:snap-v1-immutable", Path(waited["log_path"]).read_text(encoding="utf-8"))

    def test_06_idempotency_dedup_force_and_retry_after_failure(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-idem", files={"a.txt": "v1\n"})
        gate = self.sandbox / "idem-gate.txt"
        environment = self.sandbox / "runtime-state.txt"
        environment.write_text("valid", encoding="utf-8")
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V2": {
                        "mode": "async",
                        "command": py_cmd(
                            "import sys; from pathlib import Path; "
                            f"sys.exit(Path({str(environment)!r}).read_text() != 'valid')"
                        ),
                    },
                    "V2_FAIL": {"mode": "async", "command": py_cmd("import sys; print('Error: fail'); sys.exit(1)")},
                    "V2_SLOW": {
                        "mode": "async",
                        "command": py_cmd(
                            f"import time; from pathlib import Path; "
                            f"d = time.monotonic() + 20\n"
                            f"while not Path({str(gate)!r}).exists() and time.monotonic() < d: time.sleep(0.05)"
                        ),
                    },
                },
            },
        )

        # A successful result is not reusable when external build inputs change.
        j1, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        self.assertFalse(j1["deduplicated"])
        self.run_json("wait", j1["job_id"], "--repo", str(repo), expected_code=0)

        environment.write_text("invalid", encoding="utf-8")
        j2, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        self.assertFalse(j2["deduplicated"])
        self.assertNotEqual(j2["job_id"], j1["job_id"])
        self.assertEqual(j2["tree_hash"], j1["tree_hash"])
        self.run_json("wait", j2["job_id"], "--repo", str(repo), expected_code=1)

        environment.write_text("valid", encoding="utf-8")
        j3, _ = self.run_json("submit", "--profile", "V2", "--force", "--repo", str(repo), expected_code=0)
        self.assertFalse(j3["deduplicated"])
        self.assertNotEqual(j3["job_id"], j1["job_id"])
        self.run_json("wait", j3["job_id"], "--repo", str(repo), expected_code=0)

        # Failed job -> repeat submit WITHOUT --force MUST create a new retry job.
        jf1, _ = self.run_json("submit", "--profile", "V2_FAIL", "--repo", str(repo), expected_code=0)
        self.run_json("wait", jf1["job_id"], "--repo", str(repo), expected_code=1)
        jf2, _ = self.run_json("submit", "--profile", "V2_FAIL", "--repo", str(repo), expected_code=0)
        self.assertFalse(jf2["deduplicated"])
        self.assertNotEqual(jf2["job_id"], jf1["job_id"])
        self.run_json("wait", jf2["job_id"], "--repo", str(repo), expected_code=1)

        # Active (queued/running) job -> repeat submit deduplicates.
        js1, _ = self.run_json("submit", "--profile", "V2_SLOW", "--repo", str(repo), expected_code=0)
        js2, _ = self.run_json("submit", "--profile", "V2_SLOW", "--repo", str(repo), expected_code=0)
        self.assertTrue(js2["deduplicated"])
        self.assertEqual(js2["job_id"], js1["job_id"])
        gate.write_text("go", encoding="utf-8")
        self.run_json("wait", js1["job_id"], "--repo", str(repo), expected_code=0)
        wait_for_worker_idle(self.state_dir, j1["repo_id"])

    def test_07_same_worktree_latest_wins_isolation(self) -> None:
        main_repo = init_git_repo(self.sandbox / "repo-lw", files={"f.txt": "0\n"})
        wt2 = self.sandbox / "repo-lw-wt2"
        run_git(main_repo, "worktree", "add", "-b", "wt2-branch", str(wt2))

        gate1 = self.sandbox / "lw-gate1.txt"
        started1 = self.sandbox / "lw-started1.txt"
        cfg = {
            "schemaVersion": 1,
            "executor": {"type": "local-slot"},
            "profiles": {
                "V2": {
                    "mode": "async",
                    "command": py_cmd(
                        "import time\n"
                        "from pathlib import Path\n"
                        "val = Path('f.txt').read_text(encoding='utf-8').strip()\n"
                        "if val == 'run1':\n"
                        f"    Path({str(started1)!r}).write_text('yes', encoding='utf-8')\n"
                        "    d = time.monotonic() + 20\n"
                        f"    while not Path({str(gate1)!r}).exists() and time.monotonic() < d:\n"
                        "        time.sleep(0.05)\n"
                        "print('DONE:' + val)\n"
                    ),
                },
                "V3": {"mode": "async", "command": py_cmd("print('V3-OK')")},
            },
        }
        write_verify_config(main_repo, cfg)
        write_verify_config(wt2, cfg)

        # Job 1: running on main_repo V2.
        (main_repo / "f.txt").write_text("run1\n", encoding="utf-8")
        j1, _ = self.run_json("submit", "--profile", "V2", "--repo", str(main_repo), expected_code=0)
        deadline = time.monotonic() + 15.0
        while not started1.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started1.exists(), "Job 1 did not start in time")

        # Job 2: queued on main_repo V2 (will be superseded by Job 5).
        (main_repo / "f.txt").write_text("run2\n", encoding="utf-8")
        j2, _ = self.run_json("submit", "--profile", "V2", "--repo", str(main_repo), expected_code=0)

        # Job 3: queued on main_repo V3 (different profile -> MUST survive!).
        j3, _ = self.run_json("submit", "--profile", "V3", "--repo", str(main_repo), expected_code=0)

        # Job 4: queued on wt2 V2 (different linked worktree -> MUST survive!).
        (wt2 / "f.txt").write_text("wt2-val\n", encoding="utf-8")
        j4, _ = self.run_json("submit", "--profile", "V2", "--repo", str(wt2), expected_code=0)
        self.assertEqual(j4["repo_id"], j1["repo_id"])
        self.assertNotEqual(j4["worktree_id"], j1["worktree_id"])

        # Job 5: queued on main_repo V2 -> supersedes ONLY Job 2!
        (main_repo / "f.txt").write_text("run5\n", encoding="utf-8")
        j5, _ = self.run_json("submit", "--profile", "V2", "--repo", str(main_repo), expected_code=0)

        # Inspect states before releasing Job 1.
        s1, _ = self.run_json("status", j1["job_id"], "--repo", str(main_repo))
        s2, _ = self.run_json("status", j2["job_id"], "--repo", str(main_repo))
        s3, _ = self.run_json("status", j3["job_id"], "--repo", str(main_repo))
        s4, _ = self.run_json("status", j4["job_id"], "--repo", str(wt2))
        s5, _ = self.run_json("status", j5["job_id"], "--repo", str(main_repo))

        self.assertEqual(s1["state"], "running")
        self.assertEqual(s2["state"], "superseded")
        self.assertEqual(s3["state"], "queued")
        self.assertEqual(s4["state"], "queued")
        self.assertEqual(s5["state"], "queued")

        # Reverting to the running tree coalesces Job 1 and still supersedes Job 5.
        (main_repo / "f.txt").write_text("run1\n", encoding="utf-8")
        latest, _ = self.run_json("submit", "--profile", "V2", "--repo", str(main_repo))
        self.assertTrue(latest["deduplicated"])
        self.assertEqual(latest["job_id"], j1["job_id"])
        superseded, _ = self.run_json("status", j5["job_id"], "--repo", str(main_repo))
        self.assertEqual(superseded["state"], "superseded")

        gate1.write_text("go", encoding="utf-8")
        for jid in (j1["job_id"], j3["job_id"], j4["job_id"]):
            w, _ = self.run_json("wait", jid, "--repo", str(main_repo), expected_code=0)
            self.assertEqual(w["state"], "passed")
        wait_for_worker_idle(self.state_dir, j1["repo_id"])

    def test_08_five_concurrent_submits_serial_drain_and_clean_exit(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-conc")
        trace_file = self.sandbox / "serial-trace.log"

        profiles: Dict[str, Any] = {}
        for i in range(1, 6):
            pname = f"P{i}"
            code = (
                f"import time; from pathlib import Path; "
                f"tf = Path({str(trace_file)!r}); "
                f"open(tf, 'a', encoding='utf-8').write('START:{pname}\\n'); "
                f"time.sleep(0.08); "
                f"open(tf, 'a', encoding='utf-8').write('END:{pname}\\n')"
            )
            profiles[pname] = {"mode": "async", "command": py_cmd(code)}
        write_verify_config(repo, {"schemaVersion": 1, "executor": {"type": "local-slot"}, "profiles": profiles})

        t0 = time.monotonic()

        def _submit(pname: str) -> Dict[str, Any]:
            data, _ = self.run_json("submit", "--profile", pname, "--repo", str(repo), expected_code=0)
            return data

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            futs = [pool.submit(_submit, f"P{i}") for i in range(1, 6)]
            submitted = [f.result() for f in futs]
        submit_elapsed = time.monotonic() - t0
        self.assertLess(submit_elapsed, 15.0, "Concurrent submits blocked unexpectedly")

        for item in submitted:
            self.assertTrue(item["durable"])
        for item in submitted:
            w, _ = self.run_json("wait", item["job_id"], "--repo", str(repo), expected_code=0)
            self.assertEqual(w["state"], "passed")

        # Worker MUST exit cleanly leaving lock free.
        wait_for_worker_idle(self.state_dir, submitted[0]["repo_id"], timeout=10.0)

        # Trace MUST be strictly serial (START:X immediately followed by END:X).
        events = trace_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(events), 10, f"Unexpected trace events: {events}")
        for idx in range(0, 10, 2):
            self.assertTrue(events[idx].startswith("START:"), events)
            self.assertEqual(events[idx + 1], "END:" + events[idx].split(":", 1)[1], events)

        listed, _ = self.run_json("list", "--repo", str(repo), "--limit", "10", expected_code=0)
        self.assertGreaterEqual(listed["count"], 5)

    def test_09_sticky_slot_cache_preservation_and_stray_cleanup(self) -> None:
        repo = init_git_repo(
            self.sandbox / "repo-cache",
            files={".gitignore": "ignored_cache/\n", "ver.txt": "1\n"},
        )
        job_code = (
            "from pathlib import Path\n"
            "ver = Path('ver.txt').read_text().strip()\n"
            "if ver == '1':\n"
            "    Path('ignored_cache').mkdir(exist_ok=True)\n"
            "    Path('ignored_cache/obj.bin').write_text('keep-ignored')\n"
            "    Path('preserved_cache/sub').mkdir(parents=True, exist_ok=True)\n"
            "    Path('preserved_cache/sub/dep.bin').write_text('keep-preserved')\n"
            "    Path('stray_file.tmp').write_text('remove-me')\n"
            "    Path('stray_dir').mkdir(exist_ok=True)\n"
            "    Path('stray_dir/junk.txt').write_text('remove-me')\n"
            "elif ver == '2':\n"
            "    assert Path('ignored_cache/obj.bin').read_text() == 'keep-ignored', 'ignored cache lost'\n"
            "    assert Path('preserved_cache/sub/dep.bin').read_text() == 'keep-preserved', 'preserved cache lost'\n"
            "    assert not Path('stray_file.tmp').exists(), 'stray_file not cleaned'\n"
            "    assert not Path('stray_dir').exists(), 'stray_dir not cleaned'\n"
            "    print('CACHE_AND_CLEAN_OK')\n"
        )
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot", "preserveUntrackedPaths": ["preserved_cache"]},
                "profiles": {"V2": {"mode": "async", "command": py_cmd(job_code)}},
            },
        )

        j1, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        w1, _ = self.run_json("wait", j1["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(w1["state"], "passed")

        (repo / "ver.txt").write_text("2\n", encoding="utf-8")
        j2, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        w2, _ = self.run_json("wait", j2["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(w2["state"], "passed")
        self.assertIn("CACHE_AND_CLEAN_OK", Path(w2["log_path"]).read_text(encoding="utf-8"))
        wait_for_worker_idle(self.state_dir, j1["repo_id"])

    def test_10_dirty_tracked_after_build_flag(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-dirty-build", files={"app.txt": "clean-src\n"})
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V2_MUTATE": {
                        "mode": "async",
                        "command": py_cmd("from pathlib import Path; Path('app.txt').write_text('mutated-in-build\\n')"),
                    },
                    "V2_CLEAN": {
                        "mode": "async",
                        "command": py_cmd("from pathlib import Path; assert Path('app.txt').read_text().strip() == 'clean-src'"),
                    },
                },
            },
        )

        j1, _ = self.run_json("submit", "--profile", "V2_MUTATE", "--repo", str(repo), expected_code=0)
        w1, _ = self.run_json("wait", j1["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(w1["state"], "passed")
        self.assertTrue(w1["dirty_tracked_after_build"])
        self.assertEqual((repo / "app.txt").read_text(encoding="utf-8"), "clean-src\n")

        j2, _ = self.run_json("submit", "--profile", "V2_CLEAN", "--repo", str(repo), expected_code=0)
        w2, _ = self.run_json("wait", j2["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(w2["state"], "passed")
        self.assertFalse(w2["dirty_tracked_after_build"])
        wait_for_worker_idle(self.state_dir, j1["repo_id"])

    def test_11_crash_recovery_orphan_running_job_and_stale_index_lock(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-crash")
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V2": {"mode": "async", "command": py_cmd("from pathlib import Path; print(Path.cwd().name)")}
                },
            },
        )
        # Run Job 1 so slot-1 exists, then wait until worker exits cleanly.
        j1, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        self.run_json("wait", j1["job_id"], "--repo", str(repo), expected_code=0)
        wait_for_worker_idle(self.state_dir, j1["repo_id"])

        # A crashed worker may leave a live child holding locks in the old slot.
        slot_dir = verify_mod.slot_dir_path(self.state_dir, j1["repo_id"])
        slot_git_dir = verify_mod.resolve_slot_git_dir(slot_dir)
        self.assertIsNotNone(slot_git_dir)
        assert slot_git_dir is not None
        stale_lock = slot_git_dir / "index.lock"
        stale_lock.write_text("stale", encoding="utf-8")
        child = subprocess.Popen(py_cmd("import time; time.sleep(30)"), cwd=str(slot_dir))

        def stop_child() -> None:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)

        self.addCleanup(stop_child)

        orphan_id = "job-orphan-crashed-001"
        conn = sqlite3.connect(str(verify_mod.db_file_path(self.state_dir)))
        try:
            now = verify_mod.utc_now_iso()
            repo_ident = verify_mod.discover_repo(str(repo))
            conn.execute(
                """
                INSERT INTO queue_jobs (
                    job_id, repo_id, worktree_id, repo_root, git_common_dir,
                    profile, mode, executor, state, durable, evidence_trust,
                    idempotency_key, child_pid, created_at, started_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'V2', 'async', 'local-slot', 'running', 1, 'local_dev',
                          'orphan-key', ?, ?, ?, ?)
                """,
                (
                    orphan_id,
                    repo_ident.repo_id,
                    repo_ident.worktree_id,
                    str(repo_ident.repo_root),
                    str(repo_ident.git_common_dir),
                    child.pid,
                    now,
                    now,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        st, _ = self.run_json("status", orphan_id, "--repo", str(repo), expected_code=0)
        self.assertEqual(st["state"], "interrupted")
        self.assertIn("unexpectedly", st["error_summary"])
        self.assertIsNone(child.poll())
        self.assertEqual(stale_lock.read_text(encoding="utf-8"), "stale")

        # The next job gets a distinct absolute path even while that child is alive.
        j2, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        w2, _ = self.run_json("wait", j2["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(w2["state"], "passed")
        next_slot = verify_mod.slot_dir_path(self.state_dir, j1["repo_id"], generation=2)
        self.assertTrue(next_slot.is_dir())
        self.assertEqual(Path(w2["log_path"]).read_text(encoding="utf-8").strip(), next_slot.name)
        self.assertIsNone(child.poll())
        self.assertEqual(stale_lock.read_text(encoding="utf-8"), "stale")
        wait_for_worker_idle(self.state_dir, j1["repo_id"])

    def test_12_cancel_queued_and_running_and_wait_exit_codes(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-cancel")
        started = self.sandbox / "cancel-started.txt"
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V2_LONG": {
                        "mode": "async",
                        "command": py_cmd(
                            f"import time; from pathlib import Path; "
                            f"Path({str(started)!r}).write_text('running'); time.sleep(30)"
                        ),
                    },
                    "V2_QUEUED": {"mode": "async", "command": py_cmd("print('never-runs')")},
                    "V2_PASS": {"mode": "async", "command": py_cmd("print('wait-pass')")},
                    "V2_FAIL": {"mode": "async", "command": py_cmd("import sys; sys.exit(4)")},
                    "V2_TIMEOUT": {
                        "mode": "async",
                        "command": py_cmd("import time; time.sleep(15)"),
                        "timeoutSeconds": 0.4,
                    },
                },
            },
        )

        j_run, _ = self.run_json("submit", "--profile", "V2_LONG", "--repo", str(repo), expected_code=0)
        deadline = time.monotonic() + 15.0
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started.exists())

        j_q, _ = self.run_json("submit", "--profile", "V2_QUEUED", "--repo", str(repo), expected_code=0)

        # Queued job cancels directly without --force.
        cq, _ = self.run_json("cancel", j_q["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(cq["state"], "cancelled")

        # Running job rejected without --force.
        cr_no_force, _ = self.run_json("cancel", j_run["job_id"], "--repo", str(repo), expected_code=1)
        self.assertIn("--force", cr_no_force["error"])
        st_still, _ = self.run_json("status", j_run["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(st_still["state"], "running")

        # Running job terminates cleanly with --force.
        cr_force, _ = self.run_json("cancel", j_run["job_id"], "--force", "--repo", str(repo), expected_code=0)
        self.assertEqual(cr_force["state"], "cancelled")
        wait_for_worker_idle(self.state_dir, j_run["repo_id"], timeout=10.0)

        # wait exit code: 0 on passed, non-zero on failed.
        jp, _ = self.run_json("submit", "--profile", "V2_PASS", "--repo", str(repo), expected_code=0)
        wp, _ = self.run_json("wait", jp["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(wp["state"], "passed")
        self.assertTrue(verify_mod.slot_dir_path(self.state_dir, j_run["repo_id"], generation=2).is_dir())

        jf, _ = self.run_json("submit", "--profile", "V2_FAIL", "--repo", str(repo), expected_code=0)
        wf, proc_f = self.run_json("wait", jf["job_id"], "--repo", str(repo), expected_code=None)
        self.assertNotEqual(proc_f.returncode, 0)
        self.assertEqual(wf["state"], "failed")

        # A timed-out build also gives the next job a fresh slot.
        timed, _ = self.run_json("submit", "--profile", "V2_TIMEOUT", "--repo", str(repo))
        wt, _ = self.run_json("wait", timed["job_id"], "--repo", str(repo), expected_code=1)
        self.assertEqual(wt["state"], "timeout")
        recovered, _ = self.run_json("submit", "--profile", "V2_PASS", "--repo", str(repo))
        self.run_json("wait", recovered["job_id"], "--repo", str(repo))
        self.assertTrue(verify_mod.slot_dir_path(self.state_dir, j_run["repo_id"], generation=3).is_dir())
        wait_for_worker_idle(self.state_dir, j_run["repo_id"])

    def _attach_mock_github_remote(self, repo: Path, bare_remote: Path) -> None:
        url = "https://ci.example.invalid/owner/repo.git"
        local_url = bare_remote.as_uri()
        run_git(repo, "remote", "add", "origin", url)
        run_git(repo, "config", "--local", "--add", f"url.{local_url}.insteadOf", url)
        self.assertEqual(run_git(repo, "remote", "get-url", "origin").stdout.strip(), local_url)

    def _create_mock_gh(self, mock_state_file: Path) -> Tuple[Path, str]:
        bin_dir = self.sandbox / "mock-bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        impl_path = bin_dir / "mock_gh_impl.py"
        impl_path.write_text(
            """import datetime, json, os, subprocess, sys
from pathlib import Path

state_file = Path(os.environ["MOCK_GH_STATE_FILE"])
state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {"next_id": 1000}
state.setdefault("dispatches", [])
state.setdefault("runs", [])

args = sys.argv[1:]
if args == ["--version"]:
    print("gh version 2.94.0 (mock)")
    sys.exit(0)
if "--repo" not in args or args[args.index("--repo") + 1] != "ci.example.invalid/owner/repo":
    print("expected --repo ci.example.invalid/owner/repo", file=sys.stderr)
    sys.exit(2)
original_args = args[:]
repo_arg = args.index("--repo")
del args[repo_arg:repo_arg + 2]

if args[:2] == ["workflow", "run"]:
    if state.get("fail_dispatch"):
        print("simulated gh workflow run failure", file=sys.stderr)
        sys.exit(1)
    wf = args[2]
    ref = ""
    if "--ref" in args:
        ref = args[args.index("--ref") + 1]
    inputs = {}
    idx = 0
    while idx < len(args):
        if args[idx] == "-f" and idx + 1 < len(args):
            k, _, v = args[idx + 1].partition("=")
            inputs[k] = v
            idx += 2
        else:
            idx += 1
    state["next_id"] += 1
    run_id = state["next_id"]
    rev_target = ref or "HEAD"
    rev_proc = subprocess.run(["git", "rev-parse", "--verify", "-q", rev_target], capture_output=True, text=True)
    head_sha = rev_proc.stdout.strip() if rev_proc.returncode == 0 else subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    run = {
        "databaseId": run_id,
        "workflow": wf,
        "ref": ref,
        "event": "workflow_dispatch",
        "headSha": head_sha,
        "createdAt": now,
        "status": "in_progress",
        "conclusion": "",
        "url": f"https://ci.example.invalid/owner/repo/actions/runs/{run_id}",
        "polls": 0,
        "log": f"ci log for run {run_id}\\nALL TESTS PASSED\\n",
        "auto_complete_after": state.get("auto_complete_after", 1),
        "target_conclusion": state.get("profile_conclusions", {}).get(inputs.get("profile"), "success"),
    }
    state["dispatches"].append({"workflow": wf, "ref": ref, "run_id": run_id, "inputs": inputs, "argv": original_args})
    state["runs"].insert(0, run)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    if not state.get("omit_run_url"):
        print(run["url"])
    sys.exit(0)

if args[:2] == ["run", "view"]:
    rid = int(args[2])
    run = next((r for r in state["runs"] if r["databaseId"] == rid), None)
    if run is None:
        print("run not found", file=sys.stderr)
        sys.exit(1)
    if "--log-failed" in args:
        if run.get("conclusion") == "failure":
            print(run["log"])
            sys.exit(0)
        sys.exit(1)
    if "--log" in args:
        print(run["log"])
        sys.exit(0)
    if state.get("fail_views", 0) > 0:
        state["fail_views"] -= 1
        state_file.write_text(json.dumps(state), encoding="utf-8")
        print("simulated transient gh run view failure", file=sys.stderr)
        sys.exit(1)
    run["polls"] += 1
    if run["status"] != "completed" and run["polls"] >= run.get("auto_complete_after", 1):
        run["status"] = "completed"
        run["conclusion"] = run.get("target_conclusion", "success")
    state_file.write_text(json.dumps(state), encoding="utf-8")
    fields = args[args.index("--json") + 1].split(",")
    print(json.dumps({field: run[field] for field in fields}))
    sys.exit(0)

if args[:2] == ["run", "cancel"]:
    rid = int(args[2])
    run = next((r for r in state["runs"] if r["databaseId"] == rid), None)
    if run is None:
        print("run not found", file=sys.stderr)
        sys.exit(1)
    run["status"] = "completed"
    run["conclusion"] = "cancelled"
    state_file.write_text(json.dumps(state), encoding="utf-8")
    print(f"Cancelled run {rid}")
    sys.exit(0)

print(f"Unsupported mock gh args: {args}", file=sys.stderr)
sys.exit(2)
""",
            encoding="utf-8",
        )
        if os.name == "nt":
            wrapper = bin_dir / "gh.cmd"
            wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{impl_path}" %*\r\n', encoding="utf-8")
        else:
            wrapper = bin_dir / "gh"
            wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{impl_path}" "$@"\n', encoding="utf-8")
            os.chmod(wrapper, 0o755)
        new_path = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
        return bin_dir, new_path

    def test_wait_rejects_nonfinite_durations(self) -> None:
        for flag in ("--poll-interval", "--timeout"):
            for value in ("nan", "inf"):
                with self.subTest(flag=flag, value=value):
                    err, _ = self.run_json("wait", "unused", flag, value, expected_code=2)
                    self.assertIn(flag, err["error"])

    def test_13_ci_executor_github_actions_and_command_provider(self) -> None:
        bare_remote = self.sandbox / "origin.git"
        bare_remote.mkdir()
        run_git(bare_remote, "init", "--bare", "-b", "main")

        repo = init_git_repo(self.sandbox / "repo-ci", files={"src.txt": "v1\n"})
        self._attach_mock_github_remote(repo, bare_remote)

        mock_state = self.sandbox / "mock-gh-state.json"
        mock_state.write_text(json.dumps({"next_id": 500, "dispatches": [], "auto_complete_after": 2}), encoding="utf-8")
        _, path_with_mock_gh = self._create_mock_gh(mock_state)
        ci_env = {"PATH": path_with_mock_gh, "MOCK_GH_STATE_FILE": str(mock_state), "GIT_ALLOW_PROTOCOL": "file"}

        # Start with local-slot config, commit & push, verify local-slot works.
        local_cfg = {
            "schemaVersion": 1,
            "executor": {"type": "local-slot"},
            "profiles": {
                "V2": {
                    "mode": "async",
                    "command": py_cmd("print('local-v2-ok')"),
                }
            },
        }
        write_verify_config(repo, local_cfg)
        run_git(repo, "add", "-A")
        run_git(repo, "commit", "-m", "add local verify config")
        run_git(repo, "push", "-u", "origin", "main")

        j_local, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        self.assertEqual(j_local["evidence_trust"], "local_dev")
        self.run_json("wait", j_local["job_id"], "--repo", str(repo), expected_code=0)
        wait_for_worker_idle(self.state_dir, j_local["repo_id"])

        # Switch ONLY executor config to ci-dispatch (github-actions) — zero CLI/profile changes!
        gh_cfg = {
            "schemaVersion": 1,
            "executor": {
                "type": "ci-dispatch",
                "ci": {
                    "provider": "github-actions",
                    "cliBinary": "gh",
                    "workflow": "verify.yml",
                    "requireCleanPushed": True,
                },
            },
            "profiles": local_cfg["profiles"],
        }
        write_verify_config(repo, gh_cfg)

        # Doctor passes with mock gh on PATH, fails if cliBinary missing.
        doc_ok, _ = self.run_json("doctor", "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.assertTrue(doc_ok["ok"])
        self.assertTrue(doc_ok["ci_cli_ok"])

        bad_bin_cfg = json.loads(json.dumps(gh_cfg))
        bad_bin_cfg["executor"]["ci"]["cliBinary"] = "nonexistent-ci-binary-xyz"
        write_verify_config(repo, bad_bin_cfg)
        doc_bad, _ = self.run_json("doctor", "--repo", str(repo), env_extra=ci_env, expected_code=1)
        self.assertFalse(doc_bad["ci_cli_ok"])
        write_verify_config(repo, gh_cfg)

        # Dirty working tree MUST fail closed (no dispatch recorded).
        err_dirty, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), env_extra=ci_env, expected_code=1)
        self.assertIn("dirty", err_dirty["error"].lower())
        self.assertEqual(len(json.loads(mock_state.read_text(encoding="utf-8"))["dispatches"]), 0)

        # Committed but NOT pushed MUST fail closed!
        run_git(repo, "add", "-A")
        run_git(repo, "commit", "-m", "switch to ci-dispatch")
        err_unpushed, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), env_extra=ci_env, expected_code=1)
        self.assertIn("push", err_unpushed["error"].lower())
        self.assertEqual(len(json.loads(mock_state.read_text(encoding="utf-8"))["dispatches"]), 0)

        run_git(repo, "push", "origin", "main")
        run_git(repo, "config", "status.showUntrackedFiles", "no")
        untracked = repo / "new.py"
        untracked.write_text("print('untracked')\n", encoding="utf-8")
        err_untracked, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), env_extra=ci_env, expected_code=1)
        self.assertIn("dirty", err_untracked["error"].lower())
        self.assertEqual(json.loads(mock_state.read_text(encoding="utf-8"))["dispatches"], [])
        untracked.unlink()

        # Clean pushed tree -> dispatch succeeds with remote_ci_trusted!
        j_ci, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.assertTrue(j_ci["durable"])
        self.assertEqual(j_ci["executor"], "ci-dispatch")
        self.assertEqual(j_ci["evidence_trust"], "remote_ci_trusted")
        self.assertEqual(j_ci["state"], "queued")
        self.assertEqual(j_ci["remote_run_id"], "501")

        # Status verifies the captured run ID and SHA before reporting its state.
        st_ci, _ = self.run_json("status", j_ci["job_id"], "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.assertEqual(st_ci["remote_run_id"], "501")
        self.assertEqual(st_ci["state"], "running")
        self.assertIn("runs/501", st_ci["remote_url"])

        # Wait polls until passed with remote_ci_trusted, riding out transient gh failures.
        flaky_state = json.loads(mock_state.read_text(encoding="utf-8"))
        flaky_state["fail_views"] = 2
        mock_state.write_text(json.dumps(flaky_state), encoding="utf-8")
        w_ci, _ = self.run_json(
            "wait", j_ci["job_id"], "--poll-interval", "0.05", "--repo", str(repo), env_extra=ci_env, expected_code=0
        )
        self.assertEqual(w_ci["state"], "passed")
        self.assertEqual(w_ci["evidence_trust"], "remote_ci_trusted")

        # Logs fetches mock gh run view --log output.
        logs_ci, _ = self.run_json("logs", j_ci["job_id"], "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.assertTrue(any("ALL TESTS PASSED" in ln for ln in logs_ci["lines"]))

        # Cancel a running GitHub Actions job with --force.
        st_data = json.loads(mock_state.read_text(encoding="utf-8"))
        st_data["auto_complete_after"] = 99
        mock_state.write_text(json.dumps(st_data), encoding="utf-8")
        j_ci2, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.assertFalse(j_ci2["deduplicated"])
        self.assertEqual(j_ci2["remote_run_id"], "502")
        self.run_json("status", j_ci2["job_id"], "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.run_json("cancel", j_ci2["job_id"], "--repo", str(repo), env_extra=ci_env, expected_code=1)
        c_ci2, _ = self.run_json("cancel", j_ci2["job_id"], "--force", "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.assertEqual(c_ci2["state"], "cancelled")

        # Generic command provider test (GitLab/Jenkins/Buildkite adapter).
        cmd_state = self.sandbox / "mock-cmd-ci.json"
        cmd_runner = self.sandbox / "mock_cmd_ci.py"
        cmd_runner.write_text(
            """import json, os, sys
from pathlib import Path

sf = Path(os.environ["MOCK_CMD_CI_STATE"])
st = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {"seq": 0, "runs": {}}
action = sys.argv[1]
if action == "dispatch":
    job_id, profile, tree_hash, repo_root = sys.argv[2:6]
    st["seq"] += 1
    rid = f"ext-{st['seq']}"
    st["runs"][rid] = {
        "job_id": job_id, "profile": profile, "tree_hash": tree_hash, "repo_root": repo_root,
        "polls": 0, "state": "running", "url": f"https://runner.invalid/{rid}",
        "finish_on_poll": st.get("finish_on_poll", 2),
    }
    sf.write_text(json.dumps(st), encoding="utf-8")
    print(json.dumps({"run_id": rid, "url": st["runs"][rid]["url"]}))
elif action == "poll":
    if os.environ.get("MOCK_POLL_STALL"):
        import time
        time.sleep(3)
    rid = sys.argv[2]
    r = st["runs"][rid]
    r["polls"] += 1
    if r["state"] != "cancelled" and r["polls"] >= r["finish_on_poll"]:
        r["state"] = "passed"
    sf.write_text(json.dumps(st), encoding="utf-8")
    print(json.dumps({"state": r["state"], "url": r["url"], "summary": "cmd-ok"}))
elif action == "cancel":
    rid = sys.argv[2]
    st["runs"][rid]["state"] = "cancelled"
    sf.write_text(json.dumps(st), encoding="utf-8")
    print("cancelled")
elif action == "logs":
    rid = sys.argv[2]
    print(f"command-provider-log for {rid}")
""",
            encoding="utf-8",
        )
        cmd_cfg = {
            "schemaVersion": 1,
            "executor": {
                "type": "ci-dispatch",
                "ci": {
                    "provider": "command",
                    "dispatchCommand": [sys.executable, str(cmd_runner), "dispatch", "{job_id}", "{profile}", "{tree_hash}", "{repo_root}"],
                    "pollCommand": [sys.executable, str(cmd_runner), "poll", "{run_id}"],
                    "cancelCommand": [sys.executable, str(cmd_runner), "cancel", "{run_id}"],
                    "logsCommand": [sys.executable, str(cmd_runner), "logs", "{run_id}"],
                },
            },
            "profiles": {"V2": {"mode": "async", "command": py_cmd("print('unused-locally')")}},
        }
        write_verify_config(repo, cmd_cfg)
        cmd_env = {"MOCK_CMD_CI_STATE": str(cmd_state)}

        j_cmd, _ = self.run_json("submit", "--profile", "V2", "--force", "--repo", str(repo), env_extra=cmd_env, expected_code=0)
        self.assertEqual(j_cmd["evidence_trust"], "remote_ci_trusted")
        self.assertEqual(j_cmd["remote_run_id"], "ext-1")

        # A short wait must neither busy-poll nor start a second query at the deadline.
        timed, _ = self.run_json(
            "wait", j_cmd["job_id"], "--poll-interval", "0.01", "--timeout", "1",
            "--repo", str(repo), env_extra=cmd_env, expected_code=124,
        )
        self.assertTrue(timed["wait_timed_out"])
        self.assertEqual(timed["state"], "running")
        self.assertEqual(json.loads(cmd_state.read_text())["runs"]["ext-1"]["polls"], 1)

        w_cmd, _ = self.run_json(
            "wait", j_cmd["job_id"], "--poll-interval", "0.05", "--repo", str(repo), env_extra=cmd_env, expected_code=0
        )
        self.assertEqual(w_cmd["state"], "passed")
        self.assertEqual(w_cmd["evidence_trust"], "remote_ci_trusted")

        logs_cmd, _ = self.run_json("logs", j_cmd["job_id"], "--repo", str(repo), env_extra=cmd_env, expected_code=0)
        self.assertTrue(any("command-provider-log for ext-1" in ln for ln in logs_cmd["lines"]))

        # Cancel on command provider.
        cur_cmd_st = json.loads(cmd_state.read_text(encoding="utf-8"))
        cur_cmd_st["finish_on_poll"] = 99
        cmd_state.write_text(json.dumps(cur_cmd_st), encoding="utf-8")
        j_cmd2, _ = self.run_json("submit", "--profile", "V2", "--force", "--repo", str(repo), env_extra=cmd_env, expected_code=0)
        started = time.monotonic()
        stalled, _ = self.run_json(
            "wait", j_cmd2["job_id"], "--timeout", "0.4", "--repo", str(repo),
            env_extra={**cmd_env, "MOCK_POLL_STALL": "1"}, expected_code=124,
        )
        self.assertLess(time.monotonic() - started, 3)
        self.assertTrue(stalled["wait_timed_out"])
        c_cmd2, _ = self.run_json("cancel", j_cmd2["job_id"], "--force", "--repo", str(repo), env_extra=cmd_env, expected_code=0)
        self.assertEqual(c_cmd2["state"], "cancelled")

    def _create_exec_script(self, directory: Path, base_name: str, marker: str) -> str:
        directory.mkdir(parents=True, exist_ok=True)
        py_impl = directory / f"{base_name}_impl.py"
        py_impl.write_text(f"print({marker!r})\n", encoding="utf-8")
        if os.name == "nt":
            wrapper = directory / f"{base_name}.cmd"
            wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{py_impl}" %*\r\n', encoding="utf-8")
            return f"{base_name}.cmd"
        wrapper = directory / base_name
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py_impl}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)
        return base_name

    def test_14_fast_exiting_commands_and_relative_cwd_and_profile_path_override(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-exec-res")
        custom_bin = self.sandbox / "custom-tool-bin"
        tool_name = self._create_exec_script(custom_bin, "custom_verify_tool", "CUSTOM_PATH_OK")
        sub_dir = repo / "apps" / "sub"
        rel_name = self._create_exec_script(sub_dir, "local_check", "REL_CWD_OK")
        run_git(repo, "add", "-A")
        run_git(repo, "commit", "-m", "add sub app script")

        custom_path = str(custom_bin) + os.pathsep + os.environ.get("PATH", "")
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V1_FAST": {"mode": "sync", "command": py_cmd("import sys; sys.exit(0)")},
                    "V2_FAST": {"mode": "async", "command": py_cmd("import sys; sys.exit(0)")},
                    "V1_PATH": {
                        "mode": "sync",
                        "command": [tool_name],
                        "env": {"PATH": custom_path},
                    },
                    "V2_PATH": {
                        "mode": "async",
                        "command": [tool_name],
                        "env": {"PATH": custom_path},
                    },
                    "V1_REL": {
                        "mode": "sync",
                        "cwd": "apps/sub",
                        "command": [f"./{rel_name}"],
                    },
                    "V2_REL": {
                        "mode": "async",
                        "cwd": "apps/sub",
                        "command": [f"./{rel_name}"],
                    },
                },
            },
        )

        # Rapid fast-exiting commands in sync & async modes must never hit getpgid ProcessLookupError.
        for _ in range(4):
            s_fast, _ = self.run_json("submit", "--profile", "V1_FAST", "--repo", str(repo), expected_code=0)
            self.assertEqual(s_fast["state"], "passed")
        for _ in range(4):
            a_fast, _ = self.run_json("submit", "--profile", "V2_FAST", "--force", "--repo", str(repo), expected_code=0)
            w_fast, _ = self.run_json("wait", a_fast["job_id"], "--repo", str(repo), expected_code=0)
            self.assertEqual(w_fast["state"], "passed")

        # profile.env["PATH"] override works in both sync & async modes.
        sp, _ = self.run_json("submit", "--profile", "V1_PATH", "--repo", str(repo), cwd=self.sandbox, expected_code=0)
        self.assertEqual(sp["state"], "passed")
        self.assertIn("CUSTOM_PATH_OK", Path(sp["log_path"]).read_text(encoding="utf-8"))

        ap, _ = self.run_json("submit", "--profile", "V2_PATH", "--repo", str(repo), cwd=self.sandbox, expected_code=0)
        wp, _ = self.run_json("wait", ap["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(wp["state"], "passed")
        self.assertIn("CUSTOM_PATH_OK", Path(wp["log_path"]).read_text(encoding="utf-8"))

        # Relative ./script inside sub-app cwd resolves against run_cwd (not caller/worker CWD).
        sr, _ = self.run_json("submit", "--profile", "V1_REL", "--repo", str(repo), cwd=self.sandbox, expected_code=0)
        self.assertEqual(sr["state"], "passed")
        self.assertIn("REL_CWD_OK", Path(sr["log_path"]).read_text(encoding="utf-8"))

        ar, _ = self.run_json("submit", "--profile", "V2_REL", "--repo", str(repo), cwd=self.sandbox, expected_code=0)
        wr, _ = self.run_json("wait", ar["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(wr["state"], "passed")
        self.assertIn("REL_CWD_OK", Path(wr["log_path"]).read_text(encoding="utf-8"))
        wait_for_worker_idle(self.state_dir, ar["repo_id"])

    def test_15_orphan_running_recovery_on_submit_and_idle_queued_cancel(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-wedge")
        sentinel = self.sandbox / "must-not-run.txt"
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V2": {"mode": "async", "command": py_cmd("print('unwedged-ok')")},
                    "V2_SENTINEL": {
                        "mode": "async",
                        "command": py_cmd(f"from pathlib import Path; Path({str(sentinel)!r}).write_text('ran')"),
                    },
                },
            },
        )
        # Ensure DB exists via doctor.
        self.run_json("doctor", "--repo", str(repo), expected_code=0)
        repo_ident = verify_mod.discover_repo(str(repo))
        hooks_dir = verify_mod.ensure_empty_hooks_dir(self.state_dir)
        tree_hash, _ = verify_mod.snapshot_tree_non_invasive(repo_ident.repo_root, hooks_dir)
        exact_idem_key = verify_mod.make_idempotency_key(
            repo_ident.repo_id, repo_ident.worktree_id, tree_hash, "V2", "local-slot"
        )

        def _insert_row(job_id: str, profile: str, state: str, idem_key: str, cmd: List[str]) -> None:
            conn = sqlite3.connect(str(verify_mod.db_file_path(self.state_dir)))
            try:
                now = verify_mod.utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO queue_jobs (
                        job_id, repo_id, worktree_id, repo_root, git_common_dir,
                        profile, mode, executor, state, durable, evidence_trust,
                        idempotency_key, command_json, created_at, started_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'async', 'local-slot', ?, 1, 'local_dev',
                              ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        repo_ident.repo_id,
                        repo_ident.worktree_id,
                        str(repo_ident.repo_root),
                        str(repo_ident.git_common_dir),
                        profile,
                        state,
                        idem_key,
                        json.dumps(cmd),
                        now,
                        now if state == "running" else "",
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        # 1) Orphaned 'running' row with EXACT idempotency_key -> submit (without --force) recovers & runs!
        _insert_row("job-orphan-submit-1", "V2", "running", exact_idem_key, py_cmd("print('dead')"))
        j1, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
        self.assertFalse(j1["deduplicated"])
        self.assertNotEqual(j1["job_id"], "job-orphan-submit-1")
        w1, _ = self.run_json("wait", j1["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(w1["state"], "passed")
        wait_for_worker_idle(self.state_dir, repo_ident.repo_id)
        orphan1_st, _ = self.run_json("status", "job-orphan-submit-1", "--repo", str(repo), expected_code=0)
        self.assertEqual(orphan1_st["state"], "interrupted")

        # 2) Second orphaned 'running' row -> submit --force also recovers & runs!
        _insert_row("job-orphan-submit-2", "V2", "running", exact_idem_key, py_cmd("print('dead')"))
        j2, _ = self.run_json("submit", "--profile", "V2", "--force", "--repo", str(repo), expected_code=0)
        self.assertFalse(j2["deduplicated"])
        self.assertNotEqual(j2["job_id"], "job-orphan-submit-2")
        w2, _ = self.run_json("wait", j2["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(w2["state"], "passed")
        wait_for_worker_idle(self.state_dir, repo_ident.repo_id)

        # 3) cancel --force on already-passed job MUST fail with non-zero exit code.
        self.run_json("cancel", j2["job_id"], "--force", "--repo", str(repo), expected_code=1)

        # 4) cancel on queued job when worker is idle MUST NOT spawn a worker or execute it!
        _insert_row(
            "job-idle-queued-cancel",
            "V2_SENTINEL",
            "queued",
            "idle-queued-key",
            py_cmd(f"from pathlib import Path; Path({str(sentinel)!r}).write_text('ran')"),
        )
        cancelled, _ = self.run_json("cancel", "job-idle-queued-cancel", "--repo", str(repo), expected_code=0)
        self.assertEqual(cancelled["state"], "cancelled")
        time.sleep(0.2)
        self.assertFalse(sentinel.exists(), "cancel spawned worker and executed queued job!")
        wait_for_worker_idle(self.state_dir, repo_ident.repo_id)

    def test_16_keep_snapshots_pruning_wait_timeout_relative_state_dir_and_bad_repo(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-prune", files={"n.txt": "0\n"})
        gate = self.sandbox / "prune-gate.txt"
        started = self.sandbox / "prune-started.txt"
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot", "keepSnapshots": 2},
                "profiles": {
                    "V2": {"mode": "async", "command": py_cmd("print('prune-ok')")},
                    "V2_GATE": {
                        "mode": "async",
                        "command": py_cmd(
                            "import time\n"
                            "from pathlib import Path\n"
                            f"Path({str(started)!r}).write_text('go')\n"
                            "d = time.monotonic() + 20\n"
                            f"while not Path({str(gate)!r}).exists() and time.monotonic() < d:\n"
                            "    time.sleep(0.05)\n"
                        ),
                    },
                },
            },
        )

        # Run 5 distinct completed snapshots with keepSnapshots=2.
        for i in range(1, 6):
            (repo / "n.txt").write_text(f"{i}\n", encoding="utf-8")
            j, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), expected_code=0)
            w, _ = self.run_json("wait", j["job_id"], "--repo", str(repo), expected_code=0)
            self.assertEqual(w["state"], "passed")
        wait_for_worker_idle(self.state_dir, j["repo_id"])

        refs_after = [
            ln.strip()
            for ln in run_git(repo, "for-each-ref", "--format=%(refname)", "refs/verification/snapshots/").stdout.splitlines()
            if ln.strip()
        ]
        self.assertEqual(len(refs_after), 2, f"Expected 2 kept snapshots, got {refs_after}")

        # Submit gated job and verify wait --timeout returns exit 124 + wait_timed_out=True,
        # while its active snapshot ref is preserved!
        (repo / "n.txt").write_text("gated\n", encoding="utf-8")
        jg, _ = self.run_json("submit", "--profile", "V2_GATE", "--repo", str(repo), expected_code=0)
        deadline = time.monotonic() + 15.0
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started.exists())

        wt_data, _ = self.run_json(
            "wait", jg["job_id"], "--timeout", "0.3", "--poll-interval", "0.05", "--repo", str(repo), expected_code=124
        )
        self.assertTrue(wt_data["wait_timed_out"])
        self.assertEqual(wt_data["state"], "running")

        gate.write_text("release", encoding="utf-8")
        w_done, _ = self.run_json("wait", jg["job_id"], "--repo", str(repo), expected_code=0)
        self.assertEqual(w_done["state"], "passed")
        wait_for_worker_idle(self.state_dir, jg["repo_id"])

        # Relative executor.stateDir inside repo MUST be rejected even when caller cwd is outside repo.
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot", "stateDir": ".local-verify-state"},
                "profiles": {"V1": {"mode": "sync", "command": py_cmd("print('x')")}},
            },
        )
        rel_doc, _ = self.run_json(
            "doctor", "--repo", str(repo), cwd=self.sandbox, use_default_state_dir=False, expected_code=1
        )
        self.assertFalse(rel_doc["state_dir_safe"])
        self.run_json(
            "submit", "--profile", "V1", "--repo", str(repo), cwd=self.sandbox, use_default_state_dir=False, expected_code=1
        )

        # Explicit invalid --repo MUST fail closed on lookup commands (status/list/logs/cancel/wait).
        non_git = self.sandbox / "not-a-repo"
        non_git.mkdir()
        missing_dir = self.sandbox / "does-not-exist-repo"
        for bad_target in (non_git, missing_dir):
            self.run_cli("status", jg["job_id"], "--repo", str(bad_target), expected_code=1)
            self.run_cli("list", "--repo", str(bad_target), expected_code=1)
            self.run_cli("logs", jg["job_id"], "--repo", str(bad_target), expected_code=1)
            self.run_cli("cancel", jg["job_id"], "--repo", str(bad_target), expected_code=1)
            self.run_cli("wait", jg["job_id"], "--repo", str(bad_target), expected_code=1)

    def test_17_ci_github_actions_binds_each_dispatch_and_cleans_failed_snapshots(self) -> None:
        bare_remote = self.sandbox / "origin-ci2.git"
        bare_remote.mkdir()
        run_git(bare_remote, "init", "--bare", "-b", "main")

        repo = init_git_repo(self.sandbox / "repo-ci2", files={"app.txt": "v1\n"})
        self._attach_mock_github_remote(repo, bare_remote)

        gh_cfg = {
            "schemaVersion": 1,
            "executor": {
                "type": "ci-dispatch",
                "ci": {
                    "provider": "github-actions",
                    "cliBinary": "gh",
                    "workflow": "verify.yml",
                    "requireCleanPushed": True,
                    "inputs": {"profile": "{profile}", "tree": "{tree_hash}"},
                },
            },
            "profiles": {
                name: {"mode": "async", "command": py_cmd("print('unused')")}
                for name in ("web-heavy", "ios-heavy")
            },
        }
        write_verify_config(repo, gh_cfg)
        run_git(repo, "add", "-A")
        run_git(repo, "commit", "-m", "init ci2")
        run_git(repo, "push", "-u", "origin", "main")
        mock_state = self.sandbox / "mock-gh2-state.json"
        mock_state.write_text(
            json.dumps({"next_id": 800, "profile_conclusions": {"web-heavy": "failure"}}),
            encoding="utf-8",
        )
        _, path_with_mock_gh = self._create_mock_gh(mock_state)
        ci_env = {"PATH": path_with_mock_gh, "MOCK_GH_STATE_FILE": str(mock_state), "GIT_ALLOW_PROTOCOL": "file"}

        def submit(profile: str, *, expected_code: int = 0) -> Dict[str, Any]:
            job, _ = self.run_json("submit", "--profile", profile, "--repo", str(repo),
                                   env_extra=ci_env, expected_code=expected_code)
            return job

        # Both profiles use the same SHA and workflow. The later success cannot mask the earlier failure.
        web = submit("web-heavy")
        ios = submit("ios-heavy")
        self.assertEqual(web["tree_hash"], ios["tree_hash"])
        for job, run_id, state, code in ((web, "801", "failed", 1), (ios, "802", "passed", 0)):
            self.assertEqual(job["remote_run_id"], run_id)
            result, _ = self.run_json("wait", job["job_id"], "--repo", str(repo),
                                      env_extra=ci_env, expected_code=code)
            self.assertEqual((result["remote_run_id"], result["state"]), (run_id, state))

        dispatch_state = json.loads(mock_state.read_text(encoding="utf-8"))
        self.assertEqual(
            [call["inputs"] for call in dispatch_state["dispatches"]],
            [{"profile": job["profile"], "tree": job["tree_hash"]} for job in (web, ios)],
        )

        # A result associated with a guessed run ID by an older verifier cannot satisfy wait.
        with contextlib.closing(sqlite3.connect(str(verify_mod.db_file_path(self.state_dir)))) as conn, conn:
            conn.execute("UPDATE queue_jobs SET ci_config_json = ? WHERE job_id = ?",
                         ('{"provider":"github-actions","workflow":"verify.yml"}', ios["job_id"]))
        legacy, _ = self.run_json("wait", ios["job_id"], "--repo", str(repo), env_extra=ci_env, expected_code=1)
        self.assertEqual((legacy["state"], legacy["evidence_trust"]), ("interrupted", "remote_ci_unverified"))

        wrong = submit("ios-heavy")
        dispatch_state = json.loads(mock_state.read_text(encoding="utf-8"))
        dispatch_state["runs"][0]["headSha"] = "0" * 40
        mock_state.write_text(json.dumps(dispatch_state), encoding="utf-8")
        rejected, _ = self.run_json("wait", wrong["job_id"], "--repo", str(repo),
                                    env_extra=ci_env, expected_code=1)
        self.assertIn("commit", rejected["error"])
        rejected_status, _ = self.run_json("wait", wrong["job_id"], "--repo", str(repo),
                                           env_extra=ci_env, expected_code=1)
        self.assertEqual((rejected_status["state"], rejected_status["evidence_trust"]),
                         ("interrupted", "remote_ci_unverified"))
        retried = submit("ios-heavy")
        self.assertNotEqual(retried["job_id"], wrong["job_id"])
        self.run_json("wait", retried["job_id"], "--repo", str(repo), env_extra=ci_env, expected_code=0)

        # A successful dispatch without a permalink is ambiguous and must never trigger discovery or retry.
        before = json.loads(mock_state.read_text(encoding="utf-8"))
        before["omit_run_url"] = True
        mock_state.write_text(json.dumps(before), encoding="utf-8")
        ambiguous = submit("web-heavy", expected_code=1)
        self.assertIn("error", ambiguous)
        after = json.loads(mock_state.read_text(encoding="utf-8"))
        self.assertEqual(len(after["dispatches"]), len(before["dispatches"]) + 1)
        after.pop("omit_run_url")
        mock_state.write_text(json.dumps(after), encoding="utf-8")

        # Now test pushSnapshot: true — dedup must NOT push, and dispatch failure must clean BOTH local and remote refs!
        snap_cfg = {
            "schemaVersion": 1,
            "executor": {
                "type": "ci-dispatch",
                "ci": {
                    "provider": "github-actions",
                    "cliBinary": "gh",
                    "workflow": "verify.yml",
                    "pushSnapshot": True,
                },
            },
            "profiles": {"V2": {"mode": "async", "command": py_cmd("print('unused')")}},
        }
        write_verify_config(repo, snap_cfg)
        (repo / "app.txt").write_text("dirty-for-push-snapshot\n", encoding="utf-8")

        def _remote_snap_refs() -> List[str]:
            out = run_git(bare_remote, "for-each-ref", "--format=%(refname)", "refs/verification/snapshots/").stdout
            return [ln.strip() for ln in out.splitlines() if ln.strip()]

        def _local_snap_refs() -> List[str]:
            out = run_git(repo, "for-each-ref", "--format=%(refname)", "refs/verification/snapshots/").stdout
            return [ln.strip() for ln in out.splitlines() if ln.strip()]

        js1, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.assertFalse(js1["deduplicated"])
        remote_refs_1 = _remote_snap_refs()
        self.assertEqual(remote_refs_1, [js1["snapshot_ref"]])

        # Repeat submit on identical dirty tree -> deduplicated, NO new remote snapshot ref pushed!
        js2, _ = self.run_json("submit", "--profile", "V2", "--repo", str(repo), env_extra=ci_env, expected_code=0)
        self.assertTrue(js2["deduplicated"])
        self.assertEqual(js2["job_id"], js1["job_id"])
        self.assertEqual(_remote_snap_refs(), remote_refs_1)

        # Submit on a new dirty tree when gh workflow run fails -> MUST clean up BOTH local AND remote snapshot refs!
        (repo / "app.txt").write_text("dirty-for-fail-push\n", encoding="utf-8")
        st_fail = json.loads(mock_state.read_text(encoding="utf-8"))
        st_fail["fail_dispatch"] = True
        mock_state.write_text(json.dumps(st_fail), encoding="utf-8")
        self.run_json("submit", "--profile", "V2", "--repo", str(repo), env_extra=ci_env, expected_code=1)
        self.assertEqual(_remote_snap_refs(), remote_refs_1, "Leaked remote snapshot ref after dispatch failure!")
        self.assertEqual(_local_snap_refs(), remote_refs_1, "Leaked local snapshot ref after dispatch failure!")

        # The same snapshot must remain available if GitHub accepted a dispatch but omitted its URL.
        st_fail.pop("fail_dispatch")
        st_fail["omit_run_url"] = True
        mock_state.write_text(json.dumps(st_fail), encoding="utf-8")
        submit("V2", expected_code=1)
        remote_refs = _remote_snap_refs()
        self.assertEqual(len(remote_refs), len(remote_refs_1) + 1)
        self.assertEqual(_local_snap_refs(), remote_refs)
        dispatches = json.loads(mock_state.read_text(encoding="utf-8"))["dispatches"]
        self.assertIn(dispatches[-1]["ref"], set(remote_refs) - set(remote_refs_1))

    def _cli_env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env[verify_mod.STATE_DIR_ENV] = str(self.state_dir)
        return env

    def test_18_sync_runs_in_same_worktree_are_serialized(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-sync-lock")
        linked = self.sandbox / "repo-sync-linked"
        run_git(repo, "worktree", "add", "--detach", str(linked))
        started = self.sandbox / "sync-lock-started"
        release = self.sandbox / "sync-lock-release"
        config = write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V1": {"command": py_cmd("print('ok')")},
                    "V3": {
                        "mode": "sync",
                        "command": py_cmd(
                            "import pathlib, time\n"
                            f"pathlib.Path({str(started)!r}).touch()\n"
                            f"while not pathlib.Path({str(release)!r}).exists(): time.sleep(0.05)"
                        ),
                        "timeoutSeconds": 30,
                    }
                },
            },
        )
        shutil.copyfile(config, linked / config.name)
        first = subprocess.Popen(
            [sys.executable, str(VERIFY_SCRIPT), "submit", "--profile", "V3", "--repo", str(repo), "--json"],
            cwd=str(self.sandbox),
            env=self._cli_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 15
            while not started.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(started.exists(), "first sync run never started")
            second, _ = self.run_json(
                "submit", "--profile", "V3", "--repo", str(repo), expected_code=verify_mod.DEFERRED_EXIT_CODE
            )
            self.assertEqual(second["state"], "deferred")
            other_state, _ = self.run_json(
                "submit", "--profile", "V1", "--repo", str(repo),
                env_extra={verify_mod.STATE_DIR_ENV: str(self.sandbox / "other-state")},
                expected_code=verify_mod.DEFERRED_EXIT_CODE,
            )
            self.assertEqual(other_state["state"], "deferred")
            independent, _ = self.run_json("submit", "--profile", "V1", "--repo", str(linked))
            self.assertEqual(independent["state"], "passed")
        finally:
            release.touch()
            out, err = first.communicate(timeout=60)
        self.assertEqual(first.returncode, 0, err)
        self.assertEqual(json.loads(out)["state"], "passed")

    def test_19_concurrent_identical_ci_dispatch_runs_once(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-ci-race")
        runner = self.sandbox / "slow_dispatch.py"
        counter = self.sandbox / "dispatch-count.txt"
        runner.write_text(
            "import json, pathlib, sys, time\n"
            "action = sys.argv[1]\n"
            "if action == 'dispatch':\n"
            "    counter = pathlib.Path(sys.argv[2])\n"
            "    with counter.open('a') as fh:\n"
            "        fh.write('x\\n')\n"
            "    time.sleep(1.0)\n"
            "    n = len(counter.read_text().splitlines())\n"
            "    print(json.dumps({'run_id': f'ext-{n}', 'state': 'queued'}))\n"
            "elif action == 'poll':\n"
            "    print(json.dumps({'state': 'queued'}))\n"
            "else:\n"
            "    print(json.dumps({'ok': True}))\n",
            encoding="utf-8",
        )
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {
                    "type": "ci-dispatch",
                    "ci": {
                        "provider": "command",
                        "dispatchCommand": [sys.executable, str(runner), "dispatch", str(counter)],
                        "pollCommand": [sys.executable, str(runner), "poll", "{run_id}"],
                        "cancelCommand": [sys.executable, str(runner), "cancel", "{run_id}"],
                        "logsCommand": [sys.executable, str(runner), "logs", "{run_id}"],
                    },
                },
                "profiles": {"V2": {"mode": "async", "command": py_cmd("print('unused-locally')")}},
            },
        )
        argv = [sys.executable, str(VERIFY_SCRIPT), "submit", "--profile", "V2", "--repo", str(repo), "--json"]
        procs = [
            subprocess.Popen(argv, cwd=str(self.sandbox), env=self._cli_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for _ in range(2)
        ]
        results = [p.communicate(timeout=60) for p in procs]
        for p, (_, err) in zip(procs, results):
            self.assertEqual(p.returncode, 0, err)
        payloads = [json.loads(out) for out, _ in results]
        self.assertEqual(len(counter.read_text().splitlines()), 1)
        self.assertEqual(sorted(bool(pl["deduplicated"]) for pl in payloads), [False, True])
        self.assertEqual(payloads[0]["job_id"], payloads[1]["job_id"])

    def test_20_terminated_sync_run_stops_build_before_releasing_lock(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX termination signals only")
        repo = init_git_repo(self.sandbox / "repo-sync-term")
        pid_file = self.sandbox / "sync-term-child.pid"
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V3": {
                        "mode": "sync",
                        # The build ignores SIGTERM, so cleanup has to reach SIGKILL while a second signal arrives.
                        "command": py_cmd(
                            "import os, pathlib, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                            f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(30)"
                        ),
                        "timeoutSeconds": 60,
                    }
                },
            },
        )
        proc = subprocess.Popen(
            [sys.executable, str(VERIFY_SCRIPT), "submit", "--profile", "V3", "--repo", str(repo), "--json"],
            cwd=str(self.sandbox),
            env=self._cli_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 15
            while not (pid_file.exists() and pid_file.read_text().strip()) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(pid_file.exists(), "sync build never started")
            child_pid = int(pid_file.read_text().strip())
            proc.send_signal(signal.SIGTERM)
            time.sleep(0.3)
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
            proc.communicate(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.assertEqual(proc.returncode, 128 + signal.SIGTERM)
        self.assertFalse(
            verify_mod.is_process_alive(child_pid), "build kept running in the worktree after its lock was released"
        )

    def test_22_sync_run_keeps_ignored_sighup(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX termination signals only")
        repo = init_git_repo(self.sandbox / "repo-sync-nohup")
        started = self.sandbox / "sync-nohup-started"
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {
                    "V3": {
                        "mode": "sync",
                        "command": py_cmd(f"import pathlib, time; pathlib.Path({str(started)!r}).write_text('x'); time.sleep(1.5)"),
                        "timeoutSeconds": 30,
                    }
                },
            },
        )
        proc = subprocess.Popen(
            [sys.executable, str(VERIFY_SCRIPT), "submit", "--profile", "V3", "--repo", str(repo), "--json"],
            cwd=str(self.sandbox),
            env=self._cli_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN),  # as under nohup
        )
        deadline = time.monotonic() + 15
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started.exists(), "sync build never started")
        proc.send_signal(signal.SIGHUP)
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(json.loads(out)["state"], "passed")

    def test_23_open_db_waits_for_concurrent_schema_writer(self) -> None:
        state_dir = self.sandbox / "state-open-race"
        state_dir.mkdir()
        holder = sqlite3.connect(str(verify_mod.db_file_path(state_dir)), isolation_level=None, check_same_thread=False)
        holder.execute("CREATE TABLE IF NOT EXISTS warmup(x)")
        # Another process is mid-way through creating the schema: switching to WAL fails at once, without busy waiting.
        holder.execute("BEGIN IMMEDIATE")
        timer = threading.Timer(0.3, lambda: (holder.execute("COMMIT"), holder.close()))
        timer.start()
        try:
            conn = verify_mod.open_db(state_dir)
        finally:
            timer.join()
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        finally:
            conn.close()

    def test_21_waiter_does_not_redispatch_after_failed_ci_dispatch(self) -> None:
        repo = init_git_repo(self.sandbox / "repo-ci-fail-race")
        runner = self.sandbox / "failing_dispatch.py"
        counter = self.sandbox / "failing-dispatch-count.txt"
        runner.write_text(
            "import pathlib, sys, time\n"
            "if sys.argv[1] == 'dispatch':\n"
            "    with pathlib.Path(sys.argv[2]).open('a') as fh:\n"
            "        fh.write('x\\n')\n"
            "    time.sleep(3.0)\n"
            "    sys.exit(1)\n"
            "print('{}')\n",
            encoding="utf-8",
        )
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {
                    "type": "ci-dispatch",
                    "ci": {
                        "provider": "command",
                        "dispatchCommand": [sys.executable, str(runner), "dispatch", str(counter)],
                        "pollCommand": [sys.executable, str(runner), "poll", "{run_id}"],
                        "cancelCommand": [sys.executable, str(runner), "cancel", "{run_id}"],
                        "logsCommand": [sys.executable, str(runner), "logs", "{run_id}"],
                    },
                },
                "profiles": {"V2": {"mode": "async", "command": py_cmd("print('unused-locally')")}},
            },
        )
        argv = [sys.executable, str(VERIFY_SCRIPT), "submit", "--profile", "V2", "--repo", str(repo), "--json"]
        procs = [
            subprocess.Popen(argv, cwd=str(self.sandbox), env=self._cli_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for _ in range(2)
        ]
        results = [p.communicate(timeout=60) for p in procs]
        self.assertEqual(len(counter.read_text().splitlines()), 1)
        self.assertEqual(sorted(p.returncode for p in procs), [1, verify_mod.DEFERRED_EXIT_CODE], results)
        deferred = next(json.loads(out) for p, (out, _) in zip(procs, results) if p.returncode == verify_mod.DEFERRED_EXIT_CODE)
        self.assertEqual(deferred["state"], "deferred")

    def test_doctor_validates_governance_config_modes(self):
        repo = init_git_repo(self.sandbox / "repo-gov-doctor")
        write_verify_config(
            repo,
            {
                "schemaVersion": 1,
                "executor": {"type": "local-slot"},
                "profiles": {"V1": {"tier": "V1", "mode": "sync", "configured": True, "command": py_cmd("print('ok')")}},
            },
        )
        # Legacy governance.config.json without 'governance' block defaults to personal cleanly.
        (repo / "governance.config.json").write_text(json.dumps({"schemaVersion": 1, "projectName": "Legacy"}) + "\n", encoding="utf-8")
        proc = self.run_cli("doctor", "--repo", str(repo), "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["governance"]["mode"], "personal")

        # Personal self-blocking approval emits warning, remains ok=True.
        (repo / "governance.config.json").write_text(json.dumps({
            "schemaVersion": 1,
            "governance": {
                "mode": "personal",
                "approval": {"requiredReviewers": 1, "allowSelfApproval": False, "requireCodeowners": False},
            },
        }) + "\n", encoding="utf-8")
        proc = self.run_cli("doctor", "--repo", str(repo), "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(any("self-block" in w for w in data["warnings"]), data["warnings"])

        # Invalid governance.mode fails doctor closed.
        (repo / "governance.config.json").write_text(json.dumps({
            "schemaVersion": 1,
            "governance": {"mode": "enterprise"},
        }) + "\n", encoding="utf-8")
        proc = self.run_cli("doctor", "--repo", str(repo), "--json")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertFalse(data["ok"])
        self.assertTrue(any("governance.mode" in e for e in data["errors"]), data["errors"])

        # Corrupted .claude/settings.json fails doctor closed.
        (repo / "governance.config.json").write_text(json.dumps({
            "schemaVersion": 1,
            "governance": {"mode": "personal"},
        }) + "\n", encoding="utf-8")
        (repo / ".claude").mkdir(exist_ok=True)
        (repo / ".claude" / "settings.json").write_text("{bad json", encoding="utf-8")
        proc = self.run_cli("doctor", "--repo", str(repo), "--json")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(any(".claude/settings.json" in e for e in data["errors"]), data["errors"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
