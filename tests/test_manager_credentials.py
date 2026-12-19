import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dispatcher import manager
from dispatcher.workers.base import WorkerResult


class CredentialRedactionTests(unittest.TestCase):
    def test_worker_logs_and_result_are_filtered_before_persistence(self):
        fake_key = "sk-AbCd0123EfGh4567IjKl8901"
        pem_body = "c3ludGhldGljIHByaXZhdGUga2V5IGJvZHk="
        plain = "Finished the analysis. Bearer authentication is documented."

        def fake_worker(**kwargs):
            on_log = kwargs["on_log"]
            on_log(f"[out] debug: {fake_key}")
            on_log("[out] -----BEGIN OPENSSH PRIVATE KEY-----")
            on_log(f"[out] {pem_body}")
            on_log(f"[err] {plain}")
            on_log("[out] -----END OPENSSH PRIVATE KEY-----")
            on_log("[out] continuing")
            return WorkerResult(
                ok=True, output='export SERVICE_PASSWORD="two words"\n' + plain, usage={"input_tokens": 1},
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dispatcher = manager.DispatchManager(root / "state")
            with (
                mock.patch.object(manager, "run_codex_task", side_effect=fake_worker),
                mock.patch.object(manager, "_git_status_files", return_value=[]),
            ):
                task = dispatcher.dispatch_task("codex", "test", str(root), wait_seconds=5)
            saved = json.loads(dispatcher.store.tasks_file.read_text(encoding="utf-8"))[task["task_id"]]

        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["logs"], [
            "[out] debug: [REDACTED:api-key]", "[out] [REDACTED:private-key]", f"[err] {plain}", "[out] continuing",
        ])
        self.assertEqual(saved["output"], 'export SERVICE_PASSWORD="[REDACTED:env]"\n' + plain)

    def test_recognizes_common_credentials_and_preserves_surrounding_text(self):
        text = (
            "ghp_AbCd0123EfGh4567IjKl8901 xoxb-1234567890-1234567890-example\n"
            "Authorization: Bearer eyFakeToken0123456789.test.signature=\n"
            "SERVICE_API_KEY=synthetic MY_TOKEN=another MY_SECRET='secret value'\n"
            "-----BEGIN RSA PRIVATE KEY-----\nsynthetic key\n-----END RSA PRIVATE KEY-----\n"
            "Use sk-short or read about Bearer AuthenticationRequired."
        )
        self.assertEqual(manager._redact_credentials(text), (
            "[REDACTED:api-key] [REDACTED:api-key]\n"
            "Authorization: Bearer [REDACTED:bearer-token]\n"
            "SERVICE_API_KEY=[REDACTED:env] MY_TOKEN=[REDACTED:env] MY_SECRET='[REDACTED:env]'\n"
            "[REDACTED:private-key]\n"
            "Use sk-short or read about Bearer AuthenticationRequired."
        ))
