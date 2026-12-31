"""Comprehensive unit & end-to-end tests for multi-agent-mcp (zero third-party dependencies)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dispatcher.manager import DispatchManager
from dispatcher.report_format import REPORT_FORMAT, revision_reminder
from dispatcher.presets import resolve_tier
from dispatcher.workers.base import WorkerResult
from dispatcher import quota as quota_mod
from dispatcher.workers import deepseek_worker
from dispatcher.worktree import cleanup_worktree, create_worktree, inspect_worktree_diff


class TestMultiAgentMCP(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.state_dir = self.base / "state"
        self.workspace = self.base / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        # The post-finish Git probe is covered separately. Avoid holding the
        # temporary workspace open after these tests observe task completion.
        git_status = mock.patch("dispatcher.manager._git_status_files", return_value=[])
        git_status.start()
        self.addCleanup(git_status.stop)
        # Hermetic: ambient model/effort env vars of the developer machine must not leak into default-model tests.
        self._env_patch = mock.patch.dict(os.environ)
        self._env_patch.start()
        for key in (
            "CLAUDE_MODEL", "CLAUDE_HIGH_MODEL", "CLAUDE_EFFORT", "CODEX_MODEL", "CODEX_HIGH_MODEL", "CODEX_EFFORT",
            "DEEPSEEK_MODEL", "DEEPSEEK_REASONER_MODEL", "DEEPSEEK_EFFORT",
        ):
            os.environ.pop(key, None)

    def tearDown(self) -> None:
        self._env_patch.stop()
        for attempt in range(6):
            try:
                self.tmp.cleanup()
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.1)

    def _make_python_cmd_wrapper(self, name: str, py_code: str) -> Path:
        py_file = self.base / f"{name}.py"
        py_file.write_text(py_code, encoding="utf-8")
        if os.name == "nt":
            wrapper = self.base / f"{name}.cmd"
            wrapper.write_text(f'@echo off\n"{sys.executable}" "{py_file}" %*\n', encoding="utf-8")
        else:
            wrapper = self.base / name
            wrapper.write_text(f'#!/bin/sh\n"{sys.executable}" "{py_file}" "$@"\n', encoding="utf-8")
            wrapper.chmod(0o755)
        return wrapper

    def test_mcp_stdio_end_to_end(self) -> None:
        env = os.environ.copy()
        env["MULTI_AGENT_STATE_DIR"] = str(self.state_dir)
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        assert proc.stdin and proc.stdout
        try:
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "agent_doctor", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "resources/list"},
                {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "ui://multi-agent-dispatcher/monitor.html"}},
            ]
            for req in requests:
                proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            proc.stdin.close()

            responses = [json.loads(line) for line in proc.stdout.read().splitlines() if line.strip()]
            self.assertEqual(len(responses), 5)
            by_id = {r["id"]: r for r in responses}

            # 1. initialize (must be first and declare both tools and resources for MCP Apps)
            self.assertEqual(responses[0]["id"], 1)
            self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "multi-agent-dispatcher")
            self.assertIn("resources", by_id[1]["result"]["capabilities"])

            # 2. tools/list
            tools_by_name = {t["name"]: t for t in by_id[2]["result"]["tools"]}
            expected = {
                "agent_doctor",
                "get_quotas",
                "open_monitor",
                "monitor_snapshot",
                "monitor_task_detail",
                "monitor_task_diff",
                "monitor_ack_task",
                "ack_task",
                "monitor_benchmark_detail",
                "monitor_cancel_task",
                "review_tasks",
                "monitor_review_submit",
                "worktree_create",
                "worktree_diff",
                "worktree_cleanup",
                "dispatch_task",
                "revise_task",
                "check_task",
                "cancel_task",
                "blind_benchmark",
                "check_benchmark",
            }
            self.assertEqual(set(tools_by_name.keys()), expected)

            # Verify MCP App metadata on open_monitor and app-only visibility on monitor_snapshot
            open_meta = tools_by_name["open_monitor"].get("_meta") or {}
            self.assertEqual(open_meta["ui"]["resourceUri"], "ui://multi-agent-dispatcher/monitor.html")
            ep_types = {ep["type"] for ep in open_meta["com.google.antigravity/ui"]["entrypoints"]}
            self.assertEqual(ep_types, {"aux_pane", "global"})
            self.assertEqual(tools_by_name["monitor_snapshot"]["_meta"]["ui"]["visibility"], ["app"])
            for name in ("monitor_task_diff", "monitor_ack_task"):
                self.assertEqual(tools_by_name[name]["_meta"]["ui"]["visibility"], ["app"])

            # 3. agent_doctor
            doctor_payload = json.loads(by_id[3]["result"]["content"][0]["text"])
            self.assertIn("workers", doctor_payload)
            self.assertEqual(set(doctor_payload["workers"].keys()), {"claude", "codex", "deepseek"})

            # 4. resources/list & 5. resources/read
            res_list = by_id[4]["result"]["resources"]
            self.assertEqual(len(res_list), 2)
            self.assertEqual({r["mimeType"] for r in res_list}, {"text/html;profile=mcp-app"})
            read_item = by_id[5]["result"]["contents"][0]
            self.assertEqual(read_item["mimeType"], "text/html;profile=mcp-app")
            self.assertIn("Multi-Agent Monitor", read_item["text"])
            self.assertGreater(len(read_item["text"]), 5000)
        finally:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=10)

    def test_git_worktree_lifecycle(self) -> None:
        repo = self.base / "demo-repo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo), check=True, capture_output=True)
        (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

        created = create_worktree(str(repo), "claude", "core-auth")
        self.assertTrue(created["created"])
        self.assertEqual(created["branch"], "agent/claude/core-auth")
        wt_path = Path(created["worktree_path"])
        self.assertTrue(wt_path.exists())

        # Modify a file and add an untracked file
        (wt_path / "README.md").write_text("# Demo Updated\n", encoding="utf-8")
        (wt_path / "auth.py").write_text("def login(): return True\n", encoding="utf-8")

        diff_info = inspect_worktree_diff(str(wt_path))
        self.assertEqual(diff_info["branch"], "agent/claude/core-auth")
        self.assertIn("Demo Updated", diff_info["diff"])
        self.assertIn("auth.py", diff_info["untracked_files"])

        cleaned = cleanup_worktree(str(repo), str(wt_path), delete_branch=True, force=True)
        self.assertTrue(cleaned["removed"])
        self.assertTrue(cleaned["branch_deleted"])
        self.assertFalse(wt_path.exists())

    def test_role_dispatch_contract_and_revision_ceiling(self) -> None:
        import server

        config = self.base / "presets.json"
        config.write_text(json.dumps({"reviewer": {"sandbox_mode": "workspace-write"}}), encoding="utf-8")
        os.environ["MULTI_AGENT_PRESETS_FILE"] = str(config)
        mgr = DispatchManager(self.state_dir)
        args = dict(prompt="review", working_dir=str(self.workspace), wait_seconds=10)
        for role, mode in (("reviewer", "workspace-write"), ("scout", "workspace-write"),
                           ("implementer", "full-access"), ("architect", "full-access")):
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, "sandbox_ceiling"):
                mgr.dispatch_task(**args, role=role, sandbox_mode=mode)
        self.assertEqual(mgr.store.list_tasks(), [])
        result = WorkerResult(ok=True, output="[AC-1] exit 0", session_id="review-session")
        with (
            mock.patch.object(server, "DispatchManager", return_value=mgr),
            mock.patch("dispatcher.manager.run_claude_task", return_value=result) as run,
        ):
            srv = server.build_server(state_dir=self.state_dir, compact_mode=True)
            tools = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
            schema = next(t["inputSchema"] for t in tools if t["name"] == "dispatch_task")
            self.assertEqual(schema["required"], ["prompt", "working_dir"])
            self.assertEqual(schema["properties"]["acceptance"]["maxItems"], 8)
            response = srv.handle_message({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "dispatch_task", "arguments": {
                    **args, "role": "reviewer", "acceptance": ["check", "TEST_TOKEN=dummy"],
                }},
            })["result"]
            self.assertFalse(response.get("isError"), response)
            task = mgr.store.list_tasks()[0]
            self.assertEqual(task["worker"], "claude")
            self.assertEqual(task["role"], "reviewer")
            self.assertEqual(task["sandbox_ceiling"], "read-only")
            self.assertEqual(run.call_args.kwargs["sandbox_mode"], "read-only")
            self.assertEqual((task["model"], task["reasoning_effort"]), resolve_tier("claude", "S2"))
            self.assertEqual(task["acceptance"], ["check", "TEST_TOKEN=[REDACTED:env]"])
            self.assertEqual(run.call_args.kwargs["prompt"],
                             "review\n\n[Acceptance Contract]\n[AC-1] check\n[AC-2] TEST_TOKEN=[REDACTED:env]\n\n" + REPORT_FORMAT)
            self.assertEqual(mgr.check_task(task_id=task["task_id"])["ac_gate"]["missing"], [2])
            with self.assertRaisesRegex(ValueError, "sandbox_ceiling"):
                mgr.revise_task(task["task_id"], "retry", sandbox_mode="workspace-write")
            run.assert_called_once()

    def test_worker_report_delivery(self):
        mgr = DispatchManager(self.state_dir)
        with (
            mock.patch("dispatcher.manager.is_worker_enabled", return_value=True),
            mock.patch.object(mgr, "_apply_quota_guard", return_value=(None,) * 5),
            mock.patch.object(mgr, "_launch_round", return_value={}) as launch,
            mock.patch("dispatcher.manager.format_task_label", return_value="Review") as label,
            mock.patch("dispatcher.manager._SHELL_REQUEST") as shell,
        ):
            shell.search.return_value = None
            for worker in ("claude", "codex", "gemini", "deepseek"):
                mgr.dispatch_task(worker, "Review", str(self.workspace))
                self.assertEqual(label.call_args.kwargs["prompt"], "Review")
                expected = "Review" if worker == "deepseek" else "Review\n\n" + REPORT_FORMAT
                self.assertEqual(launch.call_args.kwargs["prompt"], expected)
            shell.search.assert_called_once_with("Review")
        self.assertIn("自主决策:", REPORT_FORMAT)

    def test_revision_respects_report_opt_out(self):
        mgr = DispatchManager(self.state_dir)
        result = WorkerResult(ok=True, output="done", session_id="test")
        with mock.patch("dispatcher.manager.run_claude_task", return_value=result) as run:
            for enabled in (True, False):
                view = mgr.dispatch_task("claude", "Review", str(self.workspace), wait_seconds=10,
                                         inject_report_format=enabled)
                self.assertEqual(run.call_args.kwargs["prompt"], "Review" + ("\n\n" + REPORT_FORMAT if enabled else ""))
                revised = mgr.revise_task(view["task_id"], "Retry", wait_seconds=10)
                self.assertEqual(revised["label"], "Review")
                self.assertEqual(run.call_args.kwargs["prompt"], "Retry" + ("\n\n" + revision_reminder() if enabled else ""))
                self.assertEqual(len(revision_reminder().splitlines()), 1)

    def test_legacy_dispatch_and_acceptance_limits(self) -> None:
        mgr = DispatchManager(self.state_dir)
        args = dict(worker="claude", prompt="test", working_dir=str(self.workspace), wait_seconds=10)
        for invalid in ("text", [" "], [1], ["x" * 201], ["x"] * 9):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "acceptance"):
                mgr.dispatch_task(**args, acceptance=invalid)
        result = WorkerResult(ok=True, output="done", session_id="legacy")
        with mock.patch("dispatcher.manager.run_claude_task", return_value=result) as run:
            view = mgr.dispatch_task(**args)
            self.assertNotIn("ac_gate", view)
            self.assertEqual(run.call_args.kwargs["sandbox_mode"], "workspace-write")
            mgr.revise_task(view["task_id"], "retry", sandbox_mode="full-access", wait_seconds=10)
            self.assertEqual(run.call_args.kwargs["sandbox_mode"], "full-access")

    def test_role_overrides_respect_builtin_ceiling(self) -> None:
        config = self.base / "presets.json"
        config.write_text(json.dumps({"implementer": {"sandbox_mode": "read-only", "tier": "S3"}}))
        os.environ["MULTI_AGENT_PRESETS_FILE"] = str(config)
        mgr = DispatchManager(self.state_dir)
        args = dict(role="implementer", worker="claude", prompt="test", working_dir=str(self.workspace),
                    wait_seconds=10)
        result = WorkerResult(ok=True, output="done", session_id="override")
        with mock.patch("dispatcher.manager.run_claude_task", return_value=result) as run:
            first = mgr.dispatch_task(**args)
            self.assertEqual(run.call_args.kwargs["sandbox_mode"], "read-only")
            self.assertEqual((first["model"], first["reasoning_effort"]), resolve_tier("claude", "S3"))
            self.assertEqual(mgr.store.get_task(first["task_id"])["sandbox_ceiling"], "workspace-write")
            second = mgr.dispatch_task(**args, sandbox_mode="workspace-write", model="custom", reasoning_effort="low")
            self.assertEqual(run.call_args.kwargs["sandbox_mode"], "workspace-write")
            self.assertEqual((second["model"], second["reasoning_effort"]), ("custom", "low"))

    def test_claude_dispatch_and_same_thread_revision(self) -> None:
        mock_script = """
