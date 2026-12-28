import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import server
from dispatcher import manager
from dispatcher.benchmark import BenchmarkManager
from dispatcher.credentials import _PRIVATE_KEY_LOG_LINE_LIMIT
from dispatcher.report_format import REPORT_FORMAT, revision_reminder
from dispatcher.workers import claude_worker, codex_worker, deepseek_worker
from dispatcher.workers.base import WorkerResult, run_subprocess_cancellable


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

    def test_redacts_assignments_and_json_fields_case_insensitively(self):
        samples = {
            'AWS_SECRET_ACCESS_KEY=synthetic': 'AWS_SECRET_ACCESS_KEY=[REDACTED:env]',
            'SECRET_KEY=synthetic': 'SECRET_KEY=[REDACTED:env]',
            'PRIVATE_KEY=synthetic': 'PRIVATE_KEY=[REDACTED:env]',
            'password=synthetic': 'password=[REDACTED:env]',
            'api_key=synthetic': 'api_key=[REDACTED:env]',
            '{"token": "synthetic", "note": "ready"}': '{"token": "[REDACTED:env]", "note": "ready"}',
            r'{"Password":"pass\"word", "note":"ready"}': '{"Password":"[REDACTED:env]", "note":"ready"}',
            r'{\"ToKeN\": \"synthetic\"}': r'{\"ToKeN\": \"[REDACTED:env]\"}',
        }
        for text, expected in samples.items():
            with self.subTest(text=text):
                self.assertEqual(manager._redact_credentials(text), expected)

    def test_preserves_ordinary_words_and_hyphenated_identifiers(self):
        text = 'token limit, monkey, password is wrong, "token" count, sk-learn-pipeline-transformers'
        self.assertEqual(manager._redact_credentials(text), text)
        self.assertEqual(
            manager._redact_credentials("sk-proj-AbCd0123EfGh4567IjKl8901-AnOtherPart"),
            "[REDACTED:api-key]",
        )

    def test_recovers_logging_after_unterminated_private_key(self):
        open_keys = {}
        redact = manager._redact_credentials
        self.assertEqual(redact("[out] -----BEGIN PRIVATE KEY-----", open_keys), "[out] [REDACTED:private-key]")
        self.assertEqual(redact("[err] other stream", open_keys), "[err] other stream")
        for _ in range(_PRIVATE_KEY_LOG_LINE_LIMIT):
            self.assertEqual(redact("[out] synthetic key body", open_keys), "")
        self.assertEqual(redact("[out] normal logging resumes", open_keys), "[out] normal logging resumes")


