import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/internal"))
import claude_settings as cli


class ReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.path = self.root / ".claude/settings.local.json"
        self.path.parent.mkdir()
        self.before = (
            '{\r\n  "env":{"allow":["Bash"], "private":"SAMPLE_PRIVATE"},'
            '"n":1.12345678901234567890, "permissions": {'
            '"deny":["Bash"],"allow":["Bash(*)","Bash(git push *)","Bash(*)",'
            '"Bash(git status *)","Bash(git push origin main)"],"ask":["Bash"]}}\r\n'
        ).encode()
        self.path.write_bytes(self.before)

    def run_review(self, *args, answers=(), terminal=True):
        out = io.StringIO()
        out.isatty = lambda: terminal
        with patch.object(sys, "argv", ["gov claude", "--project", str(self.root), *args]), \
                patch.object(sys, "stdout", out), patch.object(sys, "stderr", out), \
                patch.object(sys.stdin, "isatty", return_value=terminal), \
                patch("builtins.input", side_effect=answers):
            code = cli.main()
        self.assertNotIn("SAMPLE_PRIVATE", out.getvalue())
        self.assertNotIn("git status", out.getvalue())
        return code, out.getvalue()

    def test_preview_decline_interruption_and_pipe(self):
        code, output = self.run_review()
        self.assertEqual(code, 0)
        self.assertIn("Bash(*) × 2", output)
        for answers, terminal, expected in [(["", "no"], True, 0), (["y", EOFError], True, 130),
                                              (["y", KeyboardInterrupt], True, 130), (["yes"], False, 1)]:
            self.assertEqual(self.run_review("--cleanup", answers=answers, terminal=terminal)[0], expected)
            self.assertEqual(self.path.read_bytes(), self.before)

    def test_only_selected_rules_removed_without_rewriting_other_values(self):
        self.assertEqual(self.run_review("--cleanup", answers=["y", "n"])[0], 0)
        result = self.path.read_bytes()
        self.assertIn(b'1.12345678901234567890', result)
        self.assertTrue(result.endswith(b'\r\n'))
        expected = json.loads(self.before)
        expected["permissions"]["allow"] = ["Bash(git push *)", "Bash(git status *)", "Bash(git push origin main)"]
        self.assertEqual(json.loads(result), expected)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(self.run_review("--cleanup", answers=["YES"])[0], 0)
        self.assertEqual(self.run_review("--cleanup")[0], 0)

    def test_invalid_or_ambiguous_json(self):
        for raw in [b'{"SAMPLE_PRIVATE":', b'{"permissions":{},"permissions":{}}',
                    b'{"permissions":{"allow":"Bash"}}', b'{"permissions":{"allow":[false]}}', b'{"x":NaN}']:
            self.path.write_bytes(raw)
            self.assertEqual(self.run_review("--cleanup")[0], 1)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_concurrent_change(self):
        def change(_):
            self.path.write_bytes(b'{}')
            return "y"
        self.assertEqual(self.run_review("--cleanup", answers=change)[0], 1)
        self.assertEqual(self.path.read_bytes(), b'{}')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_reject_directory_redirection(self):
        target = self.root / "other"
        self.path.parent.rename(target)
        try:
            self.path.parent.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        self.assertEqual(self.run_review("--cleanup")[0], 1)
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_user_scope_and_outside_config(self):
        with patch.object(Path, "home", return_value=self.root):
            with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.root / "custom")):
                self.assertEqual(cli.settings_path(None), self.root / "custom/settings.json")
            with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.root.parent)):
                with self.assertRaises(ValueError):
                    cli.settings_path(None)


if __name__ == "__main__":
    unittest.main()
