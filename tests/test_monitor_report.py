"""Worker report parsing and monitor snapshot integration."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server
from dispatcher.manager import DispatchManager
from dispatcher.report_parse import parse_ac_gate, parse_report
from dispatcher.store import TaskStore


REPORT = """结论: 修复完成，可签收
状态: ✅完成    任务:B-1 轮次:首轮 基线:无
做了什么: 修复解析
改动文件: dispatcher/report_parse.py
验收证据:
- 测试通过
遗留问题: 无
待裁决: 无"""


class AcceptanceTests(unittest.TestCase):
    def test_citations_require_same_line_evidence(self):
        report = "[AC-2] 未执行：无环境\n[AC-1] exit 1\n[AC-1] exit0\n[AC-9] exit 0\n[AC-3]\nexit 0"
        self.assertEqual(parse_ac_gate(report, ["a", "b", "c"]), {
            "declared": 3, "cited": [1, 2], "missing": [3], "unexecuted": [2],
        })
        self.assertEqual(parse_ac_gate("[AC-1] exit0", ["a"])["cited"], [1])
        self.assertEqual(parse_ac_gate(None, ["a"])["missing"], [1])
        for empty in (None, []):
            self.assertIsNone(parse_ac_gate(report, empty))

    def test_view_uses_full_report_and_bounds_redacted_hint(self):
        task = {"status": "completed", "output": "x" * 3000 + "\n[AC-1] exit 0\n[AC-2] 未执行"}
        self.assertNotIn("ac_gate", DispatchManager._format_task_view(task))
        task["acceptance"] = ["first", "second", "TEST_TOKEN=dummy " + "长" * 150]
        view = DispatchManager._format_task_view(task)
        self.assertTrue(view["output_truncated"])
        self.assertEqual(view["status"], "completed")
        self.assertEqual(view["ac_gate"]["missing"], [3])
        self.assertIn("Not run [AC-2] second", view["hint"])
        self.assertNotIn("dummy", view["hint"])
        self.assertNotIn("已验证", view["hint"])
        excerpt = view["hint"].split("[AC-3] ")[1].split(" Not run")[0]
        self.assertIn("[REDACTED:env]", excerpt)
        self.assertLessEqual(len(excerpt), 80)
        task["status"] = "running"
        self.assertNotIn("ac_gate", DispatchManager._format_task_view(task))


class ReportParseTests(unittest.TestCase):
    def test_markdown_headers(self):
        for c, s, p in (("Conclusion", "Status", "Pending"), ("结论", "状态", "待裁决"), ("結論", "状態", "要判断")):
            output = f"  - **{c}:** done\n* **{s}**：✅\n- {p}: A/B"
            self.assertEqual(parse_report(output), {
                "conclusion": "done", "status": "✅", "pending": "A/B", "conform": True,
            })

    def test_header_limit_does_not_limit_contract(self):
        output = "\n" * 24 + "Conclusion: done\nStatus: ✅\nPending: A/B\n[AC-1] exit 0"
        self.assertEqual(parse_report(output), {
            "conclusion": "done", "status": "", "pending": None, "conform": False,
        })
        self.assertIsNone(parse_report("\n" + output))
        self.assertEqual(parse_ac_gate(output, ["test"])["cited"], [1])

    def test_seven_fields(self):
        self.assertEqual(parse_report(REPORT), {
            "conclusion": "修复完成，可签收", "status": "✅", "pending": None, "conform": True,
        })

    def test_fullwidth_first_conclusion_last_decision(self):
        output = "前言\r\n结论：待核验\r\n状态：⚠️部分/待核验\n结论: 重复\n待裁决: 无\n待裁决： 选项A/B "
        self.assertEqual(parse_report(output), {
            "conclusion": "待核验", "status": "⚠️", "pending": "选项A/B", "conform": True,
        })

    def test_empty_decision_overrides_earlier_value(self):
        for value in ("无", "无。", "无（§4 三问已列，决策人：用户）", "无 (no blockers)", "暂无", "None", "N/A", "-", "   "):
            with self.subTest(value=value):
                result = parse_report(f"结论: 受阻\n状态: ❌受阻\n待裁决: A\n待裁决: {value}")
                self.assertIsNone(result["pending"])
                self.assertEqual(result["status"], "❌")
        real_pending = parse_report("结论: 待核验\n状态: ⚠️\n待裁决: 无法确定选 A 还是 B")
        self.assertEqual(real_pending["pending"], "无法确定选 A 还是 B")

    def test_limits(self):
        result = parse_report("结论:" + "长" * 500 + "\n状态: ✅" + "字" * 500 + "\n待裁决:" + "问" * 500)
        self.assertEqual(result["conclusion"], "长" * 80)
        self.assertLessEqual(len(result["status"]), 12)
        self.assertEqual(result["pending"], "问" * 120)

    def test_missing_or_invalid_status(self):
        for suffix in ("", "\n状态: 未知"):
            self.assertFalse(parse_report("结论: 缺状态" + suffix)["conform"])

    def test_malformed(self):
        for value in (
            None, 3, object(), [], {}, b"bad", "", "\ufffd\x00", "正文结论: 非行首",
            "状态: ✅", "结论：  ", "结论: \ufffd", "结论: \ud800", "结论: \x00",
        ):
            with self.subTest(value=value):
                self.assertIsNone(parse_report(value))


class MonitorTaskToolsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = TaskStore(self.root)
        self.store.create_task("demo", {"status": "failed", "working_dir": str(self.root)})
        self.srv = server.build_server(state_dir=self.root, compact_mode=False)

    def call(self, name, **args):
        return self.srv.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args},
        })["result"]

    @patch("server.inspect_worktree_diff")
    def test_diff_summary_uses_stored_directory(self, inspect):
        inspect.return_value = {
            "status_short": "M tracked\n?? new/",
            "untracked_files": ["new/a", "new/b"],
            "diff_stat": "TEST_TOKEN=dummy | 1 +",
            "diff": "private patch",
        }
        result = self.call("monitor_task_diff", task_id="demo")
        inspect.assert_called_once_with(str(self.root), summary_only=True, timeout=5.0)
        self.assertFalse(result["isError"])
        summary = result["structuredContent"]
        self.assertEqual(summary["changed_file_count"], 3)
        self.assertEqual(summary["untracked_count"], 2)
        self.assertEqual(summary["diff_stat"], "TEST_TOKEN=[REDACTED:env] | 1 +")
        self.assertFalse(summary["timed_out"])
        self.assertIsNone(summary["error"])
        self.assertNotIn("private patch", str(result))

    @patch("server.inspect_worktree_diff")
    def test_diff_rejects_unknown_task_missing_directory_and_extra_args(self, inspect):
        self.store.create_task("empty", {"status": "completed"})
        for args, message in (
            ({"task_id": "missing"}, "Task not found"),
            ({"task_id": "empty"}, "working_dir"),
            ({"task_id": "demo", "working_dir": ".."}, "Unexpected"),
            ({"task_id": "demo", "worktree_path": ".."}, "Unexpected"),
            ({"task_id": 1}, "task_id"),
        ):
            with self.subTest(args=args):
                result = self.call("monitor_task_diff", **args)
                self.assertTrue(result["isError"])
                self.assertIn(message, result["content"][0]["text"])
        inspect.assert_not_called()

    @patch("server.inspect_worktree_diff")
    def test_diff_timeout_and_git_errors(self, inspect):
        inspect.side_effect = [
            {"error": "timeout TEST_TOKEN=dummy", "timed_out": True},
            ValueError("Worktree path does not exist: TEST_TOKEN=dummy"),
        ]
        for timed_out in (True, False):
            result = self.call("monitor_task_diff", task_id="demo")
            self.assertTrue(result["isError"])
            self.assertNotIn("dummy", str(result))
            self.assertIs(result["structuredContent"]["timed_out"], timed_out)
            self.assertIn("[REDACTED:env]", result["structuredContent"]["error"])

    @patch.object(server.QuotaService, "get_cached_quotas", return_value={})
    def test_ack_persists_without_changing_status(self, _quotas):
        def snapshot():
            return self.call("monitor_snapshot")["structuredContent"]["tasks"][0]

        self.assertIs(snapshot()["acked"], False)
        for expected, args in ((True, {}), (False, {"acked": False})):
            result = self.call("monitor_ack_task", task_id="demo", round=1, **args)
            self.assertFalse(result["isError"])
            self.assertIs(result["structuredContent"]["acked"], expected)
            record = TaskStore(self.root).get_task("demo")
            self.assertIs(record["acked"], expected)
            self.assertEqual(record["status"], "failed")
            self.assertIs(snapshot()["acked"], expected)
            self.assertNotIn("acked", str(self.call("open_monitor")))
        self.assertTrue(self.call("monitor_ack_task", task_id="missing", round=1)["isError"])
        self.assertTrue(self.call("monitor_ack_task", task_id="demo", round=1, acked="false")["isError"])
        self.assertIs(snapshot()["acked"], False)

    @patch.object(server.QuotaService, "get_cached_quotas", return_value={})
    def test_both_ack_channels_and_notes(self, _quotas):
        output = REPORT.replace("待裁决: 无", "待裁决: 选 A/B")
        self.store.update_task("demo", output=output)
        for name in ("ack_task", "monitor_ack_task"):
            for acked in (True, False):
                result = self.call(name, task_id="demo", round=1, acked=acked, note="  " + "放" * 201 + "  ")
                self.assertFalse(result["isError"])
                snapshot = self.call("monitor_snapshot")["structuredContent"]["tasks"][0]
                detail = self.call("monitor_task_detail", task_id="demo")["structuredContent"]
                self.assertEqual(detail["output"], output)
                self.assertEqual(snapshot["report"]["pending"], "选 A/B")
                for item in (result["structuredContent"], snapshot, detail, TaskStore(self.root).get_task("demo")):
                    self.assertIs(item["acked"], acked)
                    self.assertEqual(item["acked_round"], 1 if acked else None)
                    self.assertEqual(item["ack_note"], "放" * 200 if acked else None)

    def test_ack_rejects_invalid_requests(self):
        for name in ("ack_task", "monitor_ack_task"):
            self.assertTrue(self.call(name, task_id="missing", round=1)["isError"])
            self.assertTrue(self.call(name, task_id="demo")["isError"])
            for value in (True, False, 0, -1, 1.0, "1", None, 2):
                result = self.call(name, task_id="demo", round=value)
                self.assertTrue(result["isError"])
                self.assertIn("current round: 1", result["content"][0]["text"])
            self.assertTrue(self.call(name, task_id="demo", round=1, note=123)["isError"])
        self.store.update_task("demo", rounds=2, acked_round=2, ack_note="ok")
        for name in ("ack_task", "monitor_ack_task"):
            result = self.call(name, task_id="demo", round=1, acked=False)
            self.assertTrue(result["isError"])
            self.assertIn("current round: 2", result["content"][0]["text"])
            self.assertEqual(self.store.get_task("demo")["ack_note"], "ok")
        self.store.update_task("demo", status="running", rounds=3)
        for name in ("ack_task", "monitor_ack_task"):
            result = self.call(name, task_id="demo", round=3)
            self.assertTrue(result["isError"])
            self.assertIn("running", result["content"][0]["text"])

    @patch.object(server.QuotaService, "get_cached_quotas", return_value={})
    def test_revision_clears_output_even_on_exception(self, _quotas):
        self.store.update_task("demo", worker="codex", session_id="resume",
                               output=REPORT.replace("待裁决: 无", "待裁决: 选 A/B"))
        self.assertFalse(self.call("ack_task", task_id="demo", round=1, note="通过")["isError"])
        manager = DispatchManager(self.root)
        observed = []

        def capture():
            observed.append((self.call("monitor_snapshot")["structuredContent"]["tasks"][0],
                             self.call("monitor_task_detail", task_id="demo")["structuredContent"]))

        def fail(**kwargs):
            capture()
            raise RuntimeError("forced failure")

        with patch("dispatcher.manager.run_codex_task", side_effect=fail):
            manager.revise_task("demo", "retry", wait_seconds=10)
        capture()
        self.assertEqual([t["status"] for t, _ in observed], ["running", "failed"])
        self.assertIn("forced failure", observed[-1][0]["error"])
        for snapshot, detail in observed:
            self.assertIsNone(snapshot["report"])
            self.assertEqual(detail["output"], "")
            for item in (snapshot, detail):
                self.assertEqual(item["rounds"], 2)
                self.assertIs(item["acked"], False)
                self.assertIsNone(item["ack_note"])

    def test_monitor_bundle_report_badge(self):
        html = (Path(__file__).resolve().parents[1] / "ui/dist/monitor.html").read_text(encoding="utf-8")
        for marker in ("report_conform", "Missing or invalid report conclusion or status", "output_preview"):
            self.assertIn(marker, html)

    def test_monitor_bundle_ack_controls(self):
        html = (Path(__file__).resolve().parents[1] / "ui/dist/monitor.html").read_text(encoding="utf-8")
        for marker in ("Resolve & sign off", "data-ack-id", "monitor_ack_task", "acked_round", "ack_note"):
            self.assertIn(marker, html)
        self.assertRegex(html, r'monitor_ack_task".{0,80}round:\w+\.rounds\|\|1')


class MonitorReportTests(unittest.TestCase):
    def snapshot(self, *records):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(TaskStore, "list_tasks", return_value=list(records)),
            patch.object(server.QuotaService, "get_cached_quotas", return_value={}),
        ):
            srv = server.build_server(state_dir=Path(tmp), compact_mode=False)
            response = srv.handle_message({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "monitor_snapshot", "arguments": {}},
            })
            return response["result"]["structuredContent"]["tasks"]

    def test_ack_requires_matching_positive_integer_round(self):
        tasks = self.snapshot({"acked": True}, {"acked_round": True}, {"acked_round": 1, "rounds": True},
                              {"acked_round": 0, "rounds": 0}, {"acked_round": 1, "rounds": 2},
                              {"acked_round": 1})
        self.assertEqual([t["acked"] for t in tasks], [False] * 5 + [True])

    def test_structured_metadata_and_unlinked_benchmark_child(self):
        from datetime import datetime
        task, = self.snapshot(
            {"label": "Explain [盲测评委]", "benchmark_id": None, "role": "scout", "created_at": 1700000000},
            {"label": "Anonymous", "benchmark_id": "bench_123"},
        )
        self.assertEqual(task["role"], "scout")
        self.assertEqual(task["created_at"], 1700000000)
        self.assertEqual(datetime.fromisoformat(task["created_at_iso"]).timestamp(), task["created_at"])

    def test_snapshot_preserves_task_status_and_handles_old_records(self):
        task, partial, *others = self.snapshot(
            {"status": "completed", "output": "结论：待定\n状态：⚠️部分\n待裁决: 选项A/B"},
            {"output": "结论: 缺状态"}, {}, {"output": 42}, {"output": "done"},
        )
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["report"], {"conclusion": "待定", "status": "⚠️", "pending": "选项A/B"})
        self.assertIs(task["report_conform"], True)
        self.assertEqual(partial["report"]["conclusion"], "缺状态")
        self.assertIs(partial["report_conform"], False)
        for item in others:
            self.assertIsNone(item["report"])
            self.assertIs(item["report_conform"], False)

    def test_redaction_precedes_truncation(self):
        # A truncated key prefix alone would be too short for the credential filter.
        key = "sk-" + "z" * 30
        output = f"结论: {'a' * 60} {key}\n状态: ✅ {key}\n\n待裁决: {'b' * 100} {key}"
        task, = self.snapshot({"output": output})
        self.assertNotIn("sk-", str(task))
        self.assertEqual(task["report"]["conclusion"], "a" * 60 + " [REDACTED:api-key]")
        self.assertEqual(task["report"]["pending"], "b" * 100 + " [REDACTED:api-key]")
        self.assertEqual(task["report"]["status"], "✅")

    def test_snapshot_excludes_benchmark_subtasks(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(server.QuotaService, "get_cached_quotas", return_value={}),
        ):
            srv = server.build_server(state_dir=Path(tmp), compact_mode=False)
            from dispatcher.benchmark import BenchmarkStore
            BenchmarkStore(Path(tmp)).create(
                "bench_1",
                {
                    "title": "盲测样例",
                    "category": "coding",
                    "status": "completed",
                    "candidates": [{"task_id": "cand_task_1"}],
                    "judge": {"task_id": "judge_task_1"},
                },
            )
            records = [
                {"task_id": "normal_1", "label": "1222｜功能｜正常派单", "status": "completed"},
                {"task_id": "cand_task_1", "label": "普通标题但在盲测记录内", "status": "completed"},
                {"task_id": "judge_task_1", "label": "评委任务", "status": "completed"},
                {"task_id": "legacy_cand", "label": "1222｜研究｜[盲测候选 1] 历史任务", "status": "completed"},
                {"task_id": "legacy_judge", "label": "[盲测评委] 历史任务", "status": "completed"},
            ]
            with patch.object(TaskStore, "list_tasks", return_value=records):
                response = srv.handle_message({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "monitor_snapshot", "arguments": {}},
                })
            tasks = response["result"]["structuredContent"]["tasks"]
            self.assertEqual([t["task_id"] for t in tasks], ["normal_1"])
