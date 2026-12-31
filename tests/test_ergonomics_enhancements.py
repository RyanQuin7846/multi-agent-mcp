"""Synchronous monitor, PR handoff and dependency checks."""

import io
import json
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import server
from dispatcher.manager import DispatchManager
from dispatcher.report_format import REPORT_FORMAT
from scripts import magent


class TempCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.root = Path(temp.name).resolve()

        def cleanup():
            for attempt in range(5):
                try:
                    temp.cleanup()
                    return
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.2)

        self.addCleanup(cleanup)


class MonitorTests(TempCase):
    def test_runtime(self):
        task = {"status": "running", "updated_at": 10}
        derive = server._derive_runtime_state
        self.assertEqual(derive(task, 189)["runtime_state"], "working")
        self.assertEqual(derive(task, 190), dict(runtime_state="idle", stall_seconds=180, context_estimate=None))
        for line in ("Waiting for approval", "Proceed? [y/N]", "rate limit exceeded", "Quota exhausted"):
            task["logs"] = [line]
            self.assertEqual(derive(task, 200)["runtime_state"], "blocked")
        task.update(status="completed", worker="deepseek", usage={"last_input_tokens": 96000, "input_tokens": 1})
        self.assertEqual(derive(task), dict(runtime_state=None, stall_seconds=None, context_estimate={
            "tokens": 96000, "window_tokens": 128000, "percent": 75.0, "estimated": True}))

        for last in (None, 0, -1, "96000", True):
            task["usage"]["last_input_tokens"] = last
            self.assertIsNone(derive(task)["context_estimate"])

    def test_monitor_and_bundle(self):
        mgr = DispatchManager(self.root)
        mgr.store.create_task("one", {"worker": "claude", "status": "running", "logs": ["Permission required"],
                                      "usage": {"input_tokens": 100000, "cache_read_tokens": 40000,
                                                "cache_write_tokens": 10000}})
        srv = server.build_server(state_dir=self.root, compact_mode=False)

        def call(name, **args):
            return srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": name, "arguments": args}})["result"]["structuredContent"]

        with mock.patch.object(server.QuotaService, "get_cached_quotas", return_value={}):
            snapshot = call("monitor_snapshot")["tasks"][0]
        for item in (snapshot, call("monitor_task_detail", task_id="one")):
            self.assertEqual(item["runtime_state"], "blocked")
            self.assertGreaterEqual(item["stall_seconds"], 0)
            self.assertIsNone(item["context_estimate"])
        bundle = (Path(__file__).resolve().parents[1] / "ui/dist/monitor.html").read_text(encoding="utf-8")
        for marker in ("runtime_state", "stall_seconds", "context_estimate", "Estimated context", "manually compacting"):
            self.assertTrue(marker in bundle, marker)


    def test_monitor_review_and_polling(self):
        ui = Path(__file__).resolve().parents[1] / "ui"
        source = (ui / "src/app.ts").read_text(encoding="utf-8")
        bundle = (ui / "dist/monitor.html").read_text(encoding="utf-8")
        for marker in ("AC cited", "Diff stat", "detail-sticky-footer", "data-detail-key",
                       'id="btn-detail-close"', "detail-alert", "Citations are self-reported"):
            self.assertTrue(marker in bundle, marker)
        for obsolete in ("Usage review", "View diff", "Input 8", "max-height: 460px"):
            self.assertFalse(obsolete in bundle, obsolete)
        self.assertNotIn("formatUsageSummary", source)
        self.assertNotIn("quotas.cache_age_seconds", source)
        self.assertLess(source.index("<h4>${tr('Final output')}"), source.index('data-detail-key="acceptance"'))
        for marker in ("drawerStates.get(selectedTaskId)", "body.scrollTop = state.scrollTop",
                       "addEventListener('toggle'", "snapshot.tasks?.some((task) => task.status === 'running')",
                       "pollTimer == null || pollIntervalMs !== desiredMs", "window.clearInterval(pollTimer)", "fetchSnapshot(true)"):
            self.assertIn(marker, source)
        self.assertRegex(source, r"if \(acked && selectedTaskId === taskId\) \{\s*closeTaskDetail\(\);\s*return;")


