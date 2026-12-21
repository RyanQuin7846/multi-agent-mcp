"""Regression coverage for the Git write boundary and DeepSeek cancellation."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from dispatcher import manager, worktree
from dispatcher.workers import deepseek_worker as worker


class GitBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "workspace"
        self.root.mkdir()

    def assert_denied(self, path, target):
        before = target.read_bytes() if target.is_file() else None
        touched = set()
        for name, args in (
            ("write_file", {"content": "new"}),
            ("edit_file", {"target": "old", "replacement": "new"}),
        ):
            with self.subTest(tool=name, path=path):
                result = worker._execute_tool(name, {"path": path, **args}, self.root, "workspace-write", touched)
                self.assertIn("Access denied", result)
                self.assertFalse(touched)
                if before is None:
                    self.assertFalse(target.exists())
                else:
                    self.assertEqual(target.read_bytes(), before)

    def test_metadata_and_traversal_denied_for_both_tools(self):
        for path in (
            ".git/config", ".GIT/config", "sub/.git/HEAD", "./.git/./config",
            "a/../../.git/config", ".gitmodules", "sub/.GitModules", ".git./config", ".git /config",
        ):
            target = (self.root / path).resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("old", encoding="utf-8")
            self.assert_denied(path, target)
        self.assert_denied("missing/.git/new", self.root / "missing/.git/new")
        self.assertFalse((self.root / "missing").exists())
        with self.assertRaisesRegex(ValueError, "Access denied"):
            worker._assert_writable(self.root, self.root)

    def test_linked_worktree_pointer_protected_but_readable(self):
        pointer = self.root / ".git"
        pointer.write_text("gitdir: ../old", encoding="utf-8")
        self.assert_denied(".git", pointer)
        result = worker._execute_tool("read_file", {"path": ".git"}, self.root, "read-only", set())
        self.assertIn("gitdir: ../old", result)

    def test_link_resolving_into_metadata(self):
        git_dir = self.root / ".git"
        git_dir.mkdir()
        config = git_dir / "config"
        config.write_text("old", encoding="utf-8")
        alias = self.root / "alias"
        if os.name == "nt":
            # Junctions do not require Windows developer mode, but restricted sandboxes may deny mklink.
            try:
                subprocess.run(
                    ["cmd", "/d", "/c", "mklink", "/J", "alias", ".git"],
                    cwd=self.root, check=True, capture_output=True,
                )
            except subprocess.CalledProcessError:
                self.skipTest("mklink /J denied in restricted sandbox")
        else:
            alias.symlink_to(git_dir, target_is_directory=True)
        self.assert_denied("alias/config", config)
        self.assert_denied("alias/nested/new", git_dir / "nested/new")

    def test_host_git_flags_and_environment(self):
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, " M file\n")) as run:
            worktree._run_git(["diff"], cwd=self.root)
            self.assertEqual(manager._git_status_files(self.root), ["M file"])
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            cmd = call.args[0]
            self.assertEqual(cmd[0], "git")
            for option in ("core.fsmonitor=", "core.hooksPath=", "core.attributesFile="):
                self.assertIn(("-c", option), list(zip(cmd, cmd[1:])))
            self.assertEqual(call.kwargs["env"]["GIT_CONFIG_NOSYSTEM"], "1")
            self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs["timeout"], 5)


def tool_response(*calls):
    tools = [
        {"id": str(i), "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        for i, (name, args) in enumerate(calls)
    ]
    return {"choices": [{"message": {"tool_calls": tools}}]}


WRITE = ("write_file", {"path": "output", "content": "unexpected"})
COMMAND = ("run_command", {"command": "echo unexpected"})


class CancellationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.mgr = manager.DispatchManager(self.root / "state")
        self.cancel = threading.Event()
        git_status = mock.patch.object(manager, "_git_status_files", return_value=[])
        git_status.start()
        self.addCleanup(git_status.stop)
        env = mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-only"})
        env.start()
        self.addCleanup(env.stop)
        self.chat_completion = worker._chat_completion
        chat = mock.patch.object(worker, "_chat_completion")
        self.chat = chat.start()
        self.addCleanup(chat.stop)

    def run_worker(self, **kwargs):
        return worker.run_deepseek_task(
            "test", self.root, self.mgr.store, self.cancel, sandbox_mode="full-access", **kwargs
        )

    def test_zero_budget_prevents_first_request(self):
        result = self.run_worker(timeout_seconds=0)
        self.assertFalse(result.ok)
        self.assertIn("timed out", result.error)
        self.chat.assert_not_called()

    def test_request_timeout_has_a_clear_error_after_one_retry(self):
        self.chat.side_effect = self.chat_completion
        with (
            mock.patch.object(self.cancel, "wait", return_value=False),
            mock.patch.object(worker.urllib.request, "urlopen", side_effect=TimeoutError) as urlopen,
        ):
            result = self.run_worker()
        self.assertFalse(result.ok)
        self.assertIn("timed out", result.error)
        self.chat.assert_called_once()
        self.assertEqual([c.kwargs["timeout"] for c in urlopen.call_args_list], [120, 120])

    def test_cancel_during_http_prevents_all_tool_calls(self):
        def reply(*args, **kwargs):
            self.cancel.set()
            return tool_response(WRITE, COMMAND)

        self.chat.side_effect = reply
        with mock.patch.object(worker, "_execute_tool") as execute:
            result = self.run_worker()
        self.assertFalse(result.ok)
        self.assertIn("cancelled", result.error)
        execute.assert_not_called()
        self.chat.assert_called_once()

    def test_cancel_before_second_call_preserves_completed_history(self):
        def log(line):
            if "-> tool run_command" in line:
                self.cancel.set()

        self.chat.return_value = tool_response(WRITE, COMMAND)
        with mock.patch.object(worker, "_execute_tool", wraps=worker._execute_tool) as execute:
            result = self.run_worker(on_log=log)
        self.assertFalse(result.ok)
        self.assertEqual(result.files_touched, ["output"])
        execute.assert_called_once()
        messages = self.mgr.store.load_session_messages(result.session_id)
        self.assertEqual(len(messages[-2]["tool_calls"]), 1)
        self.assertEqual(messages[-1]["tool_call_id"], "0")

    def test_request_timeout_shrinks_and_late_response_is_discarded(self):
        self.chat.side_effect = self.chat_completion
        with (
            mock.patch.object(worker, "time") as clock,
            mock.patch.object(worker.urllib.request, "urlopen") as urlopen,
        ):
            clock.monotonic.return_value = 0

            def reply(*args, **kwargs):
                clock.monotonic.return_value += 125
                response = tool_response(("list_files", {})) if urlopen.call_count == 1 else tool_response(WRITE)
                return io.BytesIO(json.dumps(response).encode())

            urlopen.side_effect = reply
            result = self.run_worker(timeout_seconds=130)
        self.assertEqual([c.kwargs["timeout"] for c in urlopen.call_args_list], [120, 5])
        self.assertFalse(result.ok)
        self.assertIn("timed out", result.error)
        self.assertFalse((self.root / "output").exists())

    def test_task_deadline_interrupts_real_command_and_stops_batch(self):
        command = f'"{sys.executable}" -c "import time; time.sleep(10)"'
        self.chat.return_value = tool_response(("run_command", {"command": command}), WRITE)
        start = time.monotonic()
        result = self.run_worker(timeout_seconds=0.5)
        self.assertLess(time.monotonic() - start, 5.5)
        self.assertFalse(result.ok)
        self.assertIn("timed out", result.error)
        self.assertLessEqual(self.chat.call_args.kwargs["deadline"], start + 0.6)
        self.chat.assert_called_once()
        self.assertFalse((self.root / "output").exists())

    def test_command_preserves_shell_and_output(self):
        out = worker._execute_tool(
            "run_command", {"command": "echo hello && echo warning 1>&2"}, self.root, "full-access", set()
        )
        self.assertIn("Exit code: 0", out)
        self.assertIn("hello", out)
        self.assertIn("[stderr]\nwarning", out)

    def test_dispatch_cancel_stops_running_command_and_reports_done(self):
        (self.root / "slow.py").write_text(
            "import pathlib, time\npathlib.Path('started').touch()\ntime.sleep(10)\n", encoding="utf-8"
        )
        self.chat.return_value = tool_response(("run_command", {"command": f'"{sys.executable}" slow.py'}), WRITE)
        task = self.mgr.dispatch_task(
            "deepseek", "test", str(self.root), sandbox_mode="full-access", wait_seconds=0, timeout_seconds=30
        )
        tid = task["task_id"]
        until = time.monotonic() + 5
        while not (self.root / "started").exists() and time.monotonic() < until:
            time.sleep(0.02)
        cancelled = self.mgr.cancel_task(tid)
        self.assertTrue((self.root / "started").exists())
        self.assertEqual(cancelled, {"task_id": tid, "cancelled": True, "cancel_state": "done", "status": "cancelled"})
        self.assertFalse((self.root / "output").exists())
        self.assertIs(self.chat.call_args.kwargs["cancel_event"], self.mgr._cancel_events[tid])
        again = self.mgr.cancel_task(tid)
        self.assertFalse(again["cancelled"])
        self.assertEqual(again["cancel_state"], "none")

    def test_cancel_wait_expired_is_only_requested(self):
        self.mgr.store.create_task("slow", {"status": "running"})
        self.mgr._cancel_events["slow"] = self.cancel
        done = mock.Mock(spec=threading.Event)
        done.wait.return_value = False
        self.mgr._events["slow"] = done
        result = self.mgr.cancel_task("slow")
        self.assertTrue(self.cancel.is_set())
        done.wait.assert_called_once_with(timeout=5.0)
        self.assertEqual(result, {
            "task_id": "slow", "cancelled": False, "cancel_state": "requested", "status": "running",
            "note": "Cancellation requested; worker is still winding down.",
        })
