"""Timeouts keep a resumable session_id where possible and steer recovery away from blind re-dispatch."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

from dispatcher import manager as manager_mod
from dispatcher.workers import claude_worker, codex_worker, deepseek_worker, gemini_worker

TIMED_OUT = (-1, "", "Process timed out after 5s.", False)
CANCELLED = (-1, "", "", True)
FAILED = (1, "", "boom", False)
DONE = (0, '{"result":"ok"}', "", False)


def _flag_value(cmd: list[str], flag: str) -> str:
    return cmd[cmd.index(flag) + 1]


class _ClaudeCliCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        finder = mock.patch.object(claude_worker, "find_executable", return_value="claude-bin")
        self.find = finder.start()
        self.addCleanup(finder.stop)
        runner = mock.patch.object(claude_worker, "run_subprocess_cancellable", return_value=DONE)
        self.cli = runner.start()
        self.addCleanup(runner.stop)


class WorkerSessionIdTests(_ClaudeCliCase):
    def _run(self, **kwargs):
        return claude_worker.run_claude_task("p", self.root, threading.Event(), **kwargs)

    def test_new_task_sets_session_id_and_resume_does_not(self) -> None:
        first = self._run()
        cmd = self.cli.call_args.kwargs["cmd"]
        new_id = _flag_value(cmd, "--session-id")
        self.assertEqual(str(uuid.UUID(new_id)), new_id)
        self.assertNotIn("--resume", cmd)
        self.assertEqual(first.session_id, new_id)

        resumed = self._run(session_id="sess-1")
        cmd = self.cli.call_args.kwargs["cmd"]
        self.assertEqual(_flag_value(cmd, "--resume"), "sess-1")
        self.assertNotIn("--session-id", cmd)
        self.assertEqual(resumed.session_id, "sess-1")

    def test_timeout_cancel_and_error_keep_generated_session_id(self) -> None:
        for name, outcome in (("timeout", TIMED_OUT), ("cancel", CANCELLED), ("error", FAILED)):
            with self.subTest(name):
                self.cli.return_value = outcome
                res = self._run()
                self.assertFalse(res.ok)
                self.assertEqual(res.session_id, _flag_value(self.cli.call_args.kwargs["cmd"], "--session-id"))
                self.assertEqual(res.usage, {})
                self.assertFalse(res.usage_partial)

    def test_cli_reported_session_id_wins(self) -> None:
        stdout = json.dumps({"type": "result", "result": "ok", "session_id": "from-cli"})
        for name, outcome in (("success", (0, stdout, "", False)), ("cancel", (-1, stdout, "", True))):
            with self.subTest(name):
                self.cli.return_value = outcome
                self.assertEqual(self._run().session_id, "from-cli")

    def test_cli_never_started_records_no_session_id(self) -> None:
        bad_effort = self._run(reasoning_effort="bogus")
        self.assertEqual((bad_effort.raw_exit_code, bad_effort.session_id), (2, None))
        self.find.return_value = None
        missing = self._run()
        self.assertEqual((missing.raw_exit_code, missing.session_id), (127, None))
        self.cli.assert_not_called()


class TimeoutRecoveryTests(_ClaudeCliCase):
    def setUp(self) -> None:
        super().setUp()
        git_status = mock.patch.object(manager_mod, "_git_status_files", return_value=[])
        git_status.start()
        self.addCleanup(git_status.stop)
        self.mgr = manager_mod.DispatchManager(self.root / "state")
        self.work = self.root / "work"
        self.work.mkdir()

    def _returning(self, outcome):
        def fake(**_kwargs):
            # Keep mocks and the workspace alive until the worker thread has fully exited.
            self.addCleanup(threading.current_thread().join, 5)
            return outcome

        self.cli.side_effect = fake

    def test_timed_out_task_is_resumable_and_warns_against_redispatch(self) -> None:
        self._returning(TIMED_OUT)
        first = self.mgr.dispatch_task("claude", "do it", str(self.work), wait_seconds=10)
        session_id = _flag_value(self.cli.call_args.kwargs["cmd"], "--session-id")
        self.assertEqual(first["status"], "failed")
        self.assertEqual(first["session_id"], session_id)
        self.assertEqual(self.mgr.store.get_task(first["task_id"])["session_id"], session_id)
        self.assertIn(manager_mod.TIMEOUT_RESUME_HINT, first["hint"])

        self._returning(DONE)
        second = self.mgr.revise_task(first["task_id"], "close out", wait_seconds=10)
        self.assertEqual(second["status"], "completed")
        self.assertEqual(_flag_value(self.cli.call_args.kwargs["cmd"], "--resume"), session_id)
        self.assertNotIn(manager_mod.TIMEOUT_RESUME_HINT, second.get("hint", ""))

    def test_non_timeout_failure_has_no_timeout_hint(self) -> None:
        self._returning(FAILED)
        view = self.mgr.dispatch_task("claude", "do it", str(self.work), wait_seconds=10)
        self.assertEqual(view["status"], "failed")
        self.assertNotIn(manager_mod.TIMEOUT_RESUME_HINT, view.get("hint", ""))


class AllWorkersTimeoutRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.work = root / "work"
        self.work.mkdir()
        for patcher in (
            mock.patch.dict(os.environ, {
                "MULTI_AGENT_HOST_CLIENT": "", "MULTI_AGENT_DISABLED_WORKERS": "",
                "MULTI_AGENT_ENABLE_GEMINI_WORKER": "1", "DEEPSEEK_API_KEY": "test-only",
            }),
            mock.patch.object(manager_mod, "_git_status_files", return_value=[]),
            mock.patch.object(codex_worker, "find_executable", return_value="codex-bin"),
            mock.patch.object(gemini_worker, "find_agy_binary", return_value="agy-bin"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.mgr = manager_mod.DispatchManager(root / "state")

    def _dispatch(self, worker: str, **kwargs):
        view = self.mgr.dispatch_task(worker, "do it", str(self.work), wait_seconds=10, **kwargs)
        self.assertEqual(view["status"], "failed", view)
        return view

    def _assert_hint(self, view, session_id: str | None) -> None:
        self.assertEqual(view.get("session_id"), session_id)
        expected, other = manager_mod.TIMEOUT_RESUME_HINT, manager_mod.TIMEOUT_FRESH_HINT
        if session_id is None:
            expected, other = other, expected
        self.assertIn(expected, view["hint"])
        self.assertNotIn(other, view["hint"])

    def test_timeout_error_wordings(self) -> None:
        for error in (
            "Process timed out after 5s.", "DeepSeek task timed out after 5s.", "Gemini task timed out",
            "DeepSeek API request TIMED OUT after 5s.",
        ):
            with self.subTest(error):
                self.assertTrue(manager_mod._is_timeout_error(error))
        for error in (None, "", "boom", "Task cancelled by user/orchestrator."):
            with self.subTest(error=error):
                self.assertFalse(manager_mod._is_timeout_error(error))

    def test_codex_timeout_before_and_after_thread_started(self) -> None:
        started = json.dumps({"type": "thread.started", "thread_id": "t-1"}) + "\n{trunc"
        for stdout, session_id in ((started, "t-1"), ("", None)):
            with self.subTest(session_id=session_id), mock.patch.object(
                codex_worker, "run_subprocess_cancellable",
                return_value=(-1, stdout, "Process timed out after 5s.", False),
            ):
                self._assert_hint(self._dispatch("codex"), session_id)

    def test_gemini_timeout_with_and_without_conversation_id(self) -> None:
        flushed = json.dumps({"status": "TIMEOUT", "conversation_id": "g-1"})
        for stdout, session_id in ((flushed, "g-1"), ("", None)):
            with self.subTest(session_id=session_id), mock.patch.object(
                gemini_worker, "run_subprocess_cancellable",
                return_value=(-1, stdout, "Process timed out after 20s.", False),
            ):
                view = self._dispatch("gemini")
                self.assertEqual(view["error"], "Gemini task timed out")
                self._assert_hint(view, session_id)

    def test_deepseek_timeout_is_resumable(self) -> None:
        reply = {"choices": [{"message": {"content": "done"}}]}
        with mock.patch.object(deepseek_worker, "_chat_completion", return_value=reply) as chat:
            # A zero budget expires before the first request, taking the worker's real timeout path.
            first = self._dispatch("deepseek", timeout_seconds=0)
            chat.assert_not_called()
            self.assertEqual(first["error"], "DeepSeek task timed out after 0s.")
            session_id = first.get("session_id")
            self.assertTrue(session_id)
            self._assert_hint(first, session_id)
            self.assertTrue(self.mgr.store.load_session_messages(session_id))

            second = self.mgr.revise_task(first["task_id"], "close out", wait_seconds=10)
            self.assertEqual(second["status"], "completed", second)
            self.assertEqual(second["session_id"], session_id)


if __name__ == "__main__":
    unittest.main()