class DependencyTests(TempCase):
    def setUp(self):
        super().setUp()
        self.mgr = DispatchManager(self.root / "state")
        for status in ("running", "completed", "failed", "interrupted", "cancelled"):
            self.mgr.store.create_task(status, {"status": status, "output": "First line\nSecond line",
                                                "files_touched": [f"file{i}" for i in range(6)]})

    def dispatch(self, ids, allow=False):
        with mock.patch("dispatcher.manager.is_worker_enabled", return_value=True):
            return self.mgr.dispatch_task("codex", "Review", str(self.root), depends_on=ids, allow_failed_deps=allow)

    def test_gate(self):
        for ids in ([""], [" "], [1], ["completed"] * 2, list(map(str, range(9))), "completed"):
            with self.assertRaisesRegex(ValueError, "unique"):
                self.dispatch(ids)
        with self.assertRaisesRegex(ValueError, "missing"):
            self.dispatch(["missing"])
        with self.assertRaisesRegex(ValueError, "check_task.*running.*wait_seconds=120"):
            self.dispatch(["running"], True)
        with self.assertRaisesRegex(ValueError, "failed.*cancelled.*interrupted"):
            self.dispatch(["failed", "cancelled", "interrupted"])

    def test_mcp_schema_and_forwarding(self):
        srv = server.build_server(state_dir=self.root / "state")
        tools = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        props = next(t for t in tools if t["name"] == "dispatch_task")["inputSchema"]["properties"]
        self.assertEqual(props["depends_on"]["maxItems"], 8)
        self.assertFalse(props["allow_failed_deps"]["default"])
        args = dict(worker="codex", prompt="Review", working_dir=str(self.root),
                    depends_on=["failed"], allow_failed_deps=True)
        with mock.patch.object(DispatchManager, "dispatch_task", return_value={"status": "running"}) as dispatch:
            srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                "params": {"name": "dispatch_task", "arguments": args}})
        self.assertEqual(dispatch.call_args.kwargs["depends_on"], ["failed"])
        self.assertTrue(dispatch.call_args.kwargs["allow_failed_deps"])

    def test_handoff(self):
        for ids, allow in ((["completed"], False), (["failed"], True), (None, False)):
            with (mock.patch.object(self.mgr, "_launch_round", return_value={}) as launch,
                  mock.patch.object(self.mgr, "_apply_quota_guard", return_value=(None, None, None, None, None))):
                self.dispatch(ids, allow)
            args = launch.call_args.kwargs
            record = self.mgr.store.get_task(args["task_id"])
            if ids is None:
                self.assertNotIn("depends_on", record)
                self.assertEqual(args["prompt"], "Review\n\n" + REPORT_FORMAT)
                continue
            self.assertEqual(server._build_task_detail(record)["depends_on"], ids)
            self.assertTrue(args["prompt"].startswith("Upstream task context:"))
            for value in (ids[0], "First line", "file4", "Review"):
                self.assertIn(value, args["prompt"])
            for value in ("Second line", "file5"):
                self.assertNotIn(value, args["prompt"])


class PRTests(TempCase):
    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("commit", "--allow-empty", "-m", "base")
        self.git("checkout", "-b", "feature")
        (self.repo / "new file").write_text("hello", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-m", "change")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.email=test@example.org", "-c", "user.name=Test",
                        "-c", "commit.gpgsign=false", *args], cwd=self.repo, capture_output=True, check=True)

    def cli(self, *args, success=True):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = magent.main(["--repo", str(self.repo), "--state-dir", str(self.root), "--json",
                                "worktree", "pr", *args])
        self.assertEqual(code == 0, success, out.getvalue())
        return json.loads(out.getvalue())

    def test_preview(self):
        with mock.patch.object(magent.shutil, "which") as which:
            result = self.cli()
            which.assert_not_called()
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["changed_files"], ["new file"])
        self.assertIn("Diff stat", result["body"])
        self.assertNotIn("Task verification", result["body"])
        task = {"status": "completed", "verdict": "pass", "acceptance": ["check"], "output": "[AC-1] exit 0"}
        (self.root / "tasks.json").write_text(json.dumps({"tasks": {"a": task}}), encoding="utf-8")
        result = self.cli("--task-id", "a")
        self.assertEqual(result["task"]["ac_gate"]["cited"], [1])
        for value in ("completed", "pass", "Task verification"):
            self.assertIn(value, result["body"])

    def test_guards(self):
        self.assertIn("base", self.cli("--base", "missing", success=False)["error"])
        self.assertIn("base branch", self.cli("--base", "feature", "--create", success=False)["error"])
        with mock.patch.object(magent.shutil, "which", return_value=None):
            self.assertIn("gh not found", self.cli("--create", success=False)["error"])
        (self.repo / "dirty").touch()
        self.assertIn("dirty", self.cli("--create", success=False)["error"])
        self.repo = self.root
        self.assertIn("outside a git repository", self.cli(success=False)["error"])

    def test_create(self):
        run = subprocess.run
        commands = []

        def intercept(cmd, **kwargs):
            if cmd[0] == "mock-gh":
                if "--draft" not in cmd:
                    return subprocess.CompletedProcess(cmd, 1, "", "authentication required")
                commands.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, "PR URL\n", "")
            return run(cmd, **kwargs)

        with (mock.patch.object(magent.shutil, "which", return_value="mock-gh"),
              mock.patch.object(subprocess, "run", side_effect=intercept)):
            result = self.cli("--create", "--draft", "--title", "Test")
            self.assertIn("authentication required", self.cli("--create", success=False)["error"])
        self.assertEqual(result["url"], "PR URL")
        self.assertEqual(commands, [["mock-gh", "pr", "create", "--base", "main", "--title", "Test",
                                     "--body", result["body"], "--draft"]])
