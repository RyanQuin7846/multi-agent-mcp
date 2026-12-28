"""Monitor audit fields, dispatch baselines, Claude stream-json, revise timeouts and audit exclusions."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import server
from dispatcher import manager as manager_mod
from dispatcher import worktree
from dispatcher.store import TaskStore
from dispatcher.workers import claude_worker


def _temp_root(case: unittest.TestCase) -> Path:
    temp = tempfile.TemporaryDirectory()

    def cleanup() -> None:
        for attempt in range(5):
            try:
                temp.cleanup()
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.2)

    case.addCleanup(cleanup)
    return Path(temp.name).resolve()


def _call(srv, name: str, **args):
    return srv.handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": args},
    })["result"]


class MonitorAuditFieldTests(unittest.TestCase):
    def test_snapshot_and_detail_expose_gate_and_audit(self) -> None:
        root = _temp_root(self)
        audit = {"status": "changed", "violations": ["a.txt"], "note": ""}
        store = TaskStore(root)
        store.create_task("done", {
            "status": "completed", "acceptance": ["first", "second"],
            "output": "[AC-1] exit 0", "read_only_audit": audit,
        })
        srv = server.build_server(state_dir=root, compact_mode=False)
        with mock.patch.object(server.QuotaService, "get_cached_quotas", return_value={}):
            snapshot = _call(srv, "monitor_snapshot")["structuredContent"]["tasks"][0]
        detail = _call(srv, "monitor_task_detail", task_id="done")["structuredContent"]
        for item in (snapshot, detail):
            self.assertEqual(item["ac_gate"]["missing"], [2])
            self.assertEqual(item["read_only_audit"], audit)
        self.assertEqual(detail["acceptance"], ["first", "second"])

        store.update_task("done", status="running")
        detail = _call(srv, "monitor_task_detail", task_id="done")["structuredContent"]
        self.assertIsNone(detail["ac_gate"])

    def test_bundle_renders_audit_fields(self) -> None:
        html = (Path(__file__).resolve().parents[1] / "ui/dist/monitor.html").read_text(encoding="utf-8")
        for marker in ("ac_gate", "read_only_audit", "preexisting_dirty_count"):
            self.assertIn(marker, html)


class BaselineDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = _temp_root(self)
        self.repo = self.base / "repo"
        self.repo.mkdir()

    def git(self, *args: str) -> str:
        result = worktree._run_git(["-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit(self, name: str, text: str) -> None:
        (self.repo / name).write_text(text, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-m", name)

    def diff(self, base: str | None, dirty: list[str]) -> dict:
        state = self.base / "state"
        TaskStore(state).create_task("t", {
            "status": "completed", "working_dir": str(self.repo),
            "base_commit": base, "base_dirty_paths": dirty,
        })
        srv = server.build_server(state_dir=state, compact_mode=False)
        return _call(srv, "monitor_task_diff", task_id="t")

    def test_committed_work_is_counted_and_preexisting_dirt_annotated(self) -> None:
        self.git("init")
        self.commit("kept.txt", "one")
        (self.repo / "dirty.txt").write_text("before dispatch", encoding="utf-8")
        base, dirty = worktree.capture_baseline(self.repo)
        self.assertEqual(base, self.git("rev-parse", "HEAD"))
        self.assertEqual(dirty, ["dirty.txt"])

        self.commit("worker.txt", "committed by worker")
        result = self.diff(base, dirty)["structuredContent"]
        self.assertEqual(result["base_commit"], base)
        self.assertEqual(result["changed_file_count"], 2)
        self.assertIn("worker.txt", result["diff_stat"])
        self.assertEqual(result["preexisting_dirty_paths"], ["dirty.txt"])

    def test_unborn_head_diffs_against_empty_tree(self) -> None:
        self.git("init")
        base, dirty = worktree.capture_baseline(self.repo)
        self.assertIsNotNone(base)
        self.commit("first.txt", "first")
        result = self.diff(base, dirty)
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"]["changed_file_count"], 1)

    def test_non_git_directory_has_no_baseline(self) -> None:
        failed = mock.Mock(returncode=128, stdout="", stderr="fatal: not a git repository")
        with mock.patch.object(worktree, "_run_git", return_value=failed):
            self.assertEqual(worktree.capture_baseline(self.repo), (None, []))

    def test_dispatch_records_baseline(self) -> None:
        mgr = manager_mod.DispatchManager(self.base / "state")
        done = manager_mod.WorkerResult(ok=True, output="done", session_id="s")
        with (
            mock.patch.object(manager_mod, "capture_baseline", return_value=("abc1234", ["x"])),
            mock.patch.object(manager_mod, "run_codex_task", return_value=done),
        ):
            view = mgr.dispatch_task("codex", "p", str(self.repo), wait_seconds=15)
        record = mgr.store.get_task(view["task_id"])
        self.assertEqual((record["base_commit"], record["base_dirty_paths"]), ("abc1234", ["x"]))


def _event(kind: str, **fields) -> str:
    return json.dumps({"type": kind, "session_id": "stream-sess", **fields})


def _tool(call_id: str, name: str, **args) -> dict:
    return {"type": "tool_use", "id": call_id, "name": name, "input": args}


STREAM = "\n".join([
    _event("system", subtype="init"),
    _event("assistant", message={"id": "m1", "content": [
        {"type": "text", "text": "working"},
        _tool("1", "Edit", file_path="b.py"),
        _tool("2", "Write", file_path="a.py"),
        _tool("3", "Read", file_path="read.py"),
        _tool("4", "NotebookEdit", notebook_path="n.ipynb"),
        _tool("5", "MultiEdit", file_path="b.py"),
        _tool("6", "Edit", file_path="denied.py"),
    ]}),
    _event("user", message={"content": [{"type": "tool_result", "tool_use_id": "6", "is_error": True}]}),
])
RESULT = _event("result", result="final answer", usage={"output_tokens": 7}, total_cost_usd=0.5, num_turns=2)


class ClaudeStreamTests(unittest.TestCase):
    def run_worker(self, stdout: str, *, exit_code: int = 0, stderr: str = "", cancelled: bool = False):
        logs: list[str] = []

        def fake(**kwargs):
            for line in stdout.splitlines():
                kwargs["on_log"](f"[out] {line}")
            self.cmd = kwargs["cmd"]
            return exit_code, stdout, stderr, cancelled

        with (
            mock.patch.object(claude_worker, "find_executable", return_value="claude-bin"),
            mock.patch.object(claude_worker, "run_subprocess_cancellable", side_effect=fake),
        ):
            result = claude_worker.run_claude_task("p", Path.cwd(), threading.Event(), on_log=logs.append)
        return result, logs

    def test_stream_result_usage_files_and_progress(self) -> None:
        result, logs = self.run_worker(f"{STREAM}\n{RESULT}\n")
        self.assertEqual(self.cmd[self.cmd.index("--output-format") + 1], "stream-json")
        self.assertIn("--verbose", self.cmd)
        self.assertTrue(result.ok)
        self.assertEqual((result.output, result.session_id), ("final answer", "stream-sess"))
        self.assertEqual(result.usage, {"output_tokens": 7, "total_cost_usd": 0.5, "num_turns": 2})
        self.assertEqual(result.files_touched, ["b.py", "a.py", "n.ipynb"])
        self.assertIn("[claude] 💬 working", logs)
        self.assertFalse(any(line.startswith("[out]") for line in logs))

    def test_killed_runs_keep_session_and_never_return_raw_events(self) -> None:
        timed_out, _ = self.run_worker(STREAM, exit_code=-1, stderr="Process timed out after 5s.")
        self.assertFalse(timed_out.ok)
        self.assertEqual((timed_out.output, timed_out.session_id), ("", "stream-sess"))
        self.assertEqual(timed_out.files_touched, ["b.py", "a.py", "n.ipynb"])

        cancelled, _ = self.run_worker(STREAM, exit_code=-1, cancelled=True)
        self.assertEqual(cancelled.output, "working")
        self.assertEqual(cancelled.session_id, "stream-sess")


class ReviseTimeoutTests(unittest.TestCase):
    def test_timeout_is_advertised_and_forwarded(self) -> None:
        root = _temp_root(self)
        with mock.patch.object(server.DispatchManager, "revise_task", return_value={"status": "running"}) as revise:
            srv = server.build_server(state_dir=root, compact_mode=False)
            listed = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
            schema = next(tool for tool in listed if tool["name"] == "revise_task")["inputSchema"]
            self.assertIn("timeout_seconds", schema["properties"])
            for args, expected in (({"timeout_seconds": 1800}, 1800), ({}, 900)):
                _call(srv, "revise_task", task_id="t", feedback="f", **args)
                self.assertEqual(revise.call_args.kwargs["timeout_seconds"], expected)


class AuditExclusionTests(unittest.TestCase):
    def test_dependency_trees_skip_limits_but_dist_stays_audited(self) -> None:
        root = _temp_root(self)
        package = root / "ui" / "node_modules" / "pkg"
        package.mkdir(parents=True)
        for index in range(20):
            (package / f"{index}.js").touch()
        (root / "ui" / "dist").mkdir()
        with mock.patch.object(worktree, "_AUDIT_MAX_ENTRIES", 10):
            before = {root: worktree.snapshot_read_only(root)}
            (package / "new.js").touch()
            self.assertEqual(worktree.diff_read_only(before)["status"], "clean")
            (root / "ui" / "dist" / "monitor.html").touch()
            audit = worktree.diff_read_only(before)
        self.assertEqual(audit["violations"], [str(root / "ui" / "dist" / "monitor.html")])


if __name__ == "__main__":
    unittest.main()