import json, sys
args = sys.argv[1:]
prompt = sys.stdin.read().strip()
if "--resume" in args:
    sid = args[args.index("--resume") + 1]
    out = {"session_id": sid, "result": f"REVISED({sid}): {prompt}", "num_turns": 2, "is_error": False}
else:
    out = {"session_id": "claude-sess-001", "result": f"DONE: {prompt}", "num_turns": 1, "is_error": False}
print(json.dumps(out))
"""
        wrapper = self._make_python_cmd_wrapper("mock_claude", mock_script)
        with mock.patch.dict(os.environ, {"CLAUDE_BIN": str(wrapper)}):
            mgr = DispatchManager(self.state_dir)
            r1 = mgr.dispatch_task(
                worker="claude",
                prompt="Implement state machine",
                working_dir=str(self.workspace),
                wait_seconds=15,
            )
            self.assertEqual(r1["status"], "completed")
            self.assertEqual(r1["session_id"], "claude-sess-001")
            self.assertIn("DONE: Implement state machine", r1["output"])

            r2 = mgr.revise_task(
                task_id=r1["task_id"],
                feedback="Fix edge case on timeout",
                wait_seconds=15,
            )
            self.assertEqual(r2["status"], "completed")
            self.assertEqual(r2["rounds"], 2)
            self.assertEqual(r2["session_id"], "claude-sess-001")
            self.assertIn("REVISED(claude-sess-001): Fix edge case on timeout", r2["output"])

    def test_codex_dispatch_and_same_thread_revision(self) -> None:
        mock_script = """
import json, sys
from pathlib import Path
args = sys.argv[1:]
prompt = sys.stdin.read().strip()
out_file = None
if "-o" in args:
    out_file = Path(args[args.index("-o") + 1])

if len(args) >= 3 and args[0] == "exec" and args[1] == "resume":
    assert "--skip-git-repo-check" in args, f"resume missing --skip-git-repo-check: {args}"
    tid = args[2]
    msg = f"CODEX_REVISED({tid}): {prompt}"
else:
    assert "--skip-git-repo-check" in args, f"exec missing --skip-git-repo-check: {args}"
    tid = "codex-thread-999"
    msg = f"CODEX_DONE: {prompt}"

print(json.dumps({"type": "thread.started", "thread_id": tid}))
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": msg}}))
if out_file:
    out_file.write_text(msg, encoding="utf-8")
