"""Batch 1 P0: usage accounting accuracy (multi-round accumulation, partial usage on kill, DeepSeek telemetry /
cache-discounted CNY estimate, unified Claude/Codex/DeepSeek normalization)."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server as server_mod  # noqa: E402
from dispatcher import manager as manager_mod  # noqa: E402
from dispatcher.manager import DispatchManager  # noqa: E402
from dispatcher.store import TaskStore  # noqa: E402
from dispatcher.usage import merge_usage, normalize_usage, usage_is_empty  # noqa: E402
from dispatcher.workers import claude_worker as cw  # noqa: E402
from dispatcher.workers import codex_worker as xw  # noqa: E402
from dispatcher.workers import deepseek_worker as dw  # noqa: E402
from dispatcher.workers.base import WorkerResult  # noqa: E402


def _claude_usage(i: int, cr: int, cc: int, o: int, cost: float, turns: int) -> dict:
    return {
        "input_tokens": i,
        "cache_read_input_tokens": cr,
        "cache_creation_input_tokens": cc,
        "output_tokens": o,
        "total_cost_usd": cost,
        "num_turns": turns,
    }


class TestNormalization(unittest.TestCase):
    def test_claude_input_total_adds_cache(self) -> None:
        n = normalize_usage(_claude_usage(12, 900, 88, 50, 0.25, 3), "claude")
        self.assertEqual(n["input_total"], 12 + 900 + 88)  # never the 2-digit raw input_tokens
        self.assertEqual((n["input_cached"], n["input_cache_write"], n["output"]), (900, 88, 50))
        self.assertEqual((n["steps"], n["cost_usd"]), (3, 0.25))

    def test_codex_input_already_includes_cached(self) -> None:
        n = normalize_usage(
            {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 40, "reasoning_output_tokens": 15},
            "codex",
        )
        self.assertEqual(n["input_total"], 1000)  # NOT 1800
        self.assertEqual((n["input_cached"], n["output"], n["reasoning"]), (800, 40, 15))

    def test_deepseek_prompt_already_includes_cached(self) -> None:
        n = normalize_usage(
            {"prompt_tokens": 1000, "cached_input_tokens": 900, "completion_tokens": 50, "steps": 2,
             "completion_tokens_details": {"reasoning_tokens": 20}},
            "deepseek",
        )
        self.assertEqual((n["input_total"], n["input_cached"], n["output"], n["reasoning"], n["steps"]),
                         (1000, 900, 50, 20, 2))

    def test_provider_autodetect_without_worker(self) -> None:
        self.assertEqual(normalize_usage({"input_tokens": 5, "cache_read_input_tokens": 95})["input_total"], 100)
        self.assertEqual(normalize_usage({"input_tokens": 100, "cached_input_tokens": 95})["input_total"], 100)
        self.assertEqual(normalize_usage({"prompt_tokens": 100, "cached_input_tokens": 95})["input_total"], 100)

    def test_zero_values_are_preserved_not_swallowed(self) -> None:
        n = normalize_usage(
            {"input_tokens": 0, "prompt_tokens": 77, "num_turns": 0, "steps": 4, "total_cost_usd": 0,
             "cached_input_tokens": 0, "cache_read_input_tokens": 9},
            "codex",
        )
        self.assertEqual(n["input_total"], 0)  # 0 wins over the later prompt_tokens fallback
        self.assertEqual(n["steps"], 0)
        self.assertEqual(n["cost_usd"], 0.0)
        self.assertIsNotNone(n["cost_usd"])
        self.assertEqual(n["input_cached"], 0)

    def test_empty_usage(self) -> None:
        n = normalize_usage({}, "claude")
        self.assertFalse(n["present"])
        self.assertIsNone(n["cost_usd"])
        self.assertTrue(usage_is_empty({}))
        self.assertTrue(usage_is_empty({"prompt_tokens": 0, "steps": 0}))
        self.assertFalse(usage_is_empty({"output_tokens": 1}))

    def test_merge_usage_sums_numbers_and_nested(self) -> None:
        a = {"input_tokens": 1, "x": {"y": 2}, "tier": "a", "total_cost_usd": 0.1}
        b = {"input_tokens": 4, "x": {"y": 3, "z": 1}, "tier": "b", "total_cost_usd": 0.2, "output_tokens": 0}
        m = merge_usage(a, b)
        self.assertEqual((m["input_tokens"], m["x"], m["tier"], m["output_tokens"]), (5, {"y": 5, "z": 1}, "b", 0))
        self.assertAlmostEqual(m["total_cost_usd"], 0.3)
        self.assertEqual(a["input_tokens"], 1)  # inputs not mutated

    def test_compact_usage_consistent_across_workers(self) -> None:
        c = DispatchManager._compact_usage(_claude_usage(12, 900, 88, 50, 0.25, 3), "claude")
        self.assertEqual(c["input_tokens"], 1000)
        self.assertEqual((c["cache_read_tokens"], c["cache_write_tokens"]), (900, 88))
        x = DispatchManager._compact_usage({"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 5}, "codex")
        self.assertEqual((x["input_tokens"], x["cache_read_tokens"]), (1000, 800))
        d = DispatchManager._compact_usage({"prompt_tokens": 1000, "cached_input_tokens": 0, "completion_tokens": 5}, "deepseek")
        self.assertEqual(d["input_tokens"], 1000)
        self.assertNotIn("cache_read_tokens", d)

    def test_summarize_task_cost_claude_and_codex(self) -> None:
        c = server_mod._summarize_task_cost({"worker": "claude", "usage": _claude_usage(10, 800, 190, 7, 0.5, 2)})
        self.assertEqual(c["input_tokens"], 1000)
        self.assertEqual(c["cache_hit_percent"], 80.0)
        self.assertEqual(c["cache_write_tokens"], 190)
        x = server_mod._summarize_task_cost(
            {"worker": "codex", "usage": {"input_tokens": 1000, "cached_input_tokens": 500, "output_tokens": 1}}
        )
        self.assertEqual((x["input_tokens"], x["cache_hit_percent"]), (1000, 50.0))

    def test_quota_local_scan_counts_cache_creation(self) -> None:
        from dispatcher import quota as quota_mod

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / ".claude" / "projects" / "p"
            proj.mkdir(parents=True)
            rec = {"message": {"usage": _claude_usage(10, 200, 30, 5, 0, 0)}}
            (proj / "s.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
            with mock.patch.object(Path, "home", return_value=Path(td)):
                stats = quota_mod._scan_claude_local_usage()
        self.assertEqual(stats["five_hour_tokens"], 10 + 200 + 30 + 5)
        self.assertEqual(stats["five_hour_cache_write_tokens"], 30)
        self.assertEqual(stats["weekly_cache_read_tokens"], 200)


class TestDeepSeekTelemetryAndCny(unittest.TestCase):
    def _run(self, usages: list[dict], model: str = "deepseek-flash") -> WorkerResult:
        replies = iter(usages)

        def fake_chat(base_url, api_key, payload, timeout_seconds=None, **_retry_options):  # noqa: ANN001
            return {"choices": [{"message": {"role": "assistant", "content": "done"}}], "usage": next(replies)}

        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "k"}), \
                mock.patch.object(dw, "_chat_completion", side_effect=fake_chat):
            return dw.run_deepseek_task(
                prompt="hi", working_dir=Path(td), store=TaskStore(Path(td) / "st"),
                cancel_event=threading.Event(), model=model, reasoning_effort="high",
            )

    def test_explicit_zero_cache_hit_and_miss_and_reasoning_defaults(self) -> None:
        res = self._run([{"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}])
        self.assertEqual(res.usage["cached_input_tokens"], 0)
        self.assertEqual(res.usage["prompt_cache_miss_tokens"], 100)  # max(0, prompt - hit)
        self.assertEqual(res.usage["reasoning_tokens"], 0)
        self.assertFalse(res.usage_partial)

    def test_api_miss_and_reasoning_fields(self) -> None:
        res = self._run([{
            "prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050,
            "prompt_cache_hit_tokens": 900, "prompt_cache_miss_tokens": 100,
            "completion_tokens_details": {"reasoning_tokens": 30},
        }])
        self.assertEqual(res.usage["cached_input_tokens"], 900)
        self.assertEqual(res.usage["prompt_cache_miss_tokens"], 100)
        self.assertEqual(res.usage["reasoning_tokens"], 30)

    def test_cancelled_mid_run_returns_partial_usage(self) -> None:
        cancel = threading.Event()
        calls = {"n": 0}

        def fake_chat(base_url, api_key, payload, timeout_seconds=None, **_retry_options):  # noqa: ANN001
            calls["n"] += 1
            cancel.set()  # cancel right after the first response is accounted
            return {"choices": [{"message": {"role": "assistant", "content": "x", "tool_calls": [
                {"id": "c1", "function": {"name": "list_dir", "arguments": "{}"}}]}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 4, "total_tokens": 44}}

        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "k"}), \
                mock.patch.object(dw, "_chat_completion", side_effect=fake_chat):
            res = dw.run_deepseek_task(
                prompt="hi", working_dir=Path(td), store=TaskStore(Path(td) / "st"),
                cancel_event=cancel, model="deepseek-flash",
            )
        self.assertFalse(res.ok)
        self.assertEqual(calls["n"], 1)
        # The response that was already received is still counted, and flagged as a lower bound.
        self.assertEqual((res.usage["prompt_tokens"], res.usage["completion_tokens"]), (40, 4))
        self.assertEqual(res.usage["cached_input_tokens"], 0)
        self.assertTrue(res.usage_partial)

    def test_cny_estimate_applies_cache_hit_discount(self) -> None:
        usage = {"prompt_tokens": 1_000_000, "cached_input_tokens": 900_000, "completion_tokens": 100_000}
        c = server_mod._summarize_task_cost({"worker": "deepseek", "model": "deepseek-chat", "usage": usage})
        # chat: miss 2 / hit 0.5 / out 8 CNY per 1M -> 0.1M*2 + 0.9M*0.5 + 0.1M*8 = 0.2 + 0.45 + 0.8
        self.assertAlmostEqual(c["estimated_cny"], 1.45, places=4)
        self.assertEqual(c["est_cny"], c["estimated_cny"])
        self.assertEqual(c["input_tokens"], 1_000_000)
        self.assertEqual(c["cache_hit_percent"], 90.0)
        undiscounted = server_mod._summarize_task_cost(
            {"worker": "deepseek", "model": "deepseek-chat", "usage": {**usage, "cached_input_tokens": 0}}
        )
        self.assertAlmostEqual(undiscounted["estimated_cny"], 2.8, places=4)
        self.assertLess(c["estimated_cny"], undiscounted["estimated_cny"])

    def test_cny_reasoner_rates(self) -> None:
        usage = {"prompt_tokens": 1_000_000, "cached_input_tokens": 1_000_000, "completion_tokens": 0}
        c = server_mod._summarize_task_cost({"worker": "deepseek", "model": "deepseek-reasoner", "usage": usage})
        self.assertAlmostEqual(c["estimated_cny"], 1.0, places=4)  # all hits at 1 CNY/1M


class TestPartialUsageWorkers(unittest.TestCase):
    TIMEOUT_ERR = "\nProcess timed out after 5s."

    def _claude(self, stdout: str, stderr: str, cancelled: bool) -> WorkerResult:
        with mock.patch.object(cw, "find_executable", return_value="claude-bin"), \
                mock.patch.object(cw, "run_subprocess_cancellable", return_value=(-1, stdout, stderr, cancelled)):
            return cw.run_claude_task("p", Path("."), threading.Event())

    def _codex(self, stdout: str, stderr: str, cancelled: bool) -> WorkerResult:
        with mock.patch.object(xw, "find_executable", return_value="codex-bin"), \
                mock.patch.object(xw, "run_subprocess_cancellable", return_value=(-1, stdout, stderr, cancelled)):
            return xw.run_codex_task("p", Path("."), threading.Event())

    def test_claude_timeout_salvages_stream_usage(self) -> None:
        lines = [
            {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 5, "cache_read_input_tokens": 100,
                                                                      "cache_creation_input_tokens": 10, "output_tokens": 7}}},
            {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 5, "cache_read_input_tokens": 100,
                                                                      "cache_creation_input_tokens": 10, "output_tokens": 9}}},
            {"type": "assistant", "message": {"id": "m2", "usage": {"input_tokens": 2, "cache_read_input_tokens": 50,
                                                                      "cache_creation_input_tokens": 0, "output_tokens": 3}}},
        ]
        res = self._claude("\n".join(json.dumps(x) for x in lines) + "\n{trunc", self.TIMEOUT_ERR, False)
        self.assertFalse(res.ok)
        self.assertTrue(res.usage_partial)
        n = normalize_usage(res.usage, "claude")
        self.assertEqual((n["input_total"], n["output"]), (5 + 100 + 10 + 2 + 50, 9 + 3))  # m1 deduped to its latest

    def test_claude_cancel_salvages_result_like_json(self) -> None:
        out = json.dumps({"type": "result", "result": "x", "usage": {"input_tokens": 3, "output_tokens": 4}, "total_cost_usd": 0.5})
        res = self._claude(out, "", True)
        self.assertTrue(res.usage_partial)
        self.assertEqual((res.usage["output_tokens"], res.usage["total_cost_usd"]), (4, 0.5))

    def test_claude_timeout_without_output_is_missing_not_partial(self) -> None:
        res = self._claude("", self.TIMEOUT_ERR, False)
        self.assertEqual(res.usage, {})
        self.assertFalse(res.usage_partial)

    def test_claude_normal_completion_unchanged_and_not_partial(self) -> None:
        out = json.dumps({"result": "ok", "session_id": "s", "usage": {"input_tokens": 1, "output_tokens": 2}, "num_turns": 1})
        with mock.patch.object(cw, "find_executable", return_value="claude-bin"), \
                mock.patch.object(cw, "run_subprocess_cancellable", return_value=(0, out, "", False)):
            res = cw.run_claude_task("p", Path("."), threading.Event())
        self.assertTrue(res.ok)
        self.assertFalse(res.usage_partial)
        self.assertEqual(res.usage["num_turns"], 1)

    def test_codex_timeout_parses_flushed_turn_completed(self) -> None:
        out = '{"type":"thread.started","thread_id":"t1"}\n{"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":60,"output_tokens":5}}\n'
        res = self._codex(out, self.TIMEOUT_ERR, False)
        self.assertFalse(res.ok)
        self.assertTrue(res.usage_partial)
        self.assertEqual(normalize_usage(res.usage, "codex")["input_total"], 100)

    def test_codex_cancel_parses_usage_and_token_count(self) -> None:
        out = '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":2}}\n'
        res = self._codex(out, "", True)
        self.assertTrue(res.usage_partial)
        self.assertEqual(res.usage["input_tokens"], 10)
        tc = json.dumps({"type": "token_count", "info": {"total_token_usage": {"input_tokens": 70, "output_tokens": 3}}})
        res2 = self._codex(tc + "\n", "", True)
        self.assertTrue(res2.usage_partial)
        self.assertEqual(res2.usage["input_tokens"], 70)

    def test_codex_cancel_without_events_is_missing(self) -> None:
        res = self._codex("", "", True)
        self.assertEqual(res.usage, {})
        self.assertFalse(res.usage_partial)


class TestMultiRoundAccumulation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.ws = Path(self.tmp.name) / "ws"
        self.ws.mkdir()
        self.mgr = DispatchManager(self.state)
        git_status = mock.patch.object(manager_mod, "_git_status_files", return_value=[])
        git_status.start()
        self.addCleanup(git_status.stop)

    def _round(self, results: list, action: str = "dispatch", **kw):
        seq = iter(results)

        def fake(**_k):  # noqa: ANN003
            # Completion precedes the Git probe. Keep its mock and workspace alive until the worker exits.
            self.addCleanup(threading.current_thread().join, 5)
            item = next(seq)
            # Sleep BEFORE raising/returning: Windows clocks are coarse, so every round must take a measurable time
            # for elapsed_seconds (rounded to 2 decimals) to increase deterministically.
            time.sleep(0.05)
            if isinstance(item, Exception):
                raise item
            return item

        with mock.patch.object(manager_mod, "run_claude_task", side_effect=fake):
            if action == "dispatch":
                return self.mgr.dispatch_task("claude", "do it", str(self.ws), wait_seconds=10, **kw)
            return self.mgr.revise_task(kw["task_id"], "more", wait_seconds=10)

    def test_revise_accumulates_usage_and_elapsed(self) -> None:
        u1, u2 = _claude_usage(10, 100, 20, 5, 0.1, 2), _claude_usage(4, 300, 0, 9, 0.2, 3)
        r1 = self._round([WorkerResult(ok=True, output="a", session_id="s", usage=u1)])
        tid = r1["task_id"]
        t1 = self.mgr.store.get_task(tid)
        e1 = t1["elapsed_seconds"]
        r2 = self._round([WorkerResult(ok=True, output="b", session_id="s", usage=u2)], "revise", task_id=tid)
        self.assertEqual(r2["status"], "completed")
        t = self.mgr.store.get_task(tid)
        self.assertEqual(t["rounds"], 2)
        self.assertEqual(t["usage"]["input_tokens"], 14)
        self.assertEqual(t["usage"]["cache_read_input_tokens"], 400)
        self.assertEqual(t["usage"]["cache_creation_input_tokens"], 20)
        self.assertEqual(t["usage"]["output_tokens"], 14)
        self.assertAlmostEqual(t["usage"]["total_cost_usd"], 0.3)
        self.assertEqual(t["usage"]["num_turns"], 5)
        self.assertEqual([e["round"] for e in t["usage_by_round"]], [1, 2])
        self.assertEqual(t["usage_by_round"][0]["usage"]["output_tokens"], 5)
        self.assertEqual(t["usage_by_round"][1]["usage"]["output_tokens"], 9)
        self.assertGreater(t["elapsed_seconds"], e1)
        self.assertEqual([e["round"] for e in t["elapsed_by_round"]], [1, 2])
        self.assertAlmostEqual(sum(e["elapsed_seconds"] for e in t["elapsed_by_round"]), t["elapsed_seconds"], places=1)
        # Views (all consumers) see the cumulative total, with Claude's cache folded into input.
        self.assertEqual(r2["usage"]["input_tokens"], 14 + 400 + 20)
        self.assertEqual(r2["usage"]["cache_write_tokens"], 20)
        cost = server_mod._summarize_task_cost(t)
        self.assertEqual(cost["input_tokens"], 434)
        self.assertFalse(t["usage_missing"])

    def test_failed_cancelled_and_exception_rounds_preserve_prior_totals(self) -> None:
        u1 = _claude_usage(10, 100, 0, 5, 0.1, 2)
        tid = self._round([WorkerResult(ok=True, output="a", session_id="s", usage=u1)])["task_id"]
        base = self.mgr.store.get_task(tid)
        # failed round with empty usage
        self._round([WorkerResult(ok=False, output="", error="boom", usage={})], "revise", task_id=tid)
        t = self.mgr.store.get_task(tid)
        self.assertEqual(t["status"], "failed")
        self.assertEqual(t["usage"], base["usage"])
        self.assertGreater(t["elapsed_seconds"], base["elapsed_seconds"])
        self.assertTrue(t["usage_missing"])
        self.assertTrue(any("[usage] warning" in line for line in t["logs"]))
        # exception round
        self._round([RuntimeError("kaboom")], "revise", task_id=tid)
        t2 = self.mgr.store.get_task(tid)
        self.assertEqual(t2["status"], "failed")
        self.assertIn("kaboom", t2["error"])
        self.assertEqual(t2["usage"], base["usage"])
        self.assertGreater(t2["elapsed_seconds"], t["elapsed_seconds"])
        self.assertEqual(len(t2["elapsed_by_round"]), 3)
        self.assertEqual(t2["rounds"], 3)

    def test_round_is_persisted_and_signalled_before_git_status_returns(self) -> None:
        git_started = threading.Event()
        release_git = threading.Event()
        worker_thread = None

        def blocked_git(_cwd):
            nonlocal worker_thread
            worker_thread = threading.current_thread()
            git_started.set()
            release_git.wait(10)
            return ["M example.py"]

        result = WorkerResult(ok=True, output="done", session_id="s", usage={"output_tokens": 5})
        with (
            mock.patch.object(manager_mod, "run_claude_task", return_value=result),
            mock.patch.object(manager_mod, "_git_status_files", side_effect=blocked_git),
        ):
            view = self.mgr.dispatch_task("claude", "do it", str(self.ws), wait_seconds=0)
            task_id = view["task_id"]
            try:
                self.assertTrue(git_started.wait(5))
                self.assertTrue(self.mgr._events[task_id].is_set())
                persisted = TaskStore(self.state).get_task(task_id)
                self.assertEqual(persisted["status"], "completed")
                self.assertEqual(persisted["output"], "done")
                self.assertEqual(persisted["usage"]["output_tokens"], 5)
                self.assertEqual(persisted["git_status"], [])
            finally:
                release_git.set()
                if worker_thread is not None:
                    worker_thread.join(5)
            self.assertEqual(TaskStore(self.state).get_task(task_id)["git_status"], ["M example.py"])

    def test_partial_round_sets_flag_and_adds_lower_bound(self) -> None:
        tid = self._round([WorkerResult(ok=True, output="a", session_id="s", usage=_claude_usage(1, 0, 0, 1, 0.1, 1))])["task_id"]
        self._round(
            [WorkerResult(ok=False, output="", error="timed out", usage={"input_tokens": 3, "output_tokens": 4}, usage_partial=True)],
            "revise", task_id=tid,
        )
        t = self.mgr.store.get_task(tid)
        self.assertTrue(t["usage_partial"])
        self.assertEqual(t["usage"]["output_tokens"], 5)
        self.assertTrue(t["usage_by_round"][1]["usage_partial"])
        self.assertFalse(t["usage_by_round"][0]["usage_partial"])
        view = self.mgr.check_task(task_id=tid)
        self.assertTrue(view["usage_partial"])

    def test_post_finish_quota_failures_never_flip_completed_task(self) -> None:
        svc = mock.MagicMock()
        svc.get_quotas_for_worker.return_value = None  # quota guard: keep requested config
        svc.get_cached_quotas.side_effect = RuntimeError("probe down")
        svc.trigger_background_refresh.side_effect = RuntimeError("cannot spawn thread")
        self.mgr = DispatchManager(self.state, quota_service=svc)
        u = _claude_usage(1, 2, 3, 4, 0.1, 1)
        tid = self._round([WorkerResult(ok=True, output="a", session_id="s", usage=u)])["task_id"]
        self._round([WorkerResult(ok=True, output="b", session_id="s", usage=u)], "revise", task_id=tid)
        t = self.mgr.store.get_task(tid)
        self.assertEqual(t["status"], "completed")
        self.assertIsNone(t["error"])
        self.assertEqual(t["rounds"], 2)
        self.assertEqual(len(t["elapsed_by_round"]), t["rounds"])
        self.assertEqual(len(t["usage_by_round"]), t["rounds"])
        self.assertEqual(t["usage"]["output_tokens"], 8)
        self.assertIsNone(t["quota_after"])

    def test_accumulate_round_is_idempotent_per_round(self) -> None:
        u = {**_claude_usage(1, 2, 3, 4, 0.1, 1), "iterations": [{"huge": "blob"}]}
        tid = self._round([WorkerResult(ok=True, output="a", session_id="s", usage=u)])["task_id"]
        before = self.mgr.store.get_task(tid)
        self.assertNotIn("iterations", before["usage"])  # lists stripped from the cumulative usage too
        ok = self.mgr._finish_round_if_current(
            tid, 1, threading.Event(), status="completed", round_usage=u, round_elapsed=9.0
        )
        self.assertTrue(ok)
        after = self.mgr.store.get_task(tid)
        self.assertEqual(after["usage"], before["usage"])
        self.assertEqual(after["elapsed_seconds"], before["elapsed_seconds"])
        self.assertEqual(len(after["usage_by_round"]), 1)
        self.assertEqual(len(after["elapsed_by_round"]), 1)

    def test_first_round_failure_has_empty_usage_flagged_missing(self) -> None:
        r = self._round([WorkerResult(ok=False, output="", error="x", usage={})])
        t = self.mgr.store.get_task(r["task_id"])
        self.assertEqual(t["usage"], {})
        self.assertTrue(t["usage_missing"])
        self.assertTrue(r["usage_missing"])
        self.assertGreaterEqual(t["elapsed_seconds"], 0)


class TestInterruptedRecovery(unittest.TestCase):
    def test_interrupted_task_gets_elapsed_from_started_at(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state = Path(td)
            now = time.time()
            rec = {
                "t1": {
                    "task_id": "t1", "status": "running", "rounds": 2, "created_at": now - 1000,
                    "started_at": now - 500, "heartbeat_at": now - 470, "updated_at": now - 470,
                    "elapsed_seconds": 40.0, "owner_pid": 999999999, "owner_instance_id": "dead", "logs": [],
                },
                "legacy": {
                    "task_id": "legacy", "status": "running", "created_at": now - 1000, "updated_at": now - 1000,
                    "owner_pid": 999999999, "logs": [],
                },
            }
            (state / "tasks.json").write_text(json.dumps(rec), encoding="utf-8")
            store = TaskStore(state)
            t = store.get_task("t1")
            self.assertEqual(t["status"], "interrupted")
            self.assertAlmostEqual(t["elapsed_seconds"], 40.0 + 30.0, places=1)
            self.assertEqual(t["elapsed_by_round"][-1]["round"], 2)
            self.assertTrue(t["elapsed_by_round"][-1]["interrupted"])
            self.assertTrue(t["usage_missing"])
            legacy = store.get_task("legacy")
            self.assertEqual(legacy["status"], "interrupted")
            self.assertNotIn("elapsed_seconds", legacy)  # no started_at -> left untouched

    def test_check_task_interrupted_returns_recovery_hint(self) -> None:
        from dispatcher.manager import DispatchManager, INTERRUPTED_FRESH_HINT, INTERRUPTED_RESUME_HINT

        with tempfile.TemporaryDirectory() as td:
            state = Path(td)
            now = time.time()
            rec = {
                "with_sid": {
                    "task_id": "with_sid", "worker": "codex", "status": "interrupted",
                    "rounds": 1, "created_at": now - 100, "updated_at": now - 50,
                    "session_id": "sid_123", "logs": [],
                },
                "no_sid": {
                    "task_id": "no_sid", "worker": "codex", "status": "interrupted",
                    "rounds": 1, "created_at": now - 100, "updated_at": now - 50,
                    "logs": [],
                },
            }
            (state / "tasks.json").write_text(json.dumps(rec), encoding="utf-8")
            mgr = DispatchManager(state_dir=state)
            v1 = mgr.check_task("with_sid", wait_seconds=0)
            v2 = mgr.check_task("no_sid", wait_seconds=0)
            self.assertEqual(v1["status"], "interrupted")
            self.assertIn(INTERRUPTED_RESUME_HINT, v1.get("hint", ""))
            self.assertEqual(v2["status"], "interrupted")
            self.assertIn(INTERRUPTED_FRESH_HINT, v2.get("hint", ""))


if __name__ == "__main__":
    unittest.main()
