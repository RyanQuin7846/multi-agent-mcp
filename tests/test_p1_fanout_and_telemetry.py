"""P1-1 fan-out cap and P1-2 batch telemetry aggregation tests."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dispatcher.manager import DispatchManager, fanout_enforced, resolve_max_concurrent_tasks  # noqa: E402
from dispatcher.usage import summarize_tasks_telemetry  # noqa: E402
from scripts import magent  # noqa: E402


class FanoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = Path(self._tmp.name) / "state"
        self.work = Path(self._tmp.name) / "work"
        self.work.mkdir()
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("MULTI_AGENT_MAX_CONCURRENT_TASKS", None)
        os.environ.pop("MULTI_AGENT_ENFORCE_FANOUT", None)
        self.mgr = DispatchManager(self.state_dir)

    def _seed_running(self, n: int) -> None:
        for i in range(n):
            self.mgr.store.create_task(f"seed_{i}", {"status": "running", "worker": "codex"})

    def _dispatch(self) -> dict:
        with mock.patch.object(
            DispatchManager, "_launch_round", return_value={"task_id": "x", "status": "running"}
        ) as launch:
            res = self.mgr.dispatch_task("codex", "do it", str(self.work))
        self._launched = launch.called
        return res

    def test_below_limit_no_warning(self) -> None:
        self._seed_running(2)
        res = self._dispatch()
        self.assertNotIn("fanout_warning", res)
        self.assertTrue(self._launched)

    def test_soft_warning_default(self) -> None:
        self._seed_running(3)
        res = self._dispatch()
        self.assertTrue(self._launched)
        self.assertEqual(res["fanout_warning"], {"running_count": 3, "max_concurrent": 3})
        self.assertIn("hint", res)

    def test_hard_block_when_enforced(self) -> None:
        self._seed_running(3)
        os.environ["MULTI_AGENT_ENFORCE_FANOUT"] = "1"
        res = self._dispatch()
        self.assertFalse(self._launched)
        self.assertEqual(res["running_count"], 3)
        self.assertEqual(res["max_concurrent"], 3)
        self.assertIn("error", res)
        self.assertIn("hint", res)
        self.assertEqual(len(self.mgr.store.list_tasks(limit=100)), 3)  # no new record created

    def test_custom_limit_and_enforce_under_limit_passes(self) -> None:
        self._seed_running(3)
        os.environ["MULTI_AGENT_ENFORCE_FANOUT"] = "1"
        os.environ["MULTI_AGENT_MAX_CONCURRENT_TASKS"] = "5"
        res = self._dispatch()
        self.assertTrue(self._launched)
        self.assertNotIn("error", res)

    def test_non_positive_disables_limit(self) -> None:
        self._seed_running(10)
        os.environ["MULTI_AGENT_ENFORCE_FANOUT"] = "1"
        for value in ("0", "-1"):
            os.environ["MULTI_AGENT_MAX_CONCURRENT_TASKS"] = value
            res = self._dispatch()
            self.assertTrue(self._launched, value)
            self.assertNotIn("error", res)
            self.assertNotIn("fanout_warning", res)

    def test_invalid_env_falls_back_to_default(self) -> None:
        for value in ("abc", "", "1.5"):
            os.environ["MULTI_AGENT_MAX_CONCURRENT_TASKS"] = value
            self.assertEqual(resolve_max_concurrent_tasks(), 3, value)
        os.environ["MULTI_AGENT_MAX_CONCURRENT_TASKS"] = "7"
        self.assertEqual(resolve_max_concurrent_tasks(), 7)

    def test_enforce_flag_parsing(self) -> None:
        self.assertFalse(fanout_enforced())
        os.environ["MULTI_AGENT_ENFORCE_FANOUT"] = "1"
        self.assertTrue(fanout_enforced())
        os.environ["MULTI_AGENT_ENFORCE_FANOUT"] = "yes"
        self.assertFalse(fanout_enforced())

    def test_dispatch_and_revision_across_managers_contend_for_one_slot(self):
        os.environ.update(MULTI_AGENT_MAX_CONCURRENT_TASKS="1", MULTI_AGENT_ENFORCE_FANOUT="1")
        self.mgr.store.create_task("old", {
            "status": "completed", "worker": "codex", "working_dir": str(self.work), "session_id": "old-session",
        })
        sibling = DispatchManager(self.state_dir)
        ready = threading.Barrier(2)

        def quota(**_kwargs):
            ready.wait(timeout=5)
            return (None,) * 5

        with (
            mock.patch.object(DispatchManager, "_apply_quota_guard", side_effect=quota),
            mock.patch.object(DispatchManager, "_launch_round", side_effect=lambda **kw: {"task_id": kw["task_id"]}) as launch,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(self.mgr.dispatch_task, "codex", "new", str(self.work))
            second = pool.submit(sibling.revise_task, "old", "continue")
            results = [first.result(timeout=10), second.result(timeout=10)]
        self.assertEqual(launch.call_count, 1)
        rejected = [result for result in results if result.get("error") == "fanout_limit_exceeded"]
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["running_count"], 1)
        records = self.mgr.store.list_tasks()
        self.assertEqual(sum(task["status"] == "running" for task in records), 1)
        running = next(task for task in records if task["status"] == "running")
        self.assertEqual(running["fanout"]["decision"], "admitted")


def _task(worker, status, created, updated, elapsed, usage=None, rounds=1, **extra):
    rec = {
        "worker": worker,
        "status": status,
        "created_at": created,
        "updated_at": updated,
        "elapsed_seconds": elapsed,
        "rounds": rounds,
        "usage": usage if usage is not None else {},
    }
    rec.update(extra)
    return rec


SAMPLE = {
    "c1": _task("codex", "completed", 1000, 1100, 100,
                {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 50}, rounds=3),
    "c2": _task("claude", "completed", 1010, 1200, 150,
                {"input_tokens": 100, "cache_read_input_tokens": 900, "output_tokens": 20, "total_cost_usd": 0.5}),
    "c3": _task("deepseek", "failed", 1020, 1050, 30, {}, usage_missing=True),
    "c4": _task("codex", "running", 1030, 1040, 0, {}, usage_partial=True),
    "c5": _task("codex", "cancelled", 1040, 1045, 5,
                {"input_tokens": 100, "cached_input_tokens": 0}, usage_partial=True, rounds=2),
}


class TelemetryTests(unittest.TestCase):
    def test_counts_and_pass_rate(self) -> None:
        s = summarize_tasks_telemetry(list(SAMPLE.values()))
        self.assertEqual(s["total_tasks"], 5)
        self.assertEqual((s["completed"], s["failed"], s["running"], s["cancelled"], s["interrupted"]), (2, 1, 1, 1, 0))
        self.assertAlmostEqual(s["pass_rate"], 2 / 4)  # terminal = completed+failed+cancelled+interrupted
        self.assertEqual(s["revise_rounds_total"], 3)  # (3-1) + (2-1)
        self.assertEqual(s["revised_tasks_count"], 2)

    def test_pass_rate_none_without_terminal(self) -> None:
        s = summarize_tasks_telemetry([_task("codex", "running", 1, 2, 0)])
        self.assertIsNone(s["pass_rate"])
        self.assertEqual(summarize_tasks_telemetry([])["total_tasks"], 0)

    def test_weighted_cache_ratio(self) -> None:
        s = summarize_tasks_telemetry(list(SAMPLE.values()))
        # inputs: codex 1000, claude 100+900=1000, codex 100 => 2100; cached 800+900+0 = 1700
        self.assertEqual(s["input_tokens_total"], 2100)
        self.assertEqual(s["cache_read_tokens_total"], 1700)
        self.assertAlmostEqual(s["cache_read_ratio"], round(1700 / 2100, 4))
        self.assertIsNone(summarize_tasks_telemetry([_task("codex", "completed", 1, 2, 1)])["cache_read_ratio"])

    def test_wall_clock_vs_elapsed_sum(self) -> None:
        s = summarize_tasks_telemetry(list(SAMPLE.values()))
        self.assertEqual(s["end_to_end_wall_seconds"], 200)  # 1200 - 1000
        self.assertEqual(s["sum_worker_elapsed_seconds"], 285)  # 100+150+30+0+5

    def test_cost_isolation(self) -> None:
        s = summarize_tasks_telemetry(list(SAMPLE.values()))
        self.assertEqual(s["api_cost_usd_total"], 0.5)
        self.assertEqual(s["cost_usd_tasks_count"], 1)
        self.assertEqual(s["cost_unknown_count"], 4)
        none_cost = summarize_tasks_telemetry([SAMPLE["c1"]])
        self.assertIsNone(none_cost["api_cost_usd_total"])  # never fake 0
        self.assertEqual(s["by_worker"]["claude"]["api_cost_usd"], 0.5)
        self.assertIsNone(s["by_worker"]["codex"]["api_cost_usd"])

    def test_missing_and_partial_counts_and_by_worker(self) -> None:
        s = summarize_tasks_telemetry(list(SAMPLE.values()))
        self.assertEqual(s["usage_missing_count"], 2)  # c3, c4 have empty usage
        self.assertEqual(s["partial_count"], 2)
        self.assertEqual(s["by_worker"]["codex"]["tasks"], 3)
        self.assertEqual(s["by_worker"]["deepseek"]["failed"], 1)

    def test_inputs_not_mutated(self) -> None:
        tasks = [json.loads(json.dumps(t)) for t in SAMPLE.values()]
        snapshot = json.loads(json.dumps(tasks))
        summarize_tasks_telemetry(tasks)
        self.assertEqual(tasks, snapshot)


class StatsCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name)
        (self.state / "tasks.json").write_text(json.dumps(SAMPLE), encoding="utf-8")

    def _run(self, *argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            code = magent.main(["stats", "--state-dir", str(self.state), *argv])
        return code, buf.getvalue()

    def test_json_output(self) -> None:
        code, out = self._run("--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["total_tasks"], 5)
        self.assertEqual(data["api_cost_usd_total"], 0.5)

    def test_last_limits_to_most_recent(self) -> None:
        code, out = self._run("--last", "2", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["total_tasks"], 2)

    def test_task_ids_and_missing(self) -> None:
        code, out = self._run("--task-ids", "c1,c2,nope", "--json")
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(data["total_tasks"], 2)
        self.assertEqual(data["missing_task_ids"], ["nope"])

    def test_text_output_compact(self) -> None:
        code, out = self._run()
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertLessEqual(len(lines), 15)
        self.assertIn("pass_rate=50.0%", out)
        self.assertIn("cache_read_ratio=81.0%", out)
        self.assertIn("api_cost_usd=0.5000", out)

    def test_missing_store_errors(self) -> None:
        (self.state / "tasks.json").unlink()
        code, _ = self._run("--json")
        self.assertEqual(code, 2)


def _timed(n, arm=None, status="completed", **extra):
    return _task("codex", status, 1000, 2000, float(n), {}, **({"arm": arm} if arm else {}), **extra)


class PercentileTests(unittest.TestCase):
    def test_percentile_function(self) -> None:
        from dispatcher.usage import percentile

        self.assertIsNone(percentile([], 50))
        self.assertEqual(percentile([7], 90), 7)
        self.assertEqual(percentile([1, 2, 3, 4], 50), 2.5)
        self.assertAlmostEqual(percentile([10, 20, 30, 40, 50], 90), 46.0)

    def test_p50_p90_fields_and_low_sample_warning(self) -> None:
        few = summarize_tasks_telemetry([_timed(v) for v in (10, 20, 30, 40, 50)])
        self.assertEqual(few["elapsed_sample_count"], 5)
        self.assertEqual(few["p50_elapsed_seconds"], 30)
        self.assertEqual(few["p90_elapsed_seconds"], 46)
        self.assertTrue(few["percentile_low_sample_warning"])
        many = summarize_tasks_telemetry([_timed(v) for v in range(1, 21)])
        self.assertEqual(many["elapsed_sample_count"], 20)
        self.assertFalse(many["percentile_low_sample_warning"])
        empty = summarize_tasks_telemetry([_task("codex", "running", 1, 2, None)])
        self.assertEqual(empty["elapsed_sample_count"], 0)
        self.assertIsNone(empty["p50_elapsed_seconds"])
        self.assertFalse(empty["percentile_low_sample_warning"])

    def test_timeout_count(self) -> None:
        tasks = [
            _timed(5, status="failed", timed_out=True),
            _timed(5, status="failed", error="Process timed out after 900s"),
            _timed(5, status="interrupted", error="worker Timeout"),
            _timed(5, status="failed", error="boom"),
            _timed(5),
        ]
        self.assertEqual(summarize_tasks_telemetry(tasks)["timeout_count"], 3)

    def test_by_arm_sas_vs_mas(self) -> None:
        tasks = [
            _timed(10, "sas"), _timed(20, "sas", status="failed", error="timeout"),
            _timed(30, "mas", rounds=3), _timed(50, "mas"), _timed(70, "mas"),
        ]
        tasks[4]["workflow_arm"] = "mas"
        s = summarize_tasks_telemetry(tasks)
        self.assertEqual(set(s["by_arm"]), {"sas", "mas"})
        sas, mas = s["by_arm"]["sas"], s["by_arm"]["mas"]
        self.assertEqual((sas["count"], sas["completed"], sas["pass_rate"], sas["timeout_count"]), (2, 1, 0.5, 1))
        self.assertEqual(sas["p50_elapsed_seconds"], 15)
        self.assertEqual((mas["count"], mas["p50_elapsed_seconds"], mas["revise_rounds_total"]), (3, 50, 2))
        self.assertEqual(mas["elapsed_sample_count"], 3)
        self.assertEqual(summarize_tasks_telemetry([_timed(1)])["by_arm"], {})

    def test_existing_fields_preserved(self) -> None:
        s = summarize_tasks_telemetry(list(SAMPLE.values()))
        for key in ("total_tasks", "pass_rate", "cache_read_ratio", "api_cost_usd_total", "by_worker",
                    "end_to_end_wall_seconds", "sum_worker_elapsed_seconds"):
            self.assertIn(key, s)
        self.assertEqual(s["by_arm"], {})

    def test_benchmark_latency_summary(self) -> None:
        from dispatcher.benchmark import BenchmarkManager

        cands = [
            {"status": "completed", "elapsed_seconds": 10, "arm": "sas", "usage": {"input_tokens": 5}},
            {"status": "completed", "elapsed_seconds": 30, "arm": "mas"},
            {"status": "failed", "elapsed_seconds": 50, "error": "Process timed out after 9s", "arm": "mas"},
        ]
        out = BenchmarkManager.latency_summary(cands)
        self.assertEqual(out["elapsed_sample_count"], 3)
        self.assertEqual(out["p50_elapsed_seconds"], 30)
        self.assertTrue(out["percentile_low_sample_warning"])
        self.assertEqual(out["timeout_count"], 1)
        self.assertEqual(out["by_arm"]["mas"]["count"], 2)
        self.assertNotIn("by_arm", BenchmarkManager.latency_summary([{"status": "completed", "elapsed_seconds": 1}]))

    def test_export_benchmark_includes_latency_summary(self) -> None:
        from dispatcher.benchmark import BenchmarkManager

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            mgr = BenchmarkManager(state, DispatchManager(state))
            mgr.store.create("bm1", {
                "title": "t", "category": "c", "status": "completed", "prompt": "p", "working_dir": tmp,
                "candidates": [
                    {"profile": "a", "worker": "codex", "status": "completed", "elapsed_seconds": 12, "arm": "sas"},
                    {"profile": "b", "worker": "claude", "status": "completed", "elapsed_seconds": 24, "arm": "mas"},
                ],
            })
            exported = mgr.export_benchmark("bm1")
        self.assertIn("total_usage", exported)  # existing field intact
        lat = exported["latency_summary"]
        self.assertEqual(lat["p50_elapsed_seconds"], 18)
        self.assertEqual(set(lat["by_arm"]), {"sas", "mas"})


class StatsLatencyCliTests(unittest.TestCase):
    def _run(self, tasks: dict, *argv: str) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "tasks.json").write_text(json.dumps(tasks), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                code = magent.main(["stats", "--state-dir", tmp, *argv])
        return code, buf.getvalue()

    def test_text_shows_latency_ref_timeouts_and_arms(self) -> None:
        tasks = {
            "a": _timed(10, "sas"),
            "b": _timed(30, "mas", status="failed", error="timeout"),
        }
        code, out = self._run(tasks)
        self.assertEqual(code, 0)
        self.assertIn("p50=20.0s", out)
        self.assertIn("ref(N<20)", out)
        self.assertIn("timeouts=1", out)
        self.assertIn("arm sas:", out)
        self.assertIn("arm mas:", out)
        self.assertLessEqual(len(out.strip().splitlines()), 15)

    def test_text_no_arm_lines_and_json_fields(self) -> None:
        tasks = {"a": _timed(10)}
        _, out = self._run(tasks)
        self.assertNotIn("arm ", out)
        _, js = self._run(tasks, "--json")
        data = json.loads(js)
        self.assertEqual(data["by_arm"], {})
        self.assertEqual(data["elapsed_sample_count"], 1)


if __name__ == "__main__":
    unittest.main()