"""
        wrapper = self._make_python_cmd_wrapper("mock_codex", mock_script)
        with mock.patch.dict(os.environ, {"CODEX_BIN": str(wrapper)}):
            mgr = DispatchManager(self.state_dir)
            r1 = mgr.dispatch_task(
                worker="codex",
                prompt="Write integration tests",
                working_dir=str(self.workspace),
                wait_seconds=15,
            )
            self.assertEqual(r1["status"], "completed")
            self.assertEqual(r1["session_id"], "codex-thread-999")
            self.assertIn("CODEX_DONE: Write integration tests", r1["output"])

            r2 = mgr.revise_task(
                task_id=r1["task_id"],
                feedback="Add concurrency test",
                wait_seconds=15,
            )
            self.assertEqual(r2["status"], "completed")
            self.assertEqual(r2["rounds"], 2)
            self.assertEqual(r2["session_id"], "codex-thread-999")
            self.assertIn("CODEX_REVISED(codex-thread-999): Add concurrency test", r2["output"])

    def test_deepseek_tool_loop_sandbox_and_revision(self) -> None:
        # Simulate 3 API turns: write_file -> finish round 1 -> revise round 2 with edit_file -> finish round 2
        responses = [
            {
                "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "write_file",
                                        "arguments": json.dumps({"path": "crud.py", "content": "def get_item():\n    return 1\n"}),
                                    },
                                },
                                {
                                    "id": "call_escape",
                                    "type": "function",
                                    "function": {
                                        "name": "write_file",
                                        "arguments": json.dumps({"path": "../outside.txt", "content": "hack"}),
                                    },
                                },
                            ],
                        }
                    }
                ],
            },
            {
                "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
                "choices": [{"message": {"role": "assistant", "content": "Created crud.py."}}],
            },
            {
                "usage": {"prompt_tokens": 180, "completion_tokens": 45, "total_tokens": 225},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_2",
                                    "type": "function",
                                    "function": {
                                        "name": "edit_file",
                                        "arguments": json.dumps(
                                            {"path": "crud.py", "target": "return 1", "replacement": "return 42"}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ],
            },
            {
                "usage": {"prompt_tokens": 200, "completion_tokens": 25, "total_tokens": 225},
                "choices": [{"message": {"role": "assistant", "content": "Updated crud.py to return 42."}}],
            },
        ]
        call_index = {"i": 0}
        captured_msg_counts: list[int] = []

        def fake_chat(_base_url: str, _api_key: str, payload: dict, timeout_seconds: int = 120, **_retry_options) -> dict:
            captured_msg_counts.append(len(payload["messages"]))
            idx = call_index["i"]
            call_index["i"] += 1
            return responses[idx]

        with (
            mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-key", "DEEPSEEK_FORMAT_GATE": "0"}),
            mock.patch.object(deepseek_worker, "_chat_completion", side_effect=fake_chat),
        ):
            mgr = DispatchManager(self.state_dir)
            r1 = mgr.dispatch_task(
                worker="deepseek",
                prompt="Create crud.py",
                working_dir=str(self.workspace),
                wait_seconds=15,
            )
            self.assertEqual(r1["status"], "completed")
            self.assertEqual(r1["output"], "Created crud.py.")
            self.assertEqual(r1["files_touched"], ["crud.py"])
            self.assertTrue((self.workspace / "crud.py").exists())
            # Ensure path traversal attempt was blocked!
            self.assertFalse((self.base / "outside.txt").exists())

            # Revise in the exact same conversation thread
            r2 = mgr.revise_task(
                task_id=r1["task_id"],
                feedback="Change return value to 42",
                wait_seconds=15,
            )
            self.assertEqual(r2["status"], "completed")
            self.assertEqual(r2["rounds"], 2)
            self.assertEqual(r2["session_id"], r1["session_id"])
            self.assertIn("return 42", (self.workspace / "crud.py").read_text(encoding="utf-8"))
            # Verify round 2 actually carried forward prior messages (not reset to 2 messages)
            self.assertGreater(captured_msg_counts[2], 4)

    def test_parallel_async_dispatch_and_poll(self) -> None:
        mock_script = """
import json, sys, time
prompt = sys.stdin.read().strip()
time.sleep(0.3)
print(json.dumps({"session_id": "s-async", "result": f"ASYNC_OK: {prompt}", "is_error": False}))
"""
        wrapper = self._make_python_cmd_wrapper("mock_slow_claude", mock_script)
        with mock.patch.dict(os.environ, {"CLAUDE_BIN": str(wrapper)}):
            mgr = DispatchManager(self.state_dir)
            r1 = mgr.dispatch_task(
                worker="claude",
                prompt="Job A",
                working_dir=str(self.workspace),
                wait_seconds=0,
            )
            r2 = mgr.dispatch_task(
                worker="claude",
                prompt="Job B",
                working_dir=str(self.workspace),
                wait_seconds=0,
            )
            self.assertEqual(r1["status"], "running")
            self.assertEqual(r2["status"], "running")

            done1 = mgr.check_task(task_id=r1["task_id"], wait_seconds=10)
            done2 = mgr.check_task(task_id=r2["task_id"], wait_seconds=10)
            self.assertEqual(done1["status"], "completed")
            self.assertEqual(done2["status"], "completed")
            self.assertIn("ASYNC_OK: Job A", done1["output"])
            self.assertIn("ASYNC_OK: Job B", done2["output"])

    def test_model_and_reasoning_effort_forwarding(self) -> None:
        # 1. Claude: verifies --model and --effort forwarding + revise escalation
        claude_mock = """
import json, sys
args = sys.argv[1:]
model = args[args.index("--model") + 1] if "--model" in args else None
effort = args[args.index("--effort") + 1] if "--effort" in args else None
print(json.dumps({"session_id": "c-eff-1", "result": f"model={model},effort={effort}", "is_error": False}))
"""
        claude_bin = self._make_python_cmd_wrapper("mock_claude_eff", claude_mock)

        # 2. Codex: verifies -m and -c model_reasoning_effort="xhigh" when max is requested
        codex_mock = """
import json, sys
args = sys.argv[1:]
model = args[args.index("-m") + 1] if "-m" in args else None
cfg = [args[i + 1] for i, v in enumerate(args) if v == "-c" and i + 1 < len(args)]
print(json.dumps({"type": "thread.started", "thread_id": "x-eff-1"}))
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": f"model={model},cfg={cfg}"}}))
"""
        codex_bin = self._make_python_cmd_wrapper("mock_codex_eff", codex_mock)

        with mock.patch.dict(
            os.environ,
            {
                "CLAUDE_BIN": str(claude_bin),
                "CLAUDE_MODEL": "sonnet",
                "CLAUDE_EFFORT": "medium",
                "CODEX_BIN": str(codex_bin),
                "CODEX_MODEL": "gpt-5-codex",
                "CODEX_EFFORT": "high",
            },
        ):
            mgr = DispatchManager(self.state_dir)

            # Claude uses env defaults first
            c1 = mgr.dispatch_task(worker="claude", prompt="routine", working_dir=str(self.workspace), wait_seconds=15)
            self.assertEqual(c1["status"], "completed")
            self.assertEqual(c1["output"], "model=sonnet,effort=medium")

            # Claude revision escalates to opus + high
            c2 = mgr.revise_task(
                task_id=c1["task_id"],
                feedback="harder",
                model="opus",
                reasoning_effort="high",
                wait_seconds=15,
            )
            self.assertEqual(c2["status"], "completed")
            self.assertEqual(c2["output"], "model=opus,effort=high")
            self.assertEqual(c2["reasoning_effort"], "high")

            # Codex overrides effort=max -> mapped to xhigh
            x1 = mgr.dispatch_task(
                worker="codex",
                prompt="deep bug",
                working_dir=str(self.workspace),
                reasoning_effort="max",
                wait_seconds=15,
            )
            self.assertEqual(x1["status"], "completed")
            self.assertIn("model=gpt-5-codex", x1["output"])
            self.assertIn('model_reasoning_effort="xhigh"', x1["output"])

        # 3. DeepSeek: reasoning_effort='high' switches to deepseek-reasoner & preserves/strips reasoning_content properly
        seen_models: list[str] = []
        seen_has_reasoning_in_revise: list[bool] = []
        ds_responses = [
            {
                "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Audit round 1 done.",
                            "reasoning_content": "Internal chain of thought round 1",
                        }
                    }
                ],
            },
            {
                "usage": {"prompt_tokens": 60, "completion_tokens": 20, "total_tokens": 80},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Audit round 2 done.",
                            "reasoning_content": "Internal chain of thought round 2",
                        }
                    }
                ],
            },
        ]
        ds_idx = {"i": 0}

        def fake_ds_chat(_base_url: str, _api_key: str, payload: dict, timeout_seconds: int = 120, **_retry_options) -> dict:
            seen_models.append(payload["model"])
            if ds_idx["i"] == 1:
                has_rc = any("reasoning_content" in m for m in payload["messages"])
                seen_has_reasoning_in_revise.append(has_rc)
            resp = ds_responses[ds_idx["i"]]
            ds_idx["i"] += 1
            return resp

        with (
            mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-key", "DEEPSEEK_FORMAT_GATE": "0"}),
            mock.patch.object(deepseek_worker, "_chat_completion", side_effect=fake_ds_chat),
        ):
            mgr = DispatchManager(self.state_dir)
            d1 = mgr.dispatch_task(
                worker="deepseek",
                prompt="Red team audit",
                working_dir=str(self.workspace),
                sandbox_mode="read-only",
                reasoning_effort="high",
                wait_seconds=15,
            )
            self.assertEqual(d1["status"], "completed")
            self.assertEqual(seen_models[0], "deepseek-reasoner")

            d2 = mgr.revise_task(
                task_id=d1["task_id"],
                feedback="Check leakage too",
                reasoning_effort="medium",
                wait_seconds=15,
            )
            self.assertEqual(d2["status"], "completed")
            self.assertEqual(seen_models[1], "deepseek-chat")
            # Earlier turn's reasoning_content must be stripped before new user turn
            self.assertEqual(seen_has_reasoning_in_revise, [False])

    def test_quota_service_aggregation_and_cache(self) -> None:
        mock_codex_app = """
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {}}), flush=True)
    elif msg.get("method") == "account/rateLimits/read":
        print(json.dumps({
            "jsonrpc": "2.0",
            "id": msg["id"],
            "result": {
                "rateLimits": {
                    "planType": "plus",
                    "primary": {"usedPercent": 24, "resetsAt": 1900000000, "windowDurationMins": 300},
                    "secondary": {"usedPercent": 41, "resetsAt": 1900500000, "windowDurationMins": 10080},
                }
            }
        }), flush=True)
        break
