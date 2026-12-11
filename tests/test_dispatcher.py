"""Comprehensive unit & end-to-end tests for multi-agent-mcp (zero third-party dependencies)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dispatcher.manager import DispatchManager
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

    def tearDown(self) -> None:
        self.tmp.cleanup()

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

            # 1. initialize (must declare both tools and resources for MCP Apps)
            self.assertEqual(responses[0]["id"], 1)
            self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "multi-agent-dispatcher")
            self.assertIn("resources", responses[0]["result"]["capabilities"])

            # 2. tools/list
            tools_by_name = {t["name"]: t for t in responses[1]["result"]["tools"]}
            expected = {
                "agent_doctor",
                "get_quotas",
                "open_monitor",
                "monitor_snapshot",
                "monitor_cancel_task",
                "worktree_create",
                "worktree_diff",
                "worktree_cleanup",
                "dispatch_task",
                "revise_task",
                "check_task",
                "cancel_task",
            }
            self.assertEqual(set(tools_by_name.keys()), expected)

            # Verify MCP App metadata on open_monitor and app-only visibility on monitor_snapshot
            open_meta = tools_by_name["open_monitor"].get("_meta") or {}
            self.assertEqual(open_meta["ui"]["resourceUri"], "ui://multi-agent-dispatcher/monitor.html")
            ep_types = {ep["type"] for ep in open_meta["com.google.antigravity/ui"]["entrypoints"]}
            self.assertEqual(ep_types, {"aux_pane", "global"})
            self.assertEqual(tools_by_name["monitor_snapshot"]["_meta"]["ui"]["visibility"], ["app"])

            # 3. agent_doctor
            doctor_payload = json.loads(responses[2]["result"]["content"][0]["text"])
            self.assertIn("workers", doctor_payload)
            self.assertEqual(set(doctor_payload["workers"].keys()), {"claude", "codex", "deepseek"})

            # 4. resources/list & 5. resources/read
            res_list = responses[3]["result"]["resources"]
            self.assertEqual(len(res_list), 1)
            self.assertEqual(res_list[0]["mimeType"], "text/html;profile=mcp-app")
            read_item = responses[4]["result"]["contents"][0]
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
    tid = args[2]
    msg = f"CODEX_REVISED({tid}): {prompt}"
else:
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

        def fake_chat(_base_url: str, _api_key: str, payload: dict, timeout_seconds: int = 120) -> dict:
            captured_msg_counts.append(len(payload["messages"]))
            idx = call_index["i"]
            call_index["i"] += 1
            return responses[idx]

        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-key"}), mock.patch.object(
            deepseek_worker, "_chat_completion", side_effect=fake_chat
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

        def fake_ds_chat(_base_url: str, _api_key: str, payload: dict, timeout_seconds: int = 120) -> dict:
            seen_models.append(payload["model"])
            if ds_idx["i"] == 1:
                has_rc = any("reasoning_content" in m for m in payload["messages"])
                seen_has_reasoning_in_revise.append(has_rc)
            resp = ds_responses[ds_idx["i"]]
            ds_idx["i"] += 1
            return resp

        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-key"}), mock.patch.object(
            deepseek_worker, "_chat_completion", side_effect=fake_ds_chat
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
        ), mock.patch.object(quota_mod, "fetch_deepseek_balance", return_value=fake_ds):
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