class PromptRedactionTests(unittest.TestCase):
    fake_key = "sk-AbCd0123EfGh4567IjKl8901"
    safe_key = "[REDACTED:api-key]"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.dispatch = manager.DispatchManager(self.root / "state")
        git_status = mock.patch.object(manager, "_git_status_files", return_value=[])
        git_status.start()
        self.addCleanup(git_status.stop)

    def call_monitor(self, name, **arguments):
        app = server.build_server(state_dir=self.dispatch.store.state_dir, compact_mode=False)
        response = app.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        self.assertFalse(response["result"]["isError"], response)
        return response["result"]["structuredContent"]

    def test_dispatch_and_revision_persist_only_redacted_text(self):
        prompt = f"Review {self.fake_key}"
        feedback = "Review SERVICE_TOKEN=synthetic"
        result = WorkerResult(ok=True, output="done", session_id="session")
        with mock.patch.object(manager, "run_codex_task", return_value=result) as worker:
            task = self.dispatch.dispatch_task("codex", prompt, str(self.root), wait_seconds=5)
            self.assertEqual(task["status"], "completed")
            self.dispatch.revise_task(task["task_id"], feedback, wait_seconds=5)
        saved = json.loads(self.dispatch.store.tasks_file.read_text(encoding="utf-8"))[task["task_id"]]
        self.assertEqual(saved["prompt"], f"Review {self.safe_key}")
        self.assertEqual(saved["last_feedback"], "Review SERVICE_TOKEN=[REDACTED:env]")
        self.assertEqual(worker.call_args.kwargs["prompt"], saved["last_feedback"] + "\n\n" + revision_reminder())

    def test_generated_labels_are_redacted_before_title_truncation(self):
        result = WorkerResult(ok=True, output="done")
        with mock.patch.object(manager, "run_codex_task", return_value=result):
            for label in (None, "修复｜好", f"修复｜{self.fake_key}"):
                with self.subTest(label=label):
                    task = self.dispatch.dispatch_task(
                        "codex", f"{self.fake_key} review", str(self.root), task_label=label, wait_seconds=5,
                    )
                    self.assertNotIn(self.fake_key[:12], task["label"])
                    if label == "修复｜好":
                        self.assertEqual(task["label"], label)
                    else:
                        self.assertIn("REDACTED", task["label"])

    def test_cli_receives_redacted_prompt_on_stdin(self):
        for worker, module, stdout in (
            ("claude", claude_worker, '{"result":"done","session_id":"session"}'),
            ("codex", codex_worker, '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}'),
        ):
            with (
                self.subTest(worker=worker),
                mock.patch.object(module, "find_executable", return_value="worker"),
                mock.patch.object(module, "run_subprocess_cancellable", return_value=(0, stdout, "", False)) as launch,
            ):
                self.dispatch.dispatch_task(worker, f"Review {self.fake_key}", str(self.root), wait_seconds=5)
                self.assertEqual(launch.call_args.kwargs["stdin_text"], f"Review {self.safe_key}\n\n{REPORT_FORMAT}")
                self.assertNotIn(self.fake_key, " ".join(launch.call_args.kwargs["cmd"]))

    def test_cli_log_pump_redacts_before_truncating(self):
        prefix = "x" * 285 + " "
        pem_body = "c3ludGhldGljIHByaXZhdGUga2V5IGJvZHk="

        def worker(**kwargs):
            code, _, _, _ = run_subprocess_cancellable(
                [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
                self.root,
                f"{prefix}{self.fake_key}\n{prefix}-----BEGIN PRIVATE KEY-----\n"
                f"{pem_body}\n-----END PRIVATE KEY-----\nfinished\n",
                kwargs["cancel_event"],
                on_log=kwargs["on_log"],
            )
            return WorkerResult(ok=code == 0, output="done", usage={"input_tokens": 1})

        with mock.patch.object(manager, "run_codex_task", side_effect=worker):
            task = self.dispatch.dispatch_task("codex", "Review", str(self.root), wait_seconds=5)
        self.assertEqual(task["status"], "completed")
        logs = self.dispatch.store.get_task(task["task_id"])["logs"]
        self.assertEqual(logs, [
            f"[out] {prefix}{self.safe_key}"[:306],
            f"[out] {prefix}[REDACTED:private-key]"[:306],
            "[out] finished",
        ])

    def test_legacy_logs_are_filtered_before_taking_query_and_monitor_tails(self):
        logs = [
            "[out] -----BEGIN PRIVATE KEY-----",
            "[out] synthetic key body",
            f"[err] retry {self.fake_key}",
            "[out] more key body",
            "[out] -----END PRIVATE KEY-----",
            "[out] finished",
        ]
        self.dispatch.store.create_task("legacy", {"worker": "codex", "status": "failed", "logs": logs})
        expected = ["[out] [REDACTED:private-key]", f"[err] retry {self.safe_key}", "[out] finished"]
        self.assertEqual(self.dispatch.check_task(task_id="legacy")["recent_logs"], expected)
        with mock.patch.object(server.QuotaService, "get_cached_quotas", return_value=None), mock.patch.object(
            server.QuotaService, "trigger_background_refresh"
        ):
            snapshot = self.call_monitor("monitor_snapshot")
        self.assertEqual(snapshot["tasks"][0]["recent_logs"], expected)
        detail = self.call_monitor("monitor_task_detail", task_id="legacy")
        self.assertEqual(detail["raw_logs"], expected)
        self.assertNotIn(self.fake_key, json.dumps(detail["formatted_logs"]))
        self.assertEqual(self.dispatch.store.get_task("legacy")["logs"], logs)

    def test_monitor_detail_redacts_legacy_prompt_and_feedback(self):
        prompt = f"Check {self.fake_key}"
        feedback = "Retry API_TOKEN=synthetic"
        self.dispatch.store.create_task("legacy", {
            "worker": "codex", "status": "completed", "prompt": prompt, "last_feedback": feedback,
        })
        detail = self.call_monitor("monitor_task_detail", task_id="legacy")
        self.assertEqual(detail["prompt"], f"Check {self.safe_key}")
        self.assertEqual(detail["last_feedback"], "Retry API_TOKEN=[REDACTED:env]")
        saved = self.dispatch.store.get_task("legacy")
        self.assertEqual((saved["prompt"], saved["last_feedback"]), (prompt, feedback))

    def test_deepseek_redacts_current_and_resumed_user_messages_for_api_and_session(self):
        store = self.dispatch.store
        store.save_session_messages("ds_legacy", [
            {"role": "user", "content": f"Check {self.fake_key}"},
            {"role": "assistant", "content": "done"},
        ])
        expected = [f"Check {self.safe_key}", "Retry SERVICE_TOKEN=[REDACTED:env]"]

        def response(base_url, api_key, payload, **kwargs):
            self.assertEqual([msg["content"] for msg in payload["messages"] if msg["role"] == "user"], expected)
            return {"choices": [{"message": {"content": "checked"}}]}

        with (
            mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "synthetic-auth", "DEEPSEEK_FORMAT_GATE": "0"}),
            mock.patch.object(deepseek_worker, "_chat_completion", side_effect=response) as request,
        ):
            result = deepseek_worker.run_deepseek_task(
                "Retry SERVICE_TOKEN=synthetic", self.root, store, threading.Event(), session_id="ds_legacy",
            )
        self.assertTrue(result.ok, result.error)
        request.assert_called_once()
        messages = store.load_session_messages("ds_legacy")
        self.assertEqual([msg["content"] for msg in messages if msg["role"] == "user"], expected)

    def test_benchmark_sanitizes_prompt_before_writing_or_dispatching(self):
        benchmark = BenchmarkManager(self.dispatch.store.state_dir, self.dispatch)
        candidate = WorkerResult(ok=True, output="candidate")
        judge = WorkerResult(ok=True, output=json.dumps({
            "winner": "Candidate A", "summary": "A wins",
            "evaluations": [
                {"candidate": label, "overall_score": score, "dimension_scores": {"quality": score},
                 "strengths": ["works"], "weaknesses": []}
                for label, score in (("Candidate A", 9), ("Candidate B", 8))
            ],
        }))
        prompt = f"Check {self.fake_key}"
        safe_prompt = f"Check {self.safe_key}"
        with (
            mock.patch.object(self.dispatch, "dispatch_task", wraps=self.dispatch.dispatch_task) as dispatch,
            mock.patch.object(manager, "run_claude_task", return_value=candidate),
            mock.patch.object(manager, "run_codex_task", return_value=candidate),
            mock.patch.object(manager, "run_deepseek_task", return_value=judge),
        ):
            view = benchmark.start_benchmark(
                prompt, str(self.root), candidates=[{"worker": "claude"}, {"worker": "codex"}],
                rubric=["quality"], wait_seconds=5,
            )
        self.assertEqual(view["status"], "completed")
        self.assertEqual(view["prompt"], safe_prompt)
        saved = json.loads(benchmark.store.file_path.read_text(encoding="utf-8"))[view["benchmark_id"]]
        self.assertEqual(saved["prompt"], safe_prompt)
        first, second, judge_call = [call.kwargs["prompt"] for call in dispatch.call_args_list]
        self.assertEqual(first, safe_prompt)
        self.assertEqual(second, safe_prompt)
        self.assertIn(safe_prompt, judge_call)
        self.assertNotIn(self.fake_key, judge_call)

        benchmark.store.create("legacy", {"prompt": prompt})
        self.assertEqual(benchmark.check_benchmark("legacy")["prompt"], safe_prompt)
        self.assertEqual(benchmark.store.get("legacy")["prompt"], prompt)