"""
        codex_bin = self._make_python_cmd_wrapper("mock_codex_app", mock_codex_app)
        mock_agy = """
import json
print(json.dumps({
    "status": "SUCCESS",
    "command": {
        "name": "usage",
        "data": {
            "groups": [
                {
                    "name": "Gemini Models",
                    "description": "Gemini 4 Neon",
                    "buckets": [
                        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.6304, "reset_time": "2026-12-14T04:52:44Z"},
                        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.6589, "reset_time": "2026-12-11T11:04:26Z"},
                    ],
                },
                {
                    "name": "Claude and GPT models",
                    "buckets": [
                        {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 1.0},
                        {"id": "3p-5h", "window": "5h", "remaining_fraction": 1.0},
                    ],
                },
            ]
        },
    },
}))
"""
        agy_bin = self._make_python_cmd_wrapper("mock_agy", mock_agy)
        fake_claude = {
            "status": "ok",
            "source": "anthropic_oauth_usage",
            "plan_type": "max",
            "five_hour": {"used_percent": 18.0, "remaining_percent": 82.0, "resets_at": "2026-12-11T12:00:00+00:00"},
            "weekly": {"used_percent": 35.0, "remaining_percent": 65.0, "resets_at": "2026-12-17T00:00:00+00:00"},
        }
        fake_ds = {
            "status": "ok",
            "source": "deepseek_api",
            "is_available": True,
            "balances": [{"currency": "CNY", "total_balance": "42.50", "granted_balance": "0.00", "topped_up_balance": "42.50"}],
        }

        with mock.patch.dict(os.environ, {"CODEX_BIN": str(codex_bin), "AGY_BIN": str(agy_bin)}), mock.patch.object(
            quota_mod, "fetch_claude_quota", return_value=fake_claude
        ), mock.patch.object(quota_mod, "fetch_deepseek_balance", return_value=fake_ds), mock.patch.object(
            quota_mod, "fetch_colab_usage", return_value={"status": "unavailable"}
        ):
            svc = quota_mod.QuotaService(ttl_seconds=60, min_force_interval=15)
            q1 = svc.get_quotas(force_refresh=False)
            self.assertFalse(q1["cached"])
            self.assertEqual(q1["gemini"]["status"], "ok")
            self.assertEqual(q1["gemini"]["five_hour"]["remaining_percent"], 65.9)
            self.assertEqual(q1["gemini"]["weekly"]["remaining_percent"], 63.0)
            self.assertEqual(q1["gemini"]["third_party_5h"]["remaining_percent"], 100.0)
            self.assertEqual(q1["codex"]["status"], "ok")
            self.assertEqual(q1["codex"]["five_hour"]["used_percent"], 24.0)
            self.assertEqual(q1["codex"]["weekly"]["remaining_percent"], 59.0)
            self.assertEqual(q1["claude"]["five_hour"]["remaining_percent"], 82.0)
            self.assertEqual(q1["deepseek"]["balances"][0]["total_balance"], "42.50")

            # Second call hits cache; force refresh within cooldown returns cooldown_note
            q2 = svc.get_quotas(force_refresh=False)
            self.assertTrue(q2["cached"])
            q3 = svc.get_quotas(force_refresh=True)
            self.assertTrue(q3["cached"])
            self.assertIn("cooldown_note", q3)

    def test_mcp_stdio_concurrent_nonblocking(self) -> None:
        """A slow blocking tool call (like check_task wait) must not block fast monitor calls."""
        server_script = f"""
import sys, time
sys.path.insert(0, {str(ROOT)!r})
from dispatcher.mcp_protocol import StdioMCPServer

