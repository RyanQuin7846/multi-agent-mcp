"""Exercise interrupted JSONL capture with real pipes and no CLI credentials."""

import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from dispatcher.workers import base, codex_worker


class CodexRecoveryTests(unittest.TestCase):
    def run_child(self, cancel, log):
        # A single flushed write ensures both records precede cancellation.
        script = (
            "import time; "
            """print('notice\\n{"type":"thread.started","thread_id":"abc"}', flush=True); """
            "time.sleep(30)"
        )
        return base.run_subprocess_cancellable(
            [sys.executable, "-c", script], Path.cwd(), "", cancel, log, timeout_seconds=1
        )

    def test_cancel_with_stalled_log_sink(self):
        cancel = threading.Event()
        release = threading.Event()

        def log(line):
            if line == "[out] notice":
                cancel.set()
                release.wait(15)

        try:
            _, out, _, cancelled = self.run_child(cancel, log)
        finally:
            release.set()
        self.assertTrue(cancelled)
        self.assertEqual(codex_worker._parse_codex_jsonl(out)[0], "abc")

    def test_timeout_with_failed_log_sink(self):
        def log(line):
            raise OSError("log unavailable")

        _, out, err, cancelled = self.run_child(threading.Event(), log)
        self.assertFalse(cancelled)
        self.assertIn("timed out", err)
        self.assertEqual(codex_worker._parse_codex_jsonl(out)[0], "abc")

    def test_timeout_before_complete_start_event(self):
        partial = '{"type":"thread.started","thread_id":"ab'
        with (
            patch.object(codex_worker, "find_executable", return_value="codex"),
            patch.object(codex_worker, "_resume_args", return_value=["exec", "resume", "old"]),
            patch.object(
                codex_worker, "run_subprocess_cancellable",
                return_value=(-1, partial, "Process timed out after 1s.", False),
            ),
        ):
            for session in (None, "old"):
                result = codex_worker.run_codex_task("test", Path.cwd(), threading.Event(), session)
                self.assertFalse(result.ok)
                self.assertEqual(result.session_id, session)
