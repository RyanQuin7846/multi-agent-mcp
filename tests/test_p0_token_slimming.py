"""P0 token-slimming / quota-guard tests: 7d thresholds (20/10), DeepSeek effort/cache fixes, Gemini orchestrator budget, slim quota_guard,
auto_downgrade bypass, open_monitor slimming, and schema/limit trims."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server as server_mod  # noqa: E402
from dispatcher import manager as manager_mod  # noqa: E402
from dispatcher import quota as quota_mod  # noqa: E402
from dispatcher.manager import DispatchManager  # noqa: E402
from dispatcher.store import TaskStore  # noqa: E402


def _claude(fh: float, wk: float) -> dict:
    return {
        "status": "ok",
        "five_hour": {"remaining_percent": fh, "resets_at": "2099-12-11T12:00:00Z"},
        "weekly": {"remaining_percent": wk, "resets_at": "2099-12-17T00:00:00Z"},
    }


def _gemini(fh: float, wk: float) -> dict:
    return {
        "status": "ok",
        "five_hour": {"remaining_percent": fh},
        "weekly": {"remaining_percent": wk},
    }


def _svc(quotas: dict) -> quota_mod.QuotaService:
    svc = quota_mod.QuotaService(ttl_seconds=600, min_force_interval=15)
    svc._cache = quotas
    svc._last_fetch = 1e18
    return svc


class TestSevenDayThresholds(unittest.TestCase):
    """7d shares the 5h auto-downgrade thresholds (20%/10%); only Gemini <25% produces a non-downgrading hint."""

    def test_defaults(self) -> None:
        for name, val in (
            ("DEFAULT_QUOTA_WARN_PERCENT", 20.0), ("DEFAULT_QUOTA_CRITICAL_PERCENT", 10.0),
            ("DEFAULT_QUOTA_WARN_PERCENT_7D", 20.0), ("DEFAULT_QUOTA_CRITICAL_PERCENT_7D", 10.0),
        ):
            self.assertEqual(getattr(quota_mod, name), val)

    def test_7d_between_20_and_35_does_not_downgrade(self) -> None:
        for wk in (34.0, 30.0, 20.0):
            g = quota_mod.evaluate_worker_quota({"claude": _claude(90, wk)}, "claude", requested_effort="high")
            self.assertEqual(g["level"], "ok", wk)
            self.assertFalse(g["auto_downgraded"])
            self.assertEqual(g["effective_effort"], "high")

    def test_7d_boundaries(self) -> None:
        ev = lambda wk: quota_mod.evaluate_worker_quota({"codex": _claude(90, wk)}, "codex")["level"]  # noqa: E731
        self.assertEqual(ev(20.0), "ok")
        self.assertEqual(ev(19.9), "warning")
        self.assertEqual(ev(10.1), "warning")
        self.assertEqual(ev(10.0), "critical")

    def test_5h_boundaries_unchanged(self) -> None:
        ev = lambda fh: quota_mod.evaluate_worker_quota({"codex": _claude(fh, 90)}, "codex")["level"]  # noqa: E731
        self.assertEqual(ev(20.0), "ok")
        self.assertEqual(ev(19.9), "warning")
        self.assertEqual(ev(10.0), "critical")

    def test_most_severe_window_wins(self) -> None:
        # 5h=18 (warning) vs 7d=8 (critical)
        g = quota_mod.evaluate_worker_quota({"claude": _claude(18, 8)}, "claude")
        self.assertEqual(g["level"], "critical")
        self.assertEqual(g["window"], "7d")

    def test_explicit_override_applies_to_both_windows(self) -> None:
        g = quota_mod.evaluate_worker_quota({"claude": _claude(90, 30)}, "claude", warn_percent=40.0, critical_percent=10.0)
        self.assertEqual(g["level"], "warning")


class TestDeepSeekWorkerFixes(unittest.TestCase):
    def _run(self, effort: str, usages: list[dict], model: str = "deepseek-flash"):
        from dispatcher.workers import deepseek_worker as dw

        payloads: list[dict] = []
        replies = iter(usages)

        def fake_chat(base_url, api_key, payload, timeout_seconds=None, **_retry_options):  # noqa: ANN001
            payloads.append(dict(payload))
            return {"choices": [{"message": {"role": "assistant", "content": "done"}}], "usage": next(replies)}

        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "k"}), mock.patch.object(
            dw, "_chat_completion", side_effect=fake_chat
        ):
            import threading

            res = dw.run_deepseek_task(
                prompt="hi", working_dir=Path(td), store=TaskStore(Path(td) / "st"), cancel_event=threading.Event(),
                model=model, reasoning_effort=effort,
            )
        return res, payloads

    def test_effort_mapping_keeps_medium(self) -> None:
        for effort, expected in (("low", "low"), ("medium", "medium"), ("high", "high"), ("max", "max"), ("xhigh", "max")):
            _, payloads = self._run(effort, [{"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}])
            self.assertEqual(payloads[0]["reasoning_effort"], expected, effort)

    def test_prompt_cache_hit_tokens_become_cached_input_tokens(self) -> None:
        res, _ = self._run(
            "high",
            [{"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050,
              "prompt_cache_hit_tokens": 900, "prompt_cache_miss_tokens": 100}],
        )
        self.assertEqual(res.usage["cached_input_tokens"], 900)
        cost = server_mod._summarize_task_cost({"worker": "deepseek", "usage": res.usage})
        self.assertEqual(cost["cache_read_tokens"], 900)
        self.assertEqual(cost["cache_hit_percent"], 90.0)
        self.assertEqual(DispatchManager._compact_usage(res.usage)["cache_read_tokens"], 900)

    def test_cached_tokens_fallbacks_and_absence(self) -> None:
        res, _ = self._run("high", [{"prompt_tokens": 10, "prompt_tokens_details": {"cached_tokens": 4}}])
        self.assertEqual(res.usage["cached_input_tokens"], 4)
        res, _ = self._run("high", [{"prompt_tokens": 10, "cached_tokens": 6}])
        self.assertEqual(res.usage["cached_input_tokens"], 6)
        res, _ = self._run("high", [{"prompt_tokens": 10, "completion_tokens": 1}])
        # Telemetry is now explicit: 0 cache hits is recorded as 0 (distinguishable from legacy records without it).
        self.assertEqual(res.usage["cached_input_tokens"], 0)


class TestOrchestratorBudgetAndGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _mgr(self, quotas: dict | None) -> DispatchManager:
        return DispatchManager(self.state, quota_service=_svc(quotas) if quotas is not None else None)

    def _seed(self, mgr: DispatchManager, task_id: str, status: str = "completed", **extra) -> None:
        mgr.store.create_task(
            task_id,
            {"worker": "claude", "label": "x", "status": status, "output": "ok", "rounds": 1, **extra},
        )

    def test_budget_line_and_low_weekly_hint(self) -> None:
        mgr = self._mgr({"gemini": _gemini(27, 19)})
        self._seed(mgr, "claude_a")
        view = mgr.check_task(task_id="claude_a")
        self.assertEqual(view["orchestrator_budget"], "Gemini 5h:27% 7d:19%")
        self.assertIn(manager_mod.GEMINI_WEEKLY_HINT, view["hint"])
        self.assertIn("<25%", view["hint"])

    def test_no_hint_when_weekly_healthy(self) -> None:
        mgr = self._mgr({"gemini": _gemini(60, 25)})
        self._seed(mgr, "claude_a")
        view = mgr.check_task(task_id="claude_a")
        self.assertEqual(view["orchestrator_budget"], "Gemini 5h:60% 7d:25%")
        self.assertNotIn("hint", view)

    def test_no_budget_without_gemini_cache_or_service(self) -> None:
        for i, quotas in enumerate((None, {}, {"gemini": {"status": "error"}})):
            mgr = DispatchManager(self.state / f"s{i}", quota_service=_svc(quotas) if quotas is not None else None)
            self._seed(mgr, "claude_a")
            view = mgr.check_task(task_id="claude_a")
            self.assertNotIn("orchestrator_budget", view)
            self.assertNotIn("hint", view)

    def test_budget_read_is_cache_only(self) -> None:
        svc = _svc({"gemini": _gemini(27, 19)})
        svc.refresh_worker_quota = lambda *a, **k: self.fail("must not refresh")  # type: ignore[assignment]
        svc.get_quotas = lambda *a, **k: self.fail("must not fetch")  # type: ignore[assignment]
        mgr = DispatchManager(self.state, quota_service=svc)
        self.assertEqual(mgr._orchestrator_budget(), ("Gemini 5h:27% 7d:19%", 19.0))

    def test_batch_check_has_budget_and_hint(self) -> None:
        mgr = self._mgr({"gemini": _gemini(50, 10)})
        self._seed(mgr, "claude_a")
        self._seed(mgr, "claude_b")
        res = mgr.check_task(task_ids=["claude_a", "claude_b"])
        self.assertEqual(res["orchestrator_budget"], "Gemini 5h:50% 7d:10%")
        self.assertIn(manager_mod.GEMINI_WEEKLY_HINT, res["hint"])
        # Per-task views stay free of the repeated budget line.
        self.assertTrue(all("orchestrator_budget" not in v for v in res["tasks"]))

    def test_quota_guard_view_is_slim(self) -> None:
        fat = {
            "level": "warning", "window": "7d", "remaining_percent": 30.0, "auto_downgraded": True,
            "message": "m", "alternative_workers": ["codex"], "suggested_model": "x", "resets_at": "t",
            "requested_model": "opus", "effective_model": "sonnet", "unknown_reason": None,
        }
        view = DispatchManager._format_task_view({"task_id": "t", "status": "completed", "quota_guard": fat})
        self.assertEqual(
            set(view["quota_guard"]),
            {"level", "window", "remaining_percent", "downgraded", "bypass", "message"},
        )
        self.assertTrue(view["quota_guard"]["downgraded"])
        self.assertFalse(view["quota_guard"]["bypass"])
        self.assertNotIn("hint", view)

    def test_bypass_recorded_when_auto_downgrade_false(self) -> None:
        mgr = self._mgr({"claude": _claude(90, 15)})
        _, _, guard, _, _ = mgr._apply_quota_guard("claude", "opus", "high", auto_downgrade=False)
        self.assertTrue(guard["bypass"])
        _, _, guard2, _, _ = mgr._apply_quota_guard("claude", "opus", "high", auto_downgrade=True)
        self.assertNotIn("bypass", guard2)

        healthy = self._mgr({"claude": _claude(90, 90)})
        _, _, g3, _, _ = healthy._apply_quota_guard("claude", "opus", "high", auto_downgrade=False)
        self.assertIsNone(g3)

    def test_bypass_hint_in_view(self) -> None:
        guard = {"level": "warning", "window": "7d", "remaining_percent": 20.0, "bypass": True, "message": "m"}
        view = DispatchManager._format_task_view({"task_id": "t", "status": "completed", "quota_guard": guard})
        self.assertTrue(view["quota_guard"]["bypass"])
        self.assertIn("auto_downgrade=false", view["hint"])
        running = DispatchManager._format_task_view({"task_id": "t", "status": "running", "quota_guard": guard})
        self.assertIn("auto_downgrade=false", running["hint"])
        self.assertIn("Task is still running", running["hint"])

    def test_git_status_limit_is_10(self) -> None:
        files = [f" M f{i}.py" for i in range(30)]
        view = DispatchManager._format_task_view({"task_id": "t", "status": "completed", "git_status": files})
        self.assertEqual(len(view["git_status"]), 10)

    def test_default_output_limit_is_1200(self) -> None:
        view = DispatchManager._format_task_view({"task_id": "t", "status": "completed", "output": "x" * 3000})
        self.assertTrue(view["output_truncated"])
        self.assertLess(len(view["output"]), 1400)
        import inspect

        self.assertEqual(inspect.signature(DispatchManager.check_task).parameters["max_output_chars"].default, 1200)


class TestServerSlimming(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state"
        # A cold-cache monitor call would otherwise probe the real provider CLIs (including `colab usage`).
        self.enterContext(mock.patch.object(server_mod.QuotaService, "trigger_background_refresh"))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _call(self, srv, name: str, args: dict | None = None) -> dict:
        resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}
        )
        assert resp is not None
        return resp["result"]

    def test_open_monitor_is_slim_but_monitor_snapshot_is_full(self) -> None:
        long_log = "L" * 600
        TaskStore(self.state).create_task(
            "claude_slim01",
            {
                "worker": "claude", "label": "slim", "status": "completed", "rounds": 1,
                "output": "结论: done\n状态: ✅完成",
                "logs": [long_log] * 4,
            },
        )
        srv = server_mod.build_server(state_dir=self.state, compact_mode=False)
        om = self._call(srv, "open_monitor")
        text = om["content"][0]["text"]
        self.assertLessEqual(len(text), server_mod.OPEN_MONITOR_TEXT_MAX_CHARS)
        self.assertIn("Tasks:", text)
        sc = om["structuredContent"]
        blob = json.dumps(sc)
        self.assertNotIn("recent_logs", blob)
        self.assertNotIn('"report"', blob)
        self.assertNotIn('"report_conform"', blob)
        self.assertNotIn("claude_slim01", blob)
        self.assertEqual(sc["tasks"], [])
        self.assertFalse(sc["quotas"].get("updated_at"))  # makes the UI fetch monitor_snapshot immediately

        snap = self._call(srv, "monitor_snapshot")["structuredContent"]
        task = next(t for t in snap["tasks"] if t["task_id"] == "claude_slim01")
        self.assertEqual(task["report"]["conclusion"], "done")
        self.assertTrue(task["report_conform"])
        self.assertEqual(len(task["recent_logs"]), 4)
        self.assertTrue(all(len(x) <= 200 for x in task["recent_logs"]))
        self.assertIn("leaderboard", snap)

    def test_open_monitor_view_mode_preserved(self) -> None:
        srv = server_mod.build_server(state_dir=self.state, compact_mode=False)
        sc = self._call(srv, "open_monitor", {"view_mode": "compact"})["structuredContent"]
        self.assertEqual(sc["preferred_view_mode"], "compact")

    def test_summary_text_truncated(self) -> None:
        res = server_mod._slim_open_monitor_result(
            {"quotas": {"gemini": {"status": "error", "error": "e" * 5000}}, "tasks": []}
        )
        self.assertLessEqual(len(res.text), server_mod.OPEN_MONITOR_TEXT_MAX_CHARS)

    def test_task_label_description_and_check_task_default(self) -> None:
        for compact in (False, True):
            srv = server_mod.build_server(state_dir=self.state, compact_mode=compact)
            tools = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
            by_name = {t["name"]: t for t in tools}
            label_desc = by_name["dispatch_task"]["inputSchema"]["properties"]["task_label"]["description"]
            self.assertLessEqual(len(label_desc), 120)
            out_desc = by_name["check_task"]["inputSchema"]["properties"]["max_output_chars"]["description"]
            self.assertNotIn("2500", out_desc)

    def test_check_task_default_output_cap_1200_in_both_modes(self) -> None:
        for compact in (False, True):
            tmp_state = self.state / ("c" if compact else "f")
            TaskStore(tmp_state).create_task(
                "claude_big01",
                {"worker": "claude", "label": "b", "status": "completed", "output": "y" * 5000, "rounds": 1},
            )
            srv = server_mod.build_server(state_dir=tmp_state, compact_mode=compact)
            res = self._call(srv, "check_task", {"task_id": "claude_big01"})
            payload = res.get("structuredContent") or json.loads(res["content"][0]["text"])
            self.assertTrue(payload["output_truncated"])
            self.assertLess(len(payload["output"]), 1400)


if __name__ == "__main__":
    unittest.main()