srv = StdioMCPServer("test-concurrent", "1.0.0")
srv.register_tool("slow_wait", "sleep", {{"type": "object"}}, lambda _a: (time.sleep(1.2), {{"ok": "slow"}})[1])
srv.register_tool("fast_snap", "fast", {{"type": "object"}}, lambda _a: {{"ok": "fast"}})
srv.run_stdio()
"""
        script_path = self.base / "concurrent_srv.py"
        script_path.write_text(server_script, encoding="utf-8")

        proc = subprocess.Popen(
            [sys.executable, str(script_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        assert proc.stdin and proc.stdout
        try:
            proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
            )
            proc.stdin.flush()
            init_resp = json.loads(proc.stdout.readline())
            self.assertEqual(init_resp["id"], 1)

            # Fire slow request first, then fast request immediately after
            proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "slow_wait", "arguments": {}}})
                + "\n"
                + json.dumps({"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "fast_snap", "arguments": {}}})
                + "\n"
            )
            proc.stdin.flush()
            proc.stdin.close()

            first = json.loads(proc.stdout.readline())
            second = json.loads(proc.stdout.readline())
            # Fast request (id=11) must overtake slow request (id=10)
            self.assertEqual(first["id"], 11)
            self.assertEqual(second["id"], 10)
        finally:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=10)

    def test_quota_service_single_flight_deduplication(self) -> None:
        """Concurrent cold/expired quota refreshes must coalesce into a single upstream fetch."""
        import concurrent.futures
        import threading
        import time

        calls = {"gemini": 0, "codex": 0, "claude": 0, "deepseek": 0}
        count_lock = threading.Lock()

        def _make_fake(name: str):
            def _fn() -> dict:
                with count_lock:
                    calls[name] += 1
                time.sleep(0.25)
                return {"status": "ok", "source": name}
            return _fn

        with mock.patch.object(quota_mod, "fetch_gemini_quota", side_effect=_make_fake("gemini")), mock.patch.object(
            quota_mod, "fetch_codex_quota", side_effect=_make_fake("codex")
        ), mock.patch.object(
            quota_mod, "fetch_claude_quota", side_effect=_make_fake("claude")
        ), mock.patch.object(
            quota_mod, "fetch_deepseek_balance", side_effect=_make_fake("deepseek")
        ), mock.patch.object(quota_mod, "fetch_colab_usage", return_value={"status": "unavailable"}):
            svc = quota_mod.QuotaService(ttl_seconds=60, min_force_interval=15)
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
                futs = [pool.submit(svc.get_quotas, False) for _ in range(5)]
                results = [f.result(timeout=5) for f in futs]

            self.assertEqual(len(results), 5)
            for res in results:
                self.assertEqual(res["gemini"]["status"], "ok")
            # Each upstream provider must only have been queried once across all 5 callers
            self.assertEqual(calls, {"gemini": 1, "codex": 1, "claude": 1, "deepseek": 1})

    def test_monitor_task_detail_and_log_humanizer(self) -> None:
        import server as server_mod

        # Verify raw JSON & truncated JSON worker logs become readable Chinese summaries
        h_claude = server_mod._humanize_log_line(
            '[out] {"duration_api_ms":287205,"stop_reason":"end_turn","total_cost_usd":1.0579,"usage":{"output_tokens":44446,"truncated'
        )
        self.assertIn("287.2s", h_claude)
        self.assertIn("44,446", h_claude)
        self.assertIn("$1.06", h_claude)
        self.assertNotIn("[out]", h_claude)

        h_codex_turn = server_mod._humanize_log_line(
            '[out] {"type":"turn.completed","usage":{"input_tokens":52017,"output_tokens":170}}'
        )
        self.assertIn("Turn completed", h_codex_turn)
        self.assertIn("52,017", h_codex_turn)

        h_codex_msg = server_mod._humanize_log_line(
            '[out] {"type":"item.completed","item":{"id":"item_1","type":"agent_message","text":"分析完成，准备生成脚本'
        )
        self.assertIn("分析完成，准备生成脚本", h_codex_msg)
        self.assertNotIn("[out]", h_codex_msg)

        # Verify monitor_task_detail app-only tool returns full output, prompt & formatted logs
        srv = server_mod.build_server(state_dir=self.state_dir)
        from dispatcher.store import TaskStore

        store = TaskStore(self.state_dir)
        store.create_task(
            "codex_demo1234",
            {
                "worker": "codex",
                "label": "Demo Stylometry",
                "working_dir": str(self.workspace),
                "sandbox_mode": "workspace-write",
                "status": "completed",
                "prompt": "Compute sentence length stats",
                "output": "## Summary\nMean length is 21.4 words.",
                "files_touched": ["scripts/stylometry.py"],
                "logs": [
                    '[out] {"type":"turn.started"}',
                    '[out] {"type":"turn.completed","usage":{"input_tokens":1000,"output_tokens":200}}',
                ],
            },
        )
        # Rebuild server so it reads the persisted task from state_dir
        srv = server_mod.build_server(state_dir=self.state_dir)
        resp = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {"name": "monitor_task_detail", "arguments": {"task_id": "codex_demo1234"}},
            }
        )
        assert resp is not None
        sc = resp["result"]["structuredContent"]
        self.assertEqual(sc["task_id"], "codex_demo1234")
        self.assertEqual(sc["output"], "## Summary\nMean length is 21.4 words.")
        self.assertEqual(sc["prompt"], "Compute sentence length stats")
        self.assertEqual(sc["files_touched"], ["scripts/stylometry.py"])
        self.assertEqual(sc["formatted_logs"][0], "Thinking & executing")
        self.assertIn("Turn completed", sc["formatted_logs"][1])

    def test_quota_guard_warning_and_auto_downgrade(self) -> None:
        fake_quotas = {
            "claude": {
                "status": "ok",
                "five_hour": {"used_percent": 86.0, "remaining_percent": 14.0, "resets_at": "2099-12-11T12:00:00Z"},
                "weekly": {"used_percent": 20.0, "remaining_percent": 80.0, "resets_at": "2099-12-17T00:00:00Z"},
                "fetched_at": "2099-12-11T10:00:00Z",
            },
            "codex": {
                "status": "ok",
                "five_hour": {"used_percent": 15.0, "remaining_percent": 85.0, "resets_at": "2099-12-11T12:00:00Z"},
                "weekly": {"used_percent": 5.0, "remaining_percent": 95.0, "resets_at": "2099-12-17T00:00:00Z"},
                "fetched_at": "2099-12-11T10:00:00Z",
            },
            "deepseek": {
                "status": "ok",
                "is_available": True,
                "balances": [{"currency": "CNY", "total_balance": "320.00"}],
                "fetched_at": "2099-12-11T10:00:00Z",
            },
        }

        # 1. Warning (<20%): high -> medium automatically, recommends codex & deepseek
        g_warn = quota_mod.evaluate_worker_quota(fake_quotas, "claude", requested_effort="high", auto_downgrade=True)
        self.assertEqual(g_warn["level"], "warning")
        self.assertTrue(g_warn["auto_downgraded"])
        self.assertEqual(g_warn["downgraded_from"], "high")
        self.assertEqual(g_warn["effective_effort"], "medium")
        self.assertTrue(any("codex" in a for a in g_warn["alternative_workers"]))
        self.assertTrue(any("deepseek" in a for a in g_warn["alternative_workers"]))

        # 2. Warning with auto_downgrade=False: warns without changing effort
        g_keep = quota_mod.evaluate_worker_quota(fake_quotas, "claude", requested_effort="high", auto_downgrade=False)
        self.assertEqual(g_keep["level"], "warning")
        self.assertFalse(g_keep["auto_downgraded"])
        self.assertEqual(g_keep["effective_effort"], "high")

        # 3. Critical (<=10%): Claude S3 (opus:high) drops to S1 (sonnet:medium); S1 (sonnet:medium) stays put
        crit_quotas = {
            **fake_quotas,
            "claude": {
                **fake_quotas["claude"],
                "five_hour": {"used_percent": 92.0, "remaining_percent": 8.0, "resets_at": "2026-12-11T12:00:00Z"},
            },
            "codex": {
                **fake_quotas["codex"],
                "five_hour": {"used_percent": 92.0, "remaining_percent": 8.0, "resets_at": "2026-12-11T12:00:00Z"},
            },
        }
        g_crit_s3 = quota_mod.evaluate_worker_quota(crit_quotas, "claude", requested_model="opus", requested_effort="high", auto_downgrade=True)
        self.assertEqual(g_crit_s3["level"], "critical")
        self.assertTrue(g_crit_s3["auto_downgraded"])
        self.assertEqual(g_crit_s3["effective_model"], "sonnet")
        self.assertEqual(g_crit_s3["effective_effort"], "medium")
        g_crit_s1 = quota_mod.evaluate_worker_quota(crit_quotas, "claude", requested_model="sonnet", requested_effort="medium", auto_downgrade=True)
        self.assertEqual(g_crit_s1["level"], "critical")
        self.assertFalse(g_crit_s1["auto_downgraded"])
        self.assertEqual(g_crit_s1["effective_model"], "sonnet")
        self.assertEqual(g_crit_s1["effective_effort"], "medium")
        # Codex S3 (astra:high) under critical drops straight to S1 (gpt-6.2-sol:low)
        g_codex_crit = quota_mod.evaluate_worker_quota(crit_quotas, "codex", requested_model="gpt-6.3-astra", requested_effort="high", auto_downgrade=True)
        self.assertEqual(g_codex_crit["level"], "critical")
        self.assertTrue(g_codex_crit["auto_downgraded"])
        self.assertEqual(g_codex_crit["effective_model"], "gpt-6.2-sol")
        self.assertEqual(g_codex_crit["effective_effort"], "low")

        # 4. End-to-end with DispatchManager + QuotaService: verifies actual CLI --effort is downgraded
        claude_mock = """
