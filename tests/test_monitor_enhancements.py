"""The inline review mini-app and the Monitor Agent Dock."""

import json
import tempfile
import unittest
from pathlib import Path

import server
from dispatcher.store import TaskStore


ROOT = Path(__file__).resolve().parents[1]


class _Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def build(self, compact=False):
        return server.build_server(state_dir=self.root, compact_mode=compact)

    @staticmethod
    def rpc(srv, method, **params):
        return srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def call(self, srv, tool, **args):
        return self.rpc(srv, "tools/call", name=tool, arguments=args)["result"]


class CompactModeTests(_Base):
    def test_compact_mode_has_no_review_app(self):
        srv = self.build(compact=True)
        names = {t["name"] for t in self.rpc(srv, "tools/list")["result"]["tools"]}
        self.assertFalse({"open_monitor", "review_tasks", "monitor_review_submit"} & names)
        self.assertEqual(self.rpc(srv, "resources/list")["result"]["resources"], [])


class ReviewTests(_Base):
    def setUp(self):
        super().setUp()
        store = TaskStore(self.root)
        for task_id, record in {
            "done": {"status": "completed", "label": "Ship it", "output": "Conclusion: ok\nStatus: ✅"},
            "acked": {"status": "completed", "acked_round": 1},
            "broken": {"status": "failed", "error": "TEST_TOKEN=dummy boom"},
            "stopped": {"status": "cancelled"},
            "partial": {"status": "cancelled", "files_touched": ["a.py"]},
            "busy": {"status": "running", "logs": ["[out] working"]},
            "waiting": {"status": "running", "logs": ["approval required"]},
            "child": {"status": "failed", "benchmark_id": "bench_1"},
        }.items():
            store.create_task(task_id, {"worker": "codex", **record})
        self.srv = self.build()

    def items(self):
        result = self.call(self.srv, "review_tasks")
        return {t["task_id"]: t for t in result["structuredContent"]["tasks"]}

    def test_lists_only_tasks_needing_attention(self):
        items = self.items()
        self.assertEqual(set(items), {"done", "broken", "partial", "waiting"})
        self.assertEqual(items["waiting"]["status"], "blocked")
        self.assertEqual((items["done"]["title"], items["done"]["round"], items["done"]["acked"]), ("Ship it", 1, False))
        self.assertNotIn("dummy", json.dumps(self.call(self.srv, "review_tasks")))

    def test_submit_signs_off_only_approvals(self):
        result = self.call(self.srv, "monitor_review_submit", decisions=[
            {"task_id": "done", "round": 1, "decision": "approve", "reason": "ignored note"},
            {"task_id": "broken", "round": 1, "decision": "reject", "reason": "retry\nTEST_TOKEN=dummy"},
            {"task_id": "partial", "round": 1, "decision": "hold", "reason": "after release"},
            {"task_id": "waiting", "round": 1, "decision": "approve"},
        ])
        content = result["structuredContent"]
        self.assertEqual([r["acked"] for r in content["results"]], [True, False, False, False])
        lines = content["summary"].splitlines()
        self.assertEqual(lines[1], "- Approve: done (R1) Ship it [signed off]")
        self.assertTrue(lines[2].startswith("- Reject: broken (R1) — retry "), lines[2])
        self.assertEqual(lines[3], "- Hold: partial (R1) — after release")
        self.assertIn("not recorded", lines[4])
        self.assertNotIn("dummy", content["summary"])
        self.assertEqual(set(self.items()), {"broken", "partial", "waiting"})

    def test_discuss_note_and_optional_omission(self):
        result = self.call(self.srv, "monitor_review_submit", decisions=[
            {"task_id": "done", "round": 1, "decision": "discuss", "reason": "  which\n option? "},
            {"task_id": "broken", "round": 1, "decision": "hold"},
        ])
        self.assertEqual(result["structuredContent"]["summary"].splitlines()[1:], [
            "- Discuss: done (R1) Ship it — which option?",
            "- Hold: broken (R1)",
        ])

    def test_malformed_batch_signs_nothing(self):
        result = self.call(self.srv, "monitor_review_submit", decisions=[
            {"task_id": "done", "round": 1, "decision": "approve"},
            {"task_id": "broken", "round": "1", "decision": "approve"},
        ])
        self.assertTrue(result["isError"])
        self.assertIn("done", self.items())

    def test_resource_and_metadata(self):
        tools = {t["name"]: t for t in self.rpc(self.srv, "tools/list")["result"]["tools"]}
        uri = "ui://multi-agent-dispatcher/review.html"
        self.assertEqual(tools["review_tasks"]["_meta"]["ui"]["resourceUri"], uri)
        self.assertEqual(tools["monitor_review_submit"]["_meta"]["ui"]["visibility"], ["app"])
        html = self.rpc(self.srv, "resources/read", uri=uri)["result"]["contents"][0]["text"]
        for marker in ("monitor_review_submit", "Send decisions", "Approve", "Reject", "Discuss", "Hold",
                       "Reason (optional)", "Topic or question (optional)", "Hold reason (optional)", "--bg-grouped"):
            self.assertIn(marker, html)


class AgentDockBundleTests(unittest.TestCase):
    def test_monitor_bundle_has_dock(self):
        html = (ROOT / "ui/dist/monitor.html").read_text(encoding="utf-8")
        for marker in ("data-select-id", "btn-dock-attach", "btn-dock-send", "btn-dock-clear",
                       "updateModelContext", "sendMessage", "clipboard", ".agent-dock"):
            self.assertIn(marker, html)


if __name__ == "__main__":
    unittest.main()
