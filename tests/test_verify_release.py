import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import verify_release as release


class ReleaseTests(unittest.TestCase):
    def test_invalid_or_empty_gates_fail_before_running(self):
        for value in ("", "  ", ", ,", "0", "1,5", "abc"):
            with (
                self.subTest(value=value),
                patch.object(sys, "argv", ["verify", "--gates", value]),
                contextlib.redirect_stderr(io.StringIO()) as err,
                patch.object(release.tempfile, "mkdtemp") as make,
            ):
                self.assertEqual(release.main(), 2)
                self.assertIn("invalid --gates", err.getvalue())
                make.assert_not_called()

    def test_gate1_checks_skips_even_on_zero_exit(self):
        for pytest, summary, skipped in (
            (True, "12 passed, 2 skipped in 1.3s", True),
            (True, "1 skipped in 0.01s", True),
            (True, "12 passed in 1.3s", False),
            (False, "OK (skipped=1)", True),
            (False, "OK (skipped=2, expected failures=1)", True),
            (False, "OK", False),
        ):
            result = subprocess.CompletedProcess([], 0, summary if pytest else "", "" if pytest else summary)
            with (
                self.subTest(summary=summary),
                patch.object(release.importlib.util, "find_spec", return_value=pytest),
                patch.object(release, "run", return_value=result),
            ):
                errors = release.gate1(Path("."))
                self.assertEqual(bool(errors), skipped)
                if skipped:
                    self.assertIn(summary, errors[0])

    def test_gate1_rejects_real_unittest_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests/test_sample.py").write_text(
                "import unittest\n"
                "class Sample(unittest.TestCase):\n"
                "    def test_sample(self): self.skipTest('fixture')\n",
                encoding="utf-8",
            )
            with patch.object(release, "ROOT", root), patch.object(release.importlib.util, "find_spec", return_value=None):
                errors = release.gate1(root)
            self.assertEqual(len(errors), 1)
            self.assertIn("OK (skipped=1)", errors[0])

    def test_gate3_passes_active_python(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(release, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            release.gate3(Path(tmp))
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[cmd.index("-PythonPath") + 1], sys.executable)

    @unittest.skipUnless(os.name == "nt", "Windows installer")
    def test_relative_python_path_is_persisted_as_absolute(self):
        python = Path(sys.executable)
        with tempfile.TemporaryDirectory() as tmp:
            result = release.run([
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(release.ROOT / "install.ps1"), "-TestRoot", tmp, "-PythonPath", ".\\" + python.name,
            ], cwd=python.parent)
            self.assertEqual(result.returncode, 0, result.stderr)
            config = Path(tmp) / ".gemini/config/mcp_config.json"
            server = json.loads(config.read_text(encoding="utf-8-sig"))["mcpServers"]["multi-agent-dispatcher"]
            self.assertEqual(Path(server["command"]), python)
            for name in ("magent.cmd", "magent.ps1"):
                wrapper = Path(tmp) / ".magent/bin" / name
                self.assertIn(f'"{python}"', wrapper.read_text(encoding="utf-8-sig"))