import json, sys
args = sys.argv[1:]
effort = args[args.index("--effort") + 1] if "--effort" in args else None
print(json.dumps({
    "session_id": "c-guard-1",
    "result": f"ran_effort={effort}",
    "is_error": False,
    "total_cost_usd": 0.123,
    "num_turns": 3,
    "usage": {"input_tokens": 100, "cache_read_input_tokens": 900, "output_tokens": 250}
}))
"""
        claude_bin = self._make_python_cmd_wrapper("mock_claude_guard", claude_mock)
        svc = quota_mod.QuotaService(ttl_seconds=600, min_force_interval=15)
        svc._cache = fake_quotas
        svc._last_fetch = 1e18  # keep cache fresh so no subprocess refresh runs

        with mock.patch.dict(os.environ, {"CLAUDE_BIN": str(claude_bin)}):
            mgr = DispatchManager(self.state_dir, quota_service=svc)
            res = mgr.dispatch_task(
                worker="claude",
                prompt="Audit architecture",
                working_dir=str(self.workspace),
                reasoning_effort="high",
                wait_seconds=15,
                auto_downgrade=True,
            )
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["reasoning_effort"], "medium")
            self.assertEqual(res["output"], "ran_effort=medium")
            self.assertIn("quota_warning", res)
            self.assertTrue(res["quota_guard"]["downgraded"])

        import server as server_mod

        cost = server_mod._summarize_task_cost(mgr.store.get_task(res["task_id"]) or {})
        self.assertEqual(cost["cost_usd"], 0.123)
        self.assertEqual(cost["cache_hit_percent"], 90.0)
        self.assertEqual(cost["turns_or_steps"], 3)

    def test_blind_benchmark_e2e_and_leaderboard(self) -> None:
        from dispatcher.benchmark import BenchmarkManager

        claude_mock = """
import json
print(json.dumps({
    "session_id": "bench-c-1",
    "result": "Natural prose without stiff AI boilerplate. Concise and faithful to the physics.",
    "is_error": False
}))
"""
        codex_mock = """
import json
print(json.dumps({"type": "thread.started", "thread_id": "bench-x-1"}))
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Delve into this comprehensive tapestry of innovative methodology."}}))
"""
        claude_bin = self._make_python_cmd_wrapper("mock_bench_claude", claude_mock)
        codex_bin = self._make_python_cmd_wrapper("mock_bench_codex", codex_mock)

        seen_judge_prompts: list[str] = []

        def fake_judge_chat(_base_url: str, _api_key: str, payload: dict, timeout_seconds: int = 120, **_retry_options) -> dict:
            user_msg = next(m["content"] for m in reversed(payload["messages"]) if m.get("role") == "user")
            seen_judge_prompts.append(user_msg)
            # Identify which blind candidate produced the natural prose without knowing model names
            winner = "Candidate A"
            loser = "Candidate B"
            if "=== Candidate B ===" in user_msg:
                part_b = user_msg.split("=== Candidate B ===", 1)[1]
                if "Natural prose without stiff AI boilerplate" in part_b:
                    winner, loser = "Candidate B", "Candidate A"
            verdict = {
                "winner": winner,
                "summary": f"{winner} 更自然且忠实原文，{loser} AI 腔较重。",
                "evaluations": [
                    {
                        "candidate": winner,
                        "overall_score": 9.2,
                        "dimension_scores": {"自然度与去AI腔": 9.5, "学术表达精准度": 8.9},
                        "strengths": ["措辞自然克制"],
                        "weaknesses": ["可补充一条量化细节"],
                    },
                    {
                        "candidate": loser,
                        "overall_score": 6.8,
                        "dimension_scores": {"自然度与去AI腔": 6.0, "学术表达精准度": 7.6},
                        "strengths": ["结构完整"],
                        "weaknesses": ["出现明显 AI 套话"],
                    },
                ],
            }
            return {
                "usage": {"prompt_tokens": 300, "completion_tokens": 120, "total_tokens": 420},
                "choices": [{"message": {"role": "assistant", "content": f"```json\n{json.dumps(verdict, ensure_ascii=False)}\n```"}}],
            }

        with mock.patch.dict(
            os.environ,
            {
                "CLAUDE_BIN": str(claude_bin),
                "CODEX_BIN": str(codex_bin),
                "DEEPSEEK_API_KEY": "sk-test-key",
            },
        ), mock.patch.object(deepseek_worker, "_chat_completion", side_effect=fake_judge_chat):
            mgr = DispatchManager(self.state_dir)
            bench = BenchmarkManager(self.state_dir, mgr)

            r1 = bench.start_benchmark(
                prompt="Polish this MREPT abstract sentence without AI clichés.",
                working_dir=str(self.workspace),
                category="academic_writing",
                title="MREPT 去AI腔盲测 #1",
                candidates=[
                    {"worker": "claude", "reasoning_effort": "medium"},
                    {"worker": "codex", "reasoning_effort": "medium"},
                ],
                rubric=["自然度与去AI腔", "学术表达精准度"],
                judge_worker="deepseek",
                judge_effort="high",
                wait_seconds=30,
            )
            self.assertEqual(r1["status"], "completed")
            children = mgr.store.list_tasks(limit=10)
            self.assertCountEqual([t["benchmark_role"] for t in children], ["candidate", "candidate", "judge"])
            for child in children:
                self.assertEqual(child["benchmark_id"], r1["benchmark_id"])
                self.assertFalse(child["inject_report_format"])
                self.assertNotIn(REPORT_FORMAT, child["prompt"])
            # Regardless of random A/B assignment, claude:medium must be unblinded as the winner!
            self.assertEqual(r1["winner_profile"], "claude:medium")
            self.assertEqual(len(r1["results"]), 2)
            self.assertEqual(r1["results"][0]["profile"], "claude:medium")
            self.assertEqual(r1["results"][0]["overall_score"], 9.2)
            self.assertEqual(r1["results"][1]["profile"], "codex:medium")
            # Verify judge prompt strictly anonymized identities
            self.assertEqual(len(seen_judge_prompts), 1)
            self.assertIn("=== Candidate A ===", seen_judge_prompts[0])
            self.assertIn("=== Candidate B ===", seen_judge_prompts[0])
            self.assertNotIn("claude:medium", seen_judge_prompts[0])
            self.assertNotIn("codex:medium", seen_judge_prompts[0])

            # Check persisted leaderboard aggregation
            board = bench.check_benchmark(category="academic_writing")
            cat_stats = board["leaderboard"]["categories"]["academic_writing"]
            self.assertEqual(cat_stats["rounds"], 1)
            self.assertEqual(cat_stats["top_profile"], "claude:medium")
            self.assertEqual(cat_stats["best_by_dimension"]["自然度与去AI腔"]["profile"], "claude:medium")
            self.assertEqual(cat_stats["ranking"][0]["win_rate_percent"], 100.0)

    def test_deepseek_soft_wrapup_and_readonly_reference_dirs(self) -> None:
        ref_dir = self.base / "shared_templates"
        ref_dir.mkdir(parents=True, exist_ok=True)
        (ref_dir / "style_template.md").write_text("# Golden Template\nKeep prose crisp.\n", encoding="utf-8")

        seen_payloads: list[dict] = []
        turns = [
            # Step 1: read @ref1 & attempt illegal write into ref_dir
            {
                "usage": {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "type": "function",
                                    "function": {"name": "list_files", "arguments": json.dumps({"path": "@ref1"})},
                                },
                                {
                                    "id": "c2",
                                    "type": "function",
                                    "function": {"name": "read_file", "arguments": json.dumps({"path": "@ref1/style_template.md"})},
                                },
                                {
                                    "id": "c3",
                                    "type": "function",
                                    "function": {
                                        "name": "write_file",
                                        "arguments": json.dumps({"path": str(ref_dir / "illegal.txt"), "content": "nope"}),
                                    },
                                },
                            ],
                        }
                    }
                ],
            },
            # Step 2 (penultimate step of max_steps=3): write workspace deliverable
            {
                "usage": {"prompt_tokens": 150, "completion_tokens": 35, "total_tokens": 185},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "c4",
                                    "type": "function",
                                    "function": {"name": "write_file", "arguments": json.dumps({"path": "summary.md", "content": "Done.\n"})},
                                }
                            ],
                        }
                    }
                ],
            },
            # Step 3 (final step): must receive tool_choice='none' and [BUDGET NOTICE] in prior tool message
            {
                "usage": {"prompt_tokens": 200, "completion_tokens": 50, "total_tokens": 250},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "## Final Summary\nRead `@ref1/style_template.md` and wrote `summary.md`.",
                        }
                    }
                ],
            },
        ]
        idx = {"i": 0}

        def fake_chat(_base_url: str, _api_key: str, payload: dict, timeout_seconds: int = 120, **_retry_options) -> dict:
            seen_payloads.append(json.loads(json.dumps(payload)))
            resp = turns[idx["i"]]
            idx["i"] += 1
            return resp

        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-key"}), mock.patch.object(
            deepseek_worker, "_chat_completion", side_effect=fake_chat
        ):
            mgr = DispatchManager(self.state_dir)
            res = mgr.dispatch_task(
                worker="deepseek",
                prompt="Inspect reference templates and produce summary.md",
                working_dir=str(self.workspace),
                max_steps=3,
                read_only_dirs=[str(ref_dir)],
                wait_seconds=15,
            )
            self.assertEqual(res["status"], "completed")
            self.assertIn("Final Summary", res["output"])
            self.assertNotIn("Reached max_steps", res["output"])
            self.assertEqual(res["files_touched"], ["summary.md"])
            # Reference directory must stay strictly read-only
            self.assertFalse((ref_dir / "illegal.txt").exists())

            # Verify step 1 read from @ref1 succeeded and step 2 injected [BUDGET NOTICE]
            step2_msgs = seen_payloads[1]["messages"]
            tool_contents_s1 = [m["content"] for m in step2_msgs if m.get("role") == "tool"]
            self.assertTrue(any("@ref1/style_template.md" in c for c in tool_contents_s1))
            self.assertTrue(any("Keep prose crisp." in c for c in tool_contents_s1))
            self.assertTrue(any("Access denied" in c for c in tool_contents_s1))

            # Verify final step forced tool_choice='none' and received budget wrap-up notice
            self.assertEqual(seen_payloads[2]["tool_choice"], "none")
            last_tool_msg = [m["content"] for m in seen_payloads[2]["messages"] if m.get("role") == "tool"][-1]
            self.assertIn("[BUDGET NOTICE]", last_tool_msg)

    def test_quota_auto_recovery_after_5h_reset(self) -> None:
        """Low quota downgrades BOTH model tier and effort; after 5h reset, fast refresh restores both."""
        claude_mock = """
