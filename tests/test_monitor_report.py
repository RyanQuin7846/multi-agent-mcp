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
        self.assertIn("未执行 [AC-2] second", view["hint"])
        self.assertNotIn("dummy", view["hint"])
        self.assertNotIn("已验证", view["hint"])
        excerpt = view["hint"].split("[AC-3] ")[1].split(" 未执行")[0]
        self.assertIn("[REDACTED:env]", excerpt)
        self.assertLessEqual(len(excerpt), 80)
        task["status"] = "running"
        self.assertNotIn("ac_gate", DispatchManager._format_task_view(task))


class ReportParseTests(unittest.TestCase):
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
            result = self.call("monitor_ack_task", task_id="demo", **args)
            self.assertFalse(result["isError"])
            self.assertIs(result["structuredContent"]["acked"], expected)
            record = TaskStore(self.root).get_task("demo")
            self.assertIs(record["acked"], expected)
            self.assertEqual(record["status"], "failed")
            self.assertIs(snapshot()["acked"], expected)
            self.assertNotIn("acked", str(self.call("open_monitor")))
        self.assertTrue(self.call("monitor_ack_task", task_id="missing")["isError"])
        self.assertTrue(self.call("monitor_ack_task", task_id="demo", acked="false")["isError"])
        self.assertIs(snapshot()["acked"], False)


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
