"""Tests for Windows Job Object single-process isolation to prevent grandchild console popups."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from dispatcher import quota
from dispatcher.workers.base import _is_cmd_wrapper, run_no_child_subprocess


class TestWindowsNoPopupSubprocess(unittest.TestCase):
    def test_is_cmd_wrapper_detection(self) -> None:
        self.assertTrue(_is_cmd_wrapper(["cmd.exe", "/c", "foo.cmd"]))
        self.assertTrue(_is_cmd_wrapper([r"C:\Windows\System32\CMD.EXE", "/C", "foo.bat"]))
        self.assertFalse(_is_cmd_wrapper([r"C:\Users\Quin\AppData\Local\agy\bin\agy.EXE", "usage", "--json"]))
        self.assertFalse(_is_cmd_wrapper(["agy", "usage"]))

    def test_single_process_command_succeeds(self) -> None:
        res = run_no_child_subprocess(
            [sys.executable, "-c", 'print("ok-single")'],
            timeout=10,
        )
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout.strip(), "ok-single")

    @unittest.skipUnless(os.name == "nt", "Windows Job Object test only runs on Windows")
    def test_windows_job_object_blocks_grandchild_spawn(self) -> None:
        # Attempting to spawn a grandchild process inside the ActiveProcessLimit=1 Job Object
        # must fail at the OS kernel level (WinError 1816: ERROR_NOT_ENOUGH_QUOTA).
        script = (
            "import subprocess; "
            'subprocess.run(["cmd.exe", "/c", "echo", "SHOULD_NOT_RUN"], check=True)'
        )
        res = run_no_child_subprocess([sys.executable, "-c", script], timeout=10)
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn("SHOULD_NOT_RUN", res.stdout)
        self.assertIn("1816", res.stderr)

    @unittest.skipUnless(os.name == "nt", "cmd.exe wrapper test only runs on Windows")
    def test_cmd_wrapper_skips_active_process_limit(self) -> None:
        res = run_no_child_subprocess(["cmd.exe", "/c", "echo", "wrapper-ok"], timeout=10)
        self.assertEqual(res.returncode, 0)
        self.assertIn("wrapper-ok", res.stdout)

    def test_timeout_kills_process_and_raises(self) -> None:
        with self.assertRaises(subprocess.TimeoutExpired):
            run_no_child_subprocess(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                timeout=0.4,
            )

    def test_fetch_gemini_quota_uses_run_no_child_subprocess(self) -> None:
        payload = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "description": "Gemini 4",
                            "buckets": [
                                {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.75},
                                {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.9},
                            ],
                        }
                    ]
                },
            },
        }
        fake_cp = subprocess.CompletedProcess(
            args=["agy.EXE", "usage", "--json"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        with (
            patch.object(quota, "find_executable", return_value=r"C:\fake\agy.EXE"),
            patch.object(quota, "run_no_child_subprocess", return_value=fake_cp) as mock_run,
        ):
            res = quota.fetch_gemini_quota(timeout_seconds=7)

        mock_run.assert_called_once()
        self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 7)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["five_hour"]["remaining_percent"], 75.0)
        self.assertEqual(res["weekly"]["remaining_percent"], 90.0)

    @unittest.skipUnless(os.name == "nt", "Windows fail-closed Job Object test only runs on Windows")
    def test_fail_closed_when_job_assignment_fails(self) -> None:
        from dispatcher.workers import base as worker_base

        with patch.object(worker_base, "_assign_process_to_job", return_value=False):
            with self.assertRaises(OSError) as ctx:
                run_no_child_subprocess([sys.executable, "-c", 'print("should-never-run")'], timeout=5)
        self.assertIn("assign", str(ctx.exception).lower())

    def test_quota_service_reuses_gemini_within_long_ttl(self) -> None:
        svc = quota.QuotaService(ttl_seconds=1, min_force_interval=0, gemini_ttl_seconds=600)
        gemini_ok = {
            "status": "ok",
            "source": "agy usage --json",
            "five_hour": {"remaining_percent": 80.0, "used_percent": 20.0, "resets_at": "2099-01-01T00:00:00+00:00"},
            "weekly": {"remaining_percent": 90.0, "used_percent": 10.0, "resets_at": "2099-01-07T00:00:00+00:00"},
        }
        other_ok = {"status": "ok"}
        with (
            patch.object(quota, "fetch_gemini_quota", return_value=gemini_ok) as m_gem,
            patch.object(quota, "fetch_codex_quota", return_value=other_ok),
            patch.object(quota, "fetch_claude_quota", return_value=other_ok),
            patch.object(quota, "fetch_deepseek_balance", return_value=other_ok),
            patch.object(quota, "fetch_colab_usage", return_value=other_ok),
        ):
            svc.get_quotas(force_refresh=False)
            self.assertEqual(m_gem.call_count, 1)

            # Simulate standard 90s TTL expiry while gemini 600s TTL is still fresh
            svc._last_fetch -= 10.0
            svc.get_quotas(force_refresh=False)
            self.assertEqual(m_gem.call_count, 1)

            # Explicit manual force_refresh must still refresh gemini
            svc.get_quotas(force_refresh=True)
            self.assertEqual(m_gem.call_count, 2)

    def test_find_executable_override_unwraps_npm_shim(self) -> None:
        from dispatcher.workers import base as worker_base

        with (
            patch.dict(os.environ, {"CODEX_BIN": r"C:\fake\codex.cmd"}),
            patch.object(worker_base.Path, "exists", return_value=True),
            patch.object(worker_base, "_unwrap_windows_npm_shim", return_value=r"C:\fake\codex.exe") as m_unwrap,
        ):
            resolved = worker_base.find_executable("codex", "CODEX_BIN")
        self.assertEqual(resolved, r"C:\fake\codex.exe")
        m_unwrap.assert_called_once_with("codex", r"C:\fake\codex.cmd")


if __name__ == "__main__":
    unittest.main()