import json, sys
args = sys.argv[1:]
model = args[args.index("--model") + 1] if "--model" in args else None
effort = args[args.index("--effort") + 1] if "--effort" in args else None
print(json.dumps({"session_id": "c-rec-1", "result": f"model={model},effort={effort}", "is_error": False}))
"""
        claude_bin = self._make_python_cmd_wrapper("mock_claude_rec", claude_mock)

        # Initial cached quota: Claude 5h is low (12%) with a future reset -> downgrades opus->sonnet & high->medium
        low_quotas = {
            "claude": {
                "status": "ok",
                "five_hour": {"used_percent": 88.0, "remaining_percent": 12.0, "resets_at": "2099-12-11T12:00:00Z"},
                "weekly": {"used_percent": 20.0, "remaining_percent": 80.0, "resets_at": "2099-12-17T00:00:00Z"},
                "fetched_at": "2099-12-11T10:00:00Z",
            },
            "codex": {
                "status": "ok",
                "five_hour": {"used_percent": 88.0, "remaining_percent": 12.0, "resets_at": "2099-12-11T12:00:00Z"},
                "weekly": {"used_percent": 5.0, "remaining_percent": 95.0, "resets_at": "2099-12-17T00:00:00Z"},
            },
            "deepseek": {
                "status": "ok",
                "is_available": True,
                "balances": [{"currency": "CNY", "total_balance": "5.00"}],
            },
        }
        # Verify S3 -> S2 -> S1 (S1 stays put) downgrade ladders + CODEX_HIGH_MODEL auto-switching
        with mock.patch.dict(os.environ, {"CODEX_MODEL": "gpt-6.3-astra", "CODEX_HIGH_MODEL": "gpt-6.3-astra"}):
            self.assertEqual(quota_mod.resolve_worker_default_model("codex", "medium"), "gpt-6.3-astra")
            self.assertEqual(quota_mod.resolve_worker_default_model("codex", "high"), "gpt-6.3-astra")
            # Codex warning: S3 (astra:high) -> S2 (astra:medium), S2 (astra:medium) -> S1 (gpt-6.2-sol:low), S1 stays put
            g_codex_hi = quota_mod.evaluate_worker_quota(low_quotas, "codex", requested_effort="high")
            self.assertEqual(g_codex_hi["effective_model"], "gpt-6.3-astra")
            self.assertEqual(g_codex_hi["effective_effort"], "medium")
            g_codex_med = quota_mod.evaluate_worker_quota(low_quotas, "codex", requested_effort="medium")
            self.assertEqual(g_codex_med["effective_model"], "gpt-6.2-sol")
            self.assertEqual(g_codex_med["effective_effort"], "low")
        g_codex_s1 = quota_mod.evaluate_worker_quota(low_quotas, "codex", requested_effort="low", requested_model="gpt-6.2-sol")
        self.assertFalse(g_codex_s1["auto_downgraded"])
        self.assertEqual(g_codex_s1["effective_model"], "gpt-6.2-sol")
        self.assertEqual(g_codex_s1["effective_effort"], "low")
        g_ds = quota_mod.evaluate_worker_quota(low_quotas, "deepseek", requested_effort="high", requested_model="deepseek-v4-pro")
        self.assertEqual(g_ds["effective_model"], "deepseek-flash")
        self.assertEqual(g_ds["effective_effort"], "low")
        g_ds_max = quota_mod.evaluate_worker_quota(low_quotas, "deepseek", requested_effort="max", requested_model="deepseek-flash")
        self.assertEqual(g_ds_max["effective_model"], "deepseek-flash")
        self.assertEqual(g_ds_max["effective_effort"], "high")
        g_ds_s1 = quota_mod.evaluate_worker_quota(low_quotas, "deepseek", requested_effort="low", requested_model="deepseek-flash")
        self.assertFalse(g_ds_s1["auto_downgraded"])
        self.assertEqual(g_ds_s1["effective_effort"], "low")

        refreshed_claude = {
            "status": "ok",
            "five_hour": {"used_percent": 0.0, "remaining_percent": 100.0, "resets_at": "2099-12-11T17:00:00Z"},
            "weekly": {"used_percent": 20.0, "remaining_percent": 80.0, "resets_at": "2099-12-17T00:00:00Z"},
            "fetched_at": "2099-12-11T12:01:00Z",
        }

        svc = quota_mod.QuotaService(ttl_seconds=600, min_force_interval=15)
        svc._cache = json.loads(json.dumps(low_quotas))
        # Critical (<=10%) drops S3 (opus:high) straight to S1 (sonnet:medium) so Round 2 verifies restoring BOTH opus & high
        svc._cache["claude"]["five_hour"]["used_percent"] = 92.0
        svc._cache["claude"]["five_hour"]["remaining_percent"] = 8.0
        svc._last_fetch = 1e18

        with mock.patch.dict(os.environ, {"CLAUDE_BIN": str(claude_bin), "CLAUDE_MODEL": "opus"}), mock.patch.object(
            quota_mod, "fetch_claude_quota", return_value=refreshed_claude
        ) as m_claude, mock.patch.object(quota_mod, "fetch_codex_quota") as m_codex:
            mgr = DispatchManager(self.state_dir, quota_service=svc)

            # Round 1: default CLAUDE_MODEL='opus' + high -> downgraded to sonnet + medium
            r1 = mgr.dispatch_task(
                worker="claude",
                prompt="Draft section 1",
                working_dir=str(self.workspace),
                reasoning_effort="high",
                wait_seconds=15,
            )
            self.assertEqual(r1["status"], "completed")
            self.assertEqual(r1["model"], "sonnet")
            self.assertEqual(r1["reasoning_effort"], "medium")
            self.assertEqual(r1["output"], "model=sonnet,effort=medium")
            self.assertTrue(r1["quota_guard"]["downgraded"])
            self.assertEqual(m_claude.call_count, 0)

            # Simulate 5h reset timestamp passing (resets_at now in the past)
            svc._cache["claude"]["five_hour"]["resets_at"] = "2020-01-01T00:00:00Z"

            # Round 2 revise_task WITHOUT passing model or reasoning_effort:
            # must trigger single-worker refresh (not codex!), see 100%, and restore BOTH opus & high!
            r2 = mgr.revise_task(
                task_id=r1["task_id"],
                feedback="Refine claims",
                wait_seconds=15,
            )
            self.assertEqual(r2["status"], "completed")
            self.assertEqual(m_claude.call_count, 1)
            self.assertEqual(m_codex.call_count, 0)
            self.assertEqual(r2["model"], "opus")
            self.assertEqual(r2["reasoning_effort"], "high")
            self.assertEqual(r2["output"], "model=opus,effort=high")
            self.assertNotIn("quota_warning", r2)
            self.assertIn("quota_recovered", r2)
            self.assertIn("100.0%", r2["quota_recovered"])
            self.assertIn("opus", r2["quota_recovered"])

    def test_claude_quota_auto_refresh_on_expired_token(self) -> None:
        """Expired Claude OAuth accessToken triggers lightweight CLI refresh and retries usage API."""
        token_state = {"tok": "expired-tok", "expired": True}

        def fake_read_info():
            return token_state["tok"], "pro", token_state["expired"]

        def fake_cli_refresh():
            token_state["tok"] = "fresh-tok"
            token_state["expired"] = False
            return True

        seen_tokens: list[str] = []

        def fake_req(tok: str, timeout_seconds: int = 10) -> dict:
            seen_tokens.append(tok)
            if tok != "fresh-tok":
                import urllib.error
                raise urllib.error.HTTPError("https://api.anthropic.com/api/oauth/usage", 401, "Unauthorized", {}, None)
            return {
                "five_hour": {"utilization": 12.0, "resets_at": "2099-12-12T12:00:00Z"},
                "seven_day": {"utilization": 25.0, "resets_at": "2099-12-18T00:00:00Z"},
            }

        with mock.patch.object(quota_mod, "_read_claude_oauth_info", side_effect=fake_read_info), mock.patch.object(
            quota_mod, "_refresh_claude_oauth_via_cli", side_effect=fake_cli_refresh
        ) as m_ref, mock.patch.object(
            quota_mod, "_request_claude_usage", side_effect=fake_req
        ), mock.patch.object(
            quota_mod, "_scan_claude_local_usage", return_value={"five_hour_tokens": 0, "weekly_tokens": 0, "sessions_scanned": 0}
        ):
            res = quota_mod.fetch_claude_quota()
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["five_hour"]["remaining_percent"], 88.0)
            self.assertEqual(res["weekly"]["remaining_percent"], 75.0)
            self.assertEqual(m_ref.call_count, 1)
            self.assertEqual(seen_tokens, ["fresh-tok"])

    def test_check_task_batch_wait_and_slim_payload(self) -> None:
        """Batch check_task(task_ids=...) waits for all tasks at once and slims verbose output/usage/logs."""
        mock_script = """
