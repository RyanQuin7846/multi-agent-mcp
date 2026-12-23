"""Read-only Colab CU snapshot: parsing, silent degradation and caching. Never spawns the real ``colab``."""

from __future__ import annotations

import subprocess
import unittest
from unittest import mock

import server
from dispatcher import quota

IDLE = "Current balance: 200.00 compute units\nUsage rate: 0.00/hr\nActive assignments: 0\n"
BURNING = "Current balance: 200.00 compute units\nUsage rate: 1.32/hr\nActive assignments: 1\n"
WORKER_FETCHERS = ("fetch_gemini_quota", "fetch_codex_quota", "fetch_claude_quota", "fetch_deepseek_balance")


def _proc(stdout: str = "", stderr: str = "", returncode: int = 0) -> mock.Mock:
    proc = mock.Mock(returncode=returncode)
    proc.communicate.return_value = (stdout, stderr)
    return proc


class ColabFetchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.find = self.enterContext(mock.patch.object(quota, "find_executable", return_value="colab.exe"))
        self.popen = self.enterContext(mock.patch.object(quota.subprocess, "Popen", return_value=_proc(IDLE)))
        self.kill = self.enterContext(mock.patch.object(quota, "_terminate_process_tree"))

    def test_idle_is_not_burning(self) -> None:
        result = quota.fetch_colab_usage()
        self.assertEqual(
            (result["status"], result["balance"], result["usage_rate_per_hr"], result["active_assignments"]),
            ("ok", 200.0, 0.0, 0),
        )
        self.assertIs(result["burning"], False)

    def test_command_is_read_only_and_windowless(self) -> None:
        with mock.patch.object(quota, "windows_no_window_kwargs", return_value={"creationflags": 123}):
            quota.fetch_colab_usage()
        args, kwargs = self.popen.call_args
        self.assertEqual(args[0], ["colab.exe", "usage"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["creationflags"], 123)

    def test_burning_raises_warning(self) -> None:
        self.popen.return_value = _proc(BURNING)
        result = quota.fetch_colab_usage()
        self.assertEqual((result["usage_rate_per_hr"], result["active_assignments"]), (1.32, 1))
        self.assertIs(result["burning"], True)

    def test_either_signal_alone_is_burning(self) -> None:
        for output in (IDLE.replace("0.00/hr", "1.32/hr"), IDLE.replace("assignments: 0", "assignments: 1")):
            self.popen.return_value = _proc(output)
            self.assertIs(quota.fetch_colab_usage()["burning"], True, output)

    def test_not_installed(self) -> None:
        self.find.return_value = None
        self.assertEqual(quota.fetch_colab_usage()["status"], "unavailable")
        self.popen.assert_not_called()

    def test_spawn_file_not_found(self) -> None:
        self.popen.side_effect = FileNotFoundError("colab")
        self.assertEqual(quota.fetch_colab_usage()["status"], "error")

    def test_timeout_kills_process_tree(self) -> None:
        proc = _proc()
        proc.communicate.side_effect = [subprocess.TimeoutExpired("colab", 10), ("", "")]
        self.popen.return_value = proc
        result = quota.fetch_colab_usage()
        self.assertEqual(result["status"], "error")
        self.assertIn("timed out", result["error"])
        self.kill.assert_called_once_with(proc)

    def test_nonzero_exit_and_bad_output_degrade(self) -> None:
        for proc in (_proc(IDLE, returncode=1), _proc("Traceback: boom"), _proc(""), _proc(IDLE.splitlines()[0])):
            self.popen.return_value = proc
            result = quota.fetch_colab_usage()
            self.assertEqual(result["status"], "error")
            self.assertNotIn("balance", result)


class ColabServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        for name in WORKER_FETCHERS:
            self.enterContext(mock.patch.object(quota, name, return_value={"status": "ok"}))
        self.enterContext(mock.patch.object(quota, "find_executable", return_value="colab.exe"))
        self.popen = self.enterContext(mock.patch.object(quota.subprocess, "Popen", return_value=_proc(BURNING)))

    def test_cache_hit_and_force_cooldown_do_not_respawn(self) -> None:
        service = quota.QuotaService(ttl_seconds=60, min_force_interval=15)
        first = service.get_quotas()
        for again in (service.get_quotas(), service.get_quotas(force_refresh=True), service.get_cached_quotas()):
            self.assertEqual(again["colab"], first["colab"])
        self.popen.assert_called_once()

    def test_force_refresh_after_cooldown_respawns(self) -> None:
        service = quota.QuotaService(ttl_seconds=60, min_force_interval=0)
        service.get_quotas()
        service.get_quotas(force_refresh=True)
        self.assertEqual(self.popen.call_count, 2)

    def test_colab_failure_leaves_worker_quotas_intact(self) -> None:
        self.popen.side_effect = OSError("boom")
        result = quota.QuotaService().get_quotas()
        self.assertEqual(result["colab"]["status"], "error")
        for worker in ("gemini", "codex", "claude", "deepseek"):
            self.assertEqual(result[worker], {"status": "ok"})


class ColabSummaryTests(unittest.TestCase):
    def test_open_monitor_summary(self) -> None:
        burning = {"status": "ok", "balance": 200.0, "usage_rate_per_hr": 1.32, "active_assignments": 1, "burning": True}
        text = server._format_quota_summary({"quotas": {"colab": burning}})
        self.assertIn("Colab: balance=200.00 CU, rate=1.32/hr, active=1 [WARNING: burning CU]", text)
        for quotas in ({}, {"colab": {"status": "unavailable"}}):
            self.assertNotIn("Colab", server._format_quota_summary({"quotas": quotas}))


if __name__ == "__main__":
    unittest.main()