import json, sys, time
prompt = sys.stdin.read().strip()
time.sleep(0.25)
long_text = f"HEADER:{prompt} " + ("X" * 4000)
print(json.dumps({
    "session_id": "slim-1",
    "result": long_text,
    "is_error": False,
    "total_cost_usd": 0.4567,
    "num_turns": 7,
    "usage": {
        "input_tokens": 5000,
        "cache_read_input_tokens": 4000,
        "output_tokens": 1200,
        "iterations": [{"huge": "blob"} for _ in range(20)],
    },
}))
"""
        wrapper = self._make_python_cmd_wrapper("mock_slim_claude", mock_script)
        with mock.patch.dict(os.environ, {"CLAUDE_BIN": str(wrapper)}):
            mgr = DispatchManager(self.state_dir)
            t1 = mgr.dispatch_task(worker="claude", prompt="A", working_dir=str(self.workspace), wait_seconds=0)
            t2 = mgr.dispatch_task(worker="claude", prompt="B", working_dir=str(self.workspace), wait_seconds=0)

            batch = mgr.check_task(task_ids=[t1["task_id"], t2["task_id"]], wait_seconds=15)
            self.assertTrue(batch["all_done"])
            self.assertEqual(batch["running_count"], 0)
            self.assertEqual(batch["completed_count"], 2)
            self.assertEqual(len(batch["tasks"]), 2)

            first = batch["tasks"][0]
            self.assertTrue(first.get("output_truncated"))
            self.assertLess(len(first["output"]), 2800)
            self.assertNotIn("recent_logs", first)
            # Verbose nested iterations[] must be stripped from usage
            self.assertNotIn("iterations", first["usage"])
            self.assertEqual(first["usage"]["cost_usd"], 0.4567)
            self.assertEqual(first["usage"]["turns_or_steps"], 7)

            # full_output=True returns untruncated text
            full = mgr.check_task(task_id=t1["task_id"], full_output=True)
            self.assertFalse(full.get("output_truncated", False))
            self.assertGreater(len(full["output"]), 4000)

    def test_compact_mode_hides_ui_tools_and_validates_args(self) -> None:
        """Compact mode removes Antigravity UI/app-only tools, shrinks schemas, and returns clear missing-arg errors."""
        import server as srv_mod

        full_srv = srv_mod.build_server(state_dir=self.state_dir, compact_mode=False)
        compact_srv = srv_mod.build_server(state_dir=self.state_dir, compact_mode=True)

        full_tools = full_srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        compact_tools = compact_srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]

        full_names = {t["name"] for t in full_tools}
        compact_names = {t["name"] for t in compact_tools}
        self.assertIn("ack_task", compact_names)
        self.assertIn("ack_task", full_names)
        with mock.patch.dict(os.environ, {"MULTI_AGENT_COMPACT_MODE": "1"}):
            env_srv = srv_mod.build_server(state_dir=self.state_dir)
            env_tools = env_srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
            self.assertEqual({t["name"] for t in env_tools}, compact_names)

        for ui_tool in (
            "open_monitor", "monitor_snapshot", "monitor_task_detail", "monitor_benchmark_detail",
            "monitor_cancel_task", "monitor_task_diff", "monitor_ack_task",
            "review_tasks", "monitor_review_submit",
        ):
            self.assertIn(ui_tool, full_names)
            self.assertNotIn(ui_tool, compact_names)

        # Compact schema JSON must be significantly smaller (>35% savings)
        full_bytes = len(json.dumps(full_tools, ensure_ascii=False))
        compact_bytes = len(json.dumps(compact_tools, ensure_ascii=False))
        self.assertLess(compact_bytes, full_bytes * 0.65)

        # Missing required param returns clear ValueError instead of raw KeyError
        err_resp = compact_srv.handle_message({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "dispatch_task", "arguments": {"prompt": "hi", "working_dir": str(self.workspace)}},
        })
        err_text = err_resp["result"]["content"][0]["text"]
        self.assertTrue(err_resp["result"]["isError"])
        self.assertIn("missing required parameter", err_text)
        self.assertIn("worker", err_text)

    def test_doctor_python_executable_and_task_iso_timestamps(self) -> None:
        """doctor() exposes runnable python_executable and check_task exposes ISO timestamps."""
        mgr = DispatchManager(self.state_dir)
        doc = mgr.doctor()
        py_exe = doc.get("python_executable")
        self.assertTrue(py_exe)
        self.assertTrue(Path(py_exe).exists())
        self.assertNotEqual(Path(py_exe).name.lower(), "pythonw.exe")

        # Seed a completed task in store and verify ISO timestamps in both detail and list views
        import time as _time
        now = _time.time()
        mgr.store.create_task("deepseek_iso_test", {
            "task_id": "deepseek_iso_test",
            "worker": "deepseek",
            "label": "iso-check",
            "status": "completed",
            "rounds": 1,
            "model": "deepseek-flash",
            "reasoning_effort": "medium",
            "elapsed_seconds": 1.23,
            "created_at": now - 5.0,
            "updated_at": now,
            "output": "done",
        })
        single = mgr.check_task(task_id="deepseek_iso_test")
        self.assertIn("created_at_iso", single)
        self.assertIn("updated_at_iso", single)
        self.assertIn("T", single["created_at_iso"])

        listing = mgr.check_task(limit=5)
        found = [t for t in listing["tasks"] if t["task_id"] == "deepseek_iso_test"][0]
        self.assertIn("created_at_iso", found)
        self.assertIn("updated_at_iso", found)


if __name__ == "__main__":
    unittest.main(verbosity=2)
