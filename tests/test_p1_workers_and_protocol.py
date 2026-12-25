"""P1 regressions for worker boundaries, file edits, framing and Git isolation."""

from __future__ import annotations

import codecs
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dispatcher import mcp_protocol, worktree
from dispatcher.usage import merge_usage, normalize_usage
from dispatcher.workers import base, claude_worker, codex_worker, deepseek_worker


class TempCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()


class WorkerTests(TempCase):
    def setUp(self):
        super().setUp()
        self.cancel = threading.Event()
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.dict(os.environ, {
            "CODEX_MODEL": "", "CLAUDE_MODEL": "", "DEEPSEEK_API_KEY": "test-only",
        }))
        for worker in (codex_worker, claude_worker):
            stack.enter_context(mock.patch.object(worker, "find_executable", return_value="worker"))
        self.claude = stack.enter_context(mock.patch.object(claude_worker, "run_subprocess_cancellable"))
        self.codex = stack.enter_context(mock.patch.object(codex_worker, "run_subprocess_cancellable"))
        self.claude.return_value = (0, '{"result":"ok"}', "", False)
        self.codex.return_value = (0, '{"type":"agent_message","text":"ok"}', "", False)

    def test_argument_allowlist_and_environment_defaults(self):
        for run, cli, key in (
            (claude_worker.run_claude_task, self.claude, "CLAUDE_MODEL"),
            (codex_worker.run_codex_task, self.codex, "CODEX_MODEL"),
        ):
            for value in ("", "-x", "a" * 129, "中文", "x\n", *("x" + c + "y" for c in "&|^%<>;$`\"' \r\n\t")):
                for name in ("model", "session_id"):
                    with self.subTest(key=key, value=value, name=name), self.assertRaisesRegex(ValueError, name):
                        run("prompt", self.root, self.cancel, **{name: value})
            with mock.patch.dict(os.environ, {key: "unsafe&value"}), self.assertRaisesRegex(ValueError, "model"):
                run("prompt", self.root, self.cancel)
            cli.assert_not_called()
            model = "org/name_1.0:stable@latest"
            self.assertTrue(run("prompt", self.root, self.cancel, model=model).ok)
            self.assertIn(model, cli.call_args.kwargs["cmd"])
        self.assertEqual(base.validate_cli_arg("x" * 128, "model"), "x" * 128)

    def test_claude_native_candidates_and_custom_wrapper(self):
        shim = self.root / "claude.cmd"
        package = self.root / "node_modules" / "@anthropic-ai" / "claude-code"
        with (
            mock.patch.object(base, "os", environ={"LOCALAPPDATA": str(self.root)}) as platform,
            mock.patch.object(Path, "home", return_value=self.root),
        ):
            platform.name = "nt"
            for exe in (
                package / "bin" / "claude.exe",
                package / "node_modules" / "@anthropic-ai" / "claude-code-win32-x64" / "claude.exe",
                self.root / "Programs" / "claude" / "claude.exe",
                self.root / ".local" / "bin" / "claude.exe",
            ):
                exe.parent.mkdir(parents=True, exist_ok=True)
                exe.touch()
                self.assertEqual(base._unwrap_windows_npm_shim("claude", str(shim)), str(exe))
                custom = str(self.root / "custom.cmd")
                self.assertEqual(base._unwrap_windows_npm_shim("claude", custom), custom)
                exe.unlink()
            self.assertEqual(base._unwrap_windows_npm_shim("claude", str(shim)), str(shim))

    def test_health_probes_filter_secrets(self):
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "v1")) as run:
            for check in (claude_worker.check_claude_health, codex_worker.check_codex_health):
                self.assertTrue(check()["available"])
                self.assertNotIn("DEEPSEEK_API_KEY", run.call_args.kwargs["env"])

    def test_resume_sandbox_flag_placement(self):
        for help_text, expected in (
            ("  -s, --sandbox <MODE>", ["exec", "resume", "t.1", "-s", "read-only"]),
            ("  --sandbox <MODE>", ["exec", "resume", "t.1", "--sandbox", "read-only"]),
            ("  --dangerously-bypass-approvals-and-sandbox", ["exec", "-s", "read-only", "resume", "t.1"]),
        ):
            with self.subTest(help_text=help_text), mock.patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0, help_text)
            ) as probe:
                res = codex_worker.run_codex_task("x", self.root, self.cancel, "t.1", sandbox_mode="read-only")
                self.assertTrue(res.ok)
                self.assertNotIn("DEEPSEEK_API_KEY", probe.call_args.kwargs["env"])
                self.assertEqual(self.codex.call_args.kwargs["cmd"][1:6], expected)

    def test_resume_unavailable_help_and_invalid_mode(self):
        logs = []
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 3)):
            for mode in ("read-only", "unknown"):
                with self.assertRaisesRegex(ValueError, "sandbox"):
                    codex_worker.run_codex_task("x", self.root, self.cancel, "sid", sandbox_mode=mode)
            self.codex.assert_not_called()
            result = codex_worker.run_codex_task("x", self.root, self.cancel, "sid", on_log=logs.append)
        self.assertTrue(result.ok)
        self.assertIn("unverified", logs[0])
        self.assertEqual(self.codex.call_args.kwargs["cmd"][1:6], ["exec", "resume", "sid", "-s", "workspace-write"])

    def test_claude_requires_result_or_text(self):
        for raw in (
            "", " \n", "{broken", "[]", "{}", "null", "warning: retrying", "error: unavailable",
            '{"result":" "}', '{"result":"failed","is_error":true}',
        ):
            with self.subTest(raw=raw):
                self.claude.return_value = (0, raw, "", False)
                result = claude_worker.run_claude_task("x", self.root, self.cancel)
                self.assertFalse(result.ok)
                self.assertTrue(result.error)
        for raw in ('warning\n{"result":"成功"}', "成功"):
            self.claude.return_value = (0, raw, "", False)
            result = claude_worker.run_claude_task("x", self.root, self.cancel)
            self.assertTrue(result.ok)
            self.assertEqual(result.output, "成功")

    def test_codex_requires_agent_or_file_result(self):
        stream = '{"type":"thread.started","thread_id":"t"}\n{"type":"turn.completed","usage":{"tokens":1}}\n'
        for raw in ("", stream, stream + '{"type":"message","role":"user","text":"prompt"}', stream + "{bad"):
            with self.subTest(raw=raw):
                self.codex.return_value = (0, raw, "", False)
                result = codex_worker.run_codex_task("x", self.root, self.cancel)
                self.assertFalse(result.ok)
                self.assertTrue(result.error)
                self.assertEqual(result.output, "")

        def write_file(cmd, **kwargs):
            path = Path(cmd[cmd.index("-o") + 1])
            path.write_text("结果", encoding="utf-8")
            return 0, stream, "", False

        self.codex.side_effect = write_file
        result = codex_worker.run_codex_task("x", self.root, self.cancel)
        self.assertTrue(result.ok)
        self.assertEqual((result.output, result.session_id, result.usage), ("结果", "t", {"tokens": 1}))

    @staticmethod
    def codex_counts(total, last=None, *, wrapped=False):
        info = {"total_token_usage": total}
        if last is not None:
            info["last_token_usage"] = last
        event = {"type": "token_count", "info": info}
        return {"type": "event_msg", "payload": event} if wrapped else event

    def run_codex_stream(self, events, *, session_id=None, timeout=False, cancelled=False):
        stdout = "\n".join(json.dumps(event) for event in events) + "\n{incomplete"
        stderr = "Process timed out after 5s." if timeout else ""
        self.codex.return_value = (-1 if timeout or cancelled else 0, stdout, stderr, cancelled)
        return codex_worker.run_codex_task("x", self.root, self.cancel, session_id=session_id)

    def test_codex_multiple_turns_count_each_completion_once(self):
        first = {"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 10}
        second = {"input_tokens": 40, "cached_input_tokens": 20, "output_tokens": 5}
        total = {"input_tokens": 140, "cached_input_tokens": 80, "output_tokens": 15}
        result = self.run_codex_stream([
            {"type": "turn.started"},
            self.codex_counts({"input_tokens": 50, "output_tokens": 2}),
            {"type": "usage", "usage": {"input_tokens": 70, "output_tokens": 7}},
            self.codex_counts(first, wrapped=True),
            {"type": "turn.completed", "usage": first},
            {"type": "turn.started"},
            self.codex_counts(total),
            {"type": "turn.completed", "usage": second},
            {"type": "usage", "usage": total},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}},
        ])
        self.assertTrue(result.ok)
        self.assertFalse(result.usage_partial)
        self.assertEqual(result.usage, total)
        normalized = normalize_usage(result.usage, "codex")
        self.assertEqual((normalized["input_total"], normalized["input_cached"]), (140, 80))

    def test_codex_resume_returns_only_new_usage(self):
        first = {"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 10}
        second = {"input_tokens": 40, "cached_input_tokens": 20, "output_tokens": 5}
        total = {"input_tokens": 140, "cached_input_tokens": 80, "output_tokens": 15}
        output = {"type": "agent_message", "text": "done"}
        initial = self.run_codex_stream([
            {"type": "thread.started", "thread_id": "t1"},
            {"type": "turn.completed", "usage": first},
            output,
        ])
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "resume help")):
            resumed = self.run_codex_stream([
                {"type": "thread.started", "thread_id": "t1"},
                self.codex_counts(first, first),
                {"type": "turn.started"},
                self.codex_counts(total, second, wrapped=True),
                {"type": "turn.completed", "usage": second},
                output,
            ], session_id=initial.session_id)
        self.assertTrue(initial.ok and resumed.ok)
        self.assertEqual(self.codex.call_args.kwargs["cmd"][4:6], ["resume", "t1"])
        self.assertEqual(resumed.usage, second)
        self.assertEqual(merge_usage(initial.usage, resumed.usage), total)
        self.assertFalse(resumed.usage_partial)

    def test_codex_interruption_salvages_only_attributable_usage(self):
        first = {"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 10}
        current = {"input_tokens": 40, "cached_input_tokens": 20, "output_tokens": 5}
        total = {"input_tokens": 140, "cached_input_tokens": 80, "output_tokens": 15}
        start = {"type": "turn.started"}
        historical = self.codex_counts(first, first)
        running = self.codex_counts(total, current, wrapped=True)
        complete = {"type": "turn.completed", "usage": first}
        cases = (
            ("fresh without output", None, [], {}),
            ("fresh running", None, [start, self.codex_counts(first)], first),
            ("legacy usage only", None, [start, {"type": "usage", "usage": current}], current),
            ("fresh completed", None, [start, complete], first),
            ("fresh completed and running", None, [start, complete, start, running], total),
            ("fresh mixed counters", None, [
                start, complete, start, self.codex_counts({**total, "total_tokens": 155}),
            ], {**total, "total_tokens": 155}),
            ("resume baseline only", "t1", [historical, start], {}),
            ("resume first total ambiguous", "t1", [start, self.codex_counts(total)], {}),
            ("resume with baseline", "t1", [historical, start, running, running], current),
            ("resume without baseline", "t1", [
                start,
                self.codex_counts({"input_tokens": 120, "cached_input_tokens": 70, "output_tokens": 12},
                                  {"input_tokens": 20, "cached_input_tokens": 10, "output_tokens": 2}),
                running, running,
            ], current),
        )
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "resume help")):
            for cancelled in (False, True):
                for name, session_id, events, expected in cases:
                    with self.subTest(cancelled=cancelled, case=name):
                        result = self.run_codex_stream(
                            events, session_id=session_id, timeout=not cancelled, cancelled=cancelled
                        )
                        self.assertFalse(result.ok)
                        self.assertEqual(result.usage, expected)
                        self.assertIs(result.usage_partial, bool(expected))

    def test_codex_resume_probe_cached_by_binary_stat_and_skips_failures(self):
        fake_bin = self.root / "codex_fake.exe"
        fake_bin.write_bytes(b"v1")
        with mock.patch.object(codex_worker, "find_executable", return_value=str(fake_bin)), \
                mock.patch.object(subprocess, "run", side_effect=[
                    subprocess.TimeoutExpired(str(fake_bin), 3),
                    subprocess.CompletedProcess([], 0, "  --dangerously-bypass-approvals-and-sandbox"),
                    subprocess.CompletedProcess([], 0, "  -s, --sandbox <MODE>"),
                ]) as probe:
            # Transient failure is not cached.
            r1 = codex_worker.run_codex_task("x", self.root, self.cancel, "sid-1")
            self.assertTrue(r1.ok)
            # First verified probe populates cache; second call hits cache without re-probing.
            r2 = codex_worker.run_codex_task("x", self.root, self.cancel, "sid-1", sandbox_mode="read-only")
            r3 = codex_worker.run_codex_task("x", self.root, self.cancel, "sid-1", sandbox_mode="read-only")
            self.assertTrue(r2.ok and r3.ok)
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(self.codex.call_args.kwargs["cmd"][1:6], ["exec", "-s", "read-only", "resume", "sid-1"])
            # Updating binary size/mtime invalidates cache and re-probes.
            fake_bin.write_bytes(b"v2-upgraded")
            r4 = codex_worker.run_codex_task("x", self.root, self.cancel, "sid-1", sandbox_mode="read-only")
            self.assertTrue(r4.ok)
            self.assertEqual(probe.call_count, 3)
            self.assertEqual(self.codex.call_args.kwargs["cmd"][1:6], ["exec", "resume", "sid-1", "-s", "read-only"])

    def test_codex_cancel_preserves_parsed_session_id(self):
        res = self.run_codex_stream(
            [{"type": "thread.started", "thread_id": "t-new-123"}],
            session_id=None,
            cancelled=True,
        )
        self.assertFalse(res.ok)
        self.assertEqual(res.session_id, "t-new-123")

    def test_codex_token_count_missing_field_does_not_zero_baseline_and_beats_stale_usage(self):
        # Missing cached_input_tokens in middle snapshot must not erase 60 -> 80 delta (should be +20, not +80).
        res = self.run_codex_stream([
            {"type": "turn.started"},
            self.codex_counts({"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 10}),
            {"type": "usage", "usage": {"input_tokens": 10, "output_tokens": 1}},
            self.codex_counts({"input_tokens": 110, "output_tokens": 12}),
            self.codex_counts({"input_tokens": 130, "cached_input_tokens": 80, "output_tokens": 15}),
        ], cancelled=True)
        self.assertFalse(res.ok)
        self.assertTrue(res.usage_partial)
        self.assertEqual(res.usage, {"input_tokens": 130, "cached_input_tokens": 80, "output_tokens": 15})

    def test_codex_headless_isolation_flags_and_opt_out(self):
        self.assertTrue(codex_worker.run_codex_task("x", self.root, self.cancel).ok)
        cmd_default = self.codex.call_args.kwargs["cmd"]
        self.assertIn("notify=[]", cmd_default)
        self.assertIn("mcp_servers={}", cmd_default)
        self.assertIn("plugins={}", cmd_default)
        with mock.patch.dict(os.environ, {"CODEX_HEADLESS_ISOLATE": "0"}):
            self.assertTrue(codex_worker.run_codex_task("x", self.root, self.cancel).ok)
            cmd_opt_out = self.codex.call_args.kwargs["cmd"]
            self.assertNotIn("notify=[]", cmd_opt_out)
            self.assertNotIn("mcp_servers={}", cmd_opt_out)
            self.assertNotIn("plugins={}", cmd_opt_out)


class ProcessTests(TempCase):
    def test_strip_secrets_keep_and_override(self):
        secrets = {"A_API_KEY": "host", "B_toKen": "host", "C_SECRET": "host", "d_password": "host"}
        with mock.patch.dict(os.environ, {**secrets, "NORMAL": "kept"}, clear=True):
            self.assertEqual(base.build_sanitized_subprocess_env(), {"NORMAL": "kept"})
            env = base.build_sanitized_subprocess_env({"A_API_KEY": "child"}, keep_vars=["b_token"])
            self.assertEqual({k.upper(): v for k, v in env.items()}, {
                "A_API_KEY": "child", "B_TOKEN": "host", "NORMAL": "kept",
            })
            self.assertEqual(os.environ["A_API_KEY"], "host")

    def test_real_children_only_receive_explicit_secrets(self):
        script = self.root / "check.py"
        script.write_text(
            "import os, sys\nprint(os.getenv('DEEPSEEK_API_KEY'), os.getenv('OTHER_TOKEN'), sys.stdin.read())",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "host", "OTHER_TOKEN": "private"}):
            code, out, err, cancelled = base.run_subprocess_cancellable(
                [sys.executable, str(script)], self.root, "中文", threading.Event(), env={"OTHER_TOKEN": "public"}
            )
            self.assertEqual((code, out.strip(), err, cancelled), (0, "None public 中文", "", False))
            out = deepseek_worker._run_command(f'"{sys.executable}" check.py', self.root, 5, None, None)
            self.assertEqual(out, "Exit code: 0\nNone None")
            out = base.run_no_child_subprocess([sys.executable, str(script)])
            self.assertEqual(out.stdout.strip(), "None None")

    def test_full_pipe_cannot_block_deadline_or_cancel(self):
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                stop = threading.Event()
                if cancelled:
                    stop.set()
                start = time.monotonic()
                code, _, err, was_cancelled = base.run_subprocess_cancellable(
                    [sys.executable, "-c", "import time; time.sleep(10)"],
                    self.root, "x" * (2 * 1024 * 1024), stop, timeout_seconds=0.25,
                )
                self.assertLess(time.monotonic() - start, 5)
                self.assertNotEqual(code, 0)
                self.assertEqual(cancelled, was_cancelled)
                self.assertEqual("timed out" in err, not cancelled)

    def test_taskkill_failure_or_timeout_falls_back_and_reaps(self):
        with (
            mock.patch.object(base, "os") as platform,
            mock.patch.object(base, "windows_no_window_kwargs", return_value={}),
            mock.patch.object(subprocess, "run") as kill,
        ):
            platform.name = "nt"
            for outcome in (0, 1, subprocess.TimeoutExpired("taskkill", 3)):
                proc = mock.Mock(pid=123)
                kill.side_effect = outcome if isinstance(outcome, Exception) else None
                kill.return_value.returncode = outcome
                base._terminate_process_tree(proc)
                self.assertEqual(kill.call_args.args[0], ["taskkill", "/F", "/T", "/PID", "123"])
                self.assertEqual(kill.call_args.kwargs["stdin"], subprocess.DEVNULL)
                self.assertEqual(proc.kill.called, outcome != 0)
                proc.wait.assert_called_once_with(timeout=3)

    def test_posix_starts_session_and_kills_group(self):
        with (
            mock.patch.object(base, "os") as platform,
            mock.patch.object(base, "signal") as signals,
            mock.patch.object(subprocess, "Popen") as launch,
        ):
            platform.name = "posix"
            proc = launch.return_value
            proc.stdout = proc.stderr = proc.stdin = None
            proc.poll.return_value = None
            stop = threading.Event()
            stop.set()
            base.run_subprocess_cancellable(["cli"], self.root, "", stop)
            self.assertTrue(launch.call_args.kwargs["start_new_session"])
            platform.killpg.assert_called_once_with(proc.pid, signals.SIGKILL)
            proc.wait.assert_called_once_with(timeout=3)
            proc.kill.assert_not_called()


class EditTests(TempCase):
    def setUp(self):
        super().setUp()
        # Isolate replace spies from concurrent TaskStore writes in other modules.
        worker_os = mock.patch.object(deepseek_worker, "os", SimpleNamespace(**vars(os)))
        self.worker_os = worker_os.start()
        self.addCleanup(worker_os.stop)
        self.path = self.root / "sample.txt"
        self.touched = set()

    def edit(self, target, replacement):
        return deepseek_worker._execute_tool(
            "edit_file", {"path": self.path.name, "target": target, "replacement": replacement},
            self.root, "workspace-write", self.touched,
        )

    def test_encoding_bom_line_endings_and_first_match(self):
        for encoding, bom, extra in (
            ("utf-8", b"", ""), ("utf-8", codecs.BOM_UTF8, ""),
            ("gbk", b"", ""), ("gb18030", b"", "😀"),
            ("utf-16-le", codecs.BOM_UTF16_LE, ""), ("utf-16-be", codecs.BOM_UTF16_BE, ""),
        ):
            for nl in ("\r\n", "\n"):
                with self.subTest(encoding=encoding, bom=bom, newline=nl):
                    original = f"你好{nl}世界{nl}你好{nl}世界{extra}"
                    self.path.write_bytes(bom + original.encode(encoding))
                    self.touched.clear()
                    with mock.patch.object(self.worker_os, "replace", wraps=os.replace) as replace:
                        result = self.edit("你好\n世界", "第一行\r\n第二行")
                    self.assertIn("first occurrence", result)
                    self.assertEqual(self.touched, {self.path.name})
                    expected = f"第一行{nl}第二行{nl}你好{nl}世界{extra}"
                    self.assertEqual(self.path.read_bytes(), bom + expected.encode(encoding))
                    # Other tests' lingering background threads may call os.replace too: only count this file's.
                    mine = [c for c in replace.call_args_list if Path(c.args[1]) == self.path]
                    self.assertEqual(len(mine), 1)
                    src, dest = mine[0].args
                    self.assertEqual((src.parent, dest), (self.root, self.path))

    def test_reject_invalid_bytes_unencodable_edits_and_missing_target(self):
        for data, replacement in (
            (b"old\xff", "new"), (codecs.BOM_UTF16_LE + b"old", "new"),
            ("old中文".encode("gbk"), "😀"), (b"other", "new"),
        ):
            with self.subTest(data=data):
                self.path.write_bytes(data)
                with mock.patch.object(self.worker_os, "replace") as replace:
                    self.assertIn("error", self.edit("old", replacement).lower())
                replace.assert_not_called()
                self.assertEqual(self.path.read_bytes(), data)
                self.assertFalse(self.touched)

    def test_failed_replace_leaves_original_and_removes_temp(self):
        self.path.write_bytes(b"old\r\n")
        with mock.patch.object(self.worker_os, "replace", side_effect=OSError("locked")):
            self.assertIn("locked", self.edit("old", "new"))
        self.assertEqual(self.path.read_bytes(), b"old\r\n")
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertFalse(self.touched)

    def test_missing_target_reports_closest_line_with_60_character_preview(self):
        line = "  closest line " + "abc" * 20
        self.path.write_bytes(f"unrelated\r\n\r\n{line}\r\nanother line".encode("utf-8"))
        self.assertEqual(
            self.edit("\n  \n" + line.replace("closest", "closesx") + "\nmissing", "new"),
            f'Error: target snippet not found in sample.txt. Closest match near line 3: "{line[:60]}"',
        )
        self.assertFalse(self.touched)

    def test_missing_target_redacts_preview_and_omits_it_without_candidates(self):
        # Place the dummy value across the 60-character boundary to verify redaction precedes slicing.
        line = " " * 48 + "API_KEY=dummy-test-value"
        self.path.write_text(line, encoding="utf-8")
        result = self.edit(" " * 48 + "API_KEY=missing", "new")
        self.assertIn('Closest match near line 1: "' + " " * 48 + 'API_KEY=[RED"', result)
        self.assertNotIn("dummy", result)
        for contents in ("", " \r\n\t"):
            self.path.write_bytes(contents.encode("utf-8"))
            self.assertEqual(self.edit("missing", "new"), "Error: target snippet not found in sample.txt.")


class ProtocolTests(unittest.TestCase):
    @staticmethod
    def frame(data):
        return f"Content-Length: {len(data)}\r\nContent-Type: application/json\r\n\r\n".encode() + data

    def serve(self, stream):
        server = mcp_protocol.StdioMCPServer("测试")
        output, errors = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "stdin", stream),
            mock.patch.object(sys, "stdout", output),
            mock.patch.object(sys, "stderr", errors),
        ):
            server.run_stdio()
        return output.getvalue().encode(), errors.getvalue()

    def test_consecutive_multibyte_frames_and_line_json(self):
        class ShortReads(io.BytesIO):
            def read(self, size=-1):
                return super().read(min(size, 2))

        first = '{"id":1,"method":"initialize","params":{"clientInfo":{"name":"中文🚀"}}}'.encode()
        second = '{"id":2,"method":"initialize","params":{"clientInfo":{"name":"版本"}}}'.encode()
        line = '{"id":3,"method":"initialize","params":{"clientInfo":{"name":"行"}}}\n'.encode()
        data = self.frame(first) + self.frame(second) + line + self.frame(first)
        for stream in (io.TextIOWrapper(io.BytesIO(data)), ShortReads(data), io.StringIO(data.decode())):
            with self.subTest(stream=type(stream)), stream:
                out, errors = self.serve(stream)
                for expected_id in (1, 2, 3, 1):
                    if expected_id == 3:
                        payload, out = out.split(b"\n", 1)
                    else:
                        header, out = out.split(b"\r\n\r\n", 1)
                        length = int(header.removeprefix(b"Content-Length: "))
                        payload, out = out[:length], out[length:]
                    response = json.loads(payload)
                    self.assertEqual(response["id"], expected_id)
                    self.assertEqual(response["result"]["serverInfo"]["name"], "测试")
                self.assertFalse(out)
                self.assertNotIn("Invalid", errors)

    def test_initialize_negotiates_supported_version(self):
        server = mcp_protocol.StdioMCPServer("test")
        default = mcp_protocol.SUPPORTED_PROTOCOL_VERSION
        for params in (
            {"protocolVersion": default},
            {"protocolVersion": "中文🚀"},
            {},
            {"protocolVersion": ""},
            {"protocolVersion": None},
            {"protocolVersion": 0},
            {"protocolVersion": []},
        ):
            with self.subTest(params=params):
                response = server.handle_message({"id": 1, "method": "initialize", "params": params})
                self.assertEqual(response["result"]["protocolVersion"], default)

    def test_bad_frames_do_not_consume_following_messages(self):
        data = b"Content-Length: -1\n\n" + self.frame(b"\xff") + self.frame(b"{")
        data += b'{"id":9,"method":"ping"}\nContent-Length: 10\r\n\r\n{}'
        out, errors = self.serve(io.BytesIO(data))
        self.assertEqual(json.loads(out)["id"], 9)
        self.assertIn("Invalid JSON", errors)
        self.assertIn("Incomplete", errors)


class WorktreeTests(TempCase):
    def git(self, repo, *args):
        return subprocess.run(
            ["git", "-c", "core.hooksPath=", "-c", "user.name=Test", "-c", "user.email=test@example.org",
             "-c", "commit.gpgSign=false", *args],
            cwd=repo, check=True, capture_output=True, env=base.build_sanitized_subprocess_env(),
            **base.windows_no_window_kwargs(),
        ).stdout

    def make_repo(self, name="repo"):
        repo = self.root / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        (repo / "file.txt").write_bytes(b"before\n")
        self.git(repo, "add", "file.txt")
        self.git(repo, "commit", "-qm", "initial")
        return repo

    def test_refs_validated_before_git(self):
        with mock.patch.object(worktree, "_run_git") as git:
            for ref in ("", "-x", "HEAD..main", "x@{0}", "x&y", "a b", "HEAD\n", "x" * 129, "a|b", "%PATH%"):
                with self.subTest(ref=ref):
                    with self.assertRaisesRegex(ValueError, "base_ref"):
                        worktree.create_worktree(str(self.root), "worker", "name", base_branch=ref)
                    with self.assertRaisesRegex(ValueError, "base_ref"):
                        worktree.inspect_worktree_diff(str(self.root), base_ref=ref)
            git.assert_not_called()
        for ref in ("HEAD", "HEAD~2^", "origin/feature-one", "v1.2.3", "abc_123"):
            self.assertEqual(worktree._base_ref(ref), ref)

    def test_stable_distinct_safe_slugs(self):
        names = ("中文", "中文二", "fix 中文", "fix 任务", "!", "", "task", "a" * 60 + "中")
        slugs = [worktree._slugify(name) for name in names]
        self.assertEqual(len(set(slugs)), len(names))
        for name, slug in zip(names, slugs):
            self.assertRegex(slug, r"^[a-z0-9._-]+-[0-9a-f]{8}$")
            self.assertEqual(worktree._slugify(name), slug)
            self.assertLessEqual(len(slug), 48)
        self.assertEqual(worktree._slugify("Fix Auth"), "fix-auth")

    def test_verified_reuse_and_rejection_of_wrong_branch(self):
        repo = self.make_repo()
        args = (str(repo), "codex", "修复任务")
        created = worktree.create_worktree(*args)
        self.assertTrue(created["created"])
        path = Path(created["worktree_path"])
        self.assertTrue(worktree.create_worktree(*args)["reused"])
        self.git(path, "switch", "-c", "other")
        with self.assertRaisesRegex(ValueError, "branch mismatch"):
            worktree.create_worktree(*args)
        self.git(path, "switch", "--detach")
        with self.assertRaisesRegex(ValueError, "branch mismatch"):
            worktree.create_worktree(*args)

    def test_directory_and_other_repo_rejected_even_with_same_branch(self):
        repo = self.make_repo()
        other = self.make_repo("other")
        root = self.root / "trees"
        (root / "codex-plain").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "non-worktree"):
            worktree.create_worktree(str(repo), "codex", "plain", worktrees_root=str(root))
        worktree.create_worktree(str(other), "codex", "test", worktrees_root=str(root))
        with self.assertRaisesRegex(ValueError, "not registered"):
            worktree.create_worktree(str(repo), "codex", "test", worktrees_root=str(root))

    def test_diff_includes_index_working_tree_and_untracked_without_staging(self):
        repo = self.make_repo()
        self.assertEqual(worktree.inspect_worktree_diff(str(repo))["diff"], "")
        (repo / "added.txt").write_bytes(b"staged only\n")
        self.git(repo, "add", "added.txt")
        (repo / "file.txt").write_bytes(b"unstaged only\n")
        (repo / "新 文件.txt").write_bytes("未跟踪\n".encode())
        (repo / "-empty").touch()
        before = self.git(repo, "status", "--porcelain")
        result = worktree.inspect_worktree_diff(str(repo))
        self.assertFalse(result["diff_truncated"])
        for text in ("+staged only", "+unstaged only", "+未跟踪", "-empty"):
            self.assertIn(text, result["diff"])
        self.assertCountEqual(result["untracked_files"], ["新 文件.txt", "-empty"])
        self.assertIn("added.txt", result["diff_stat"])
        self.assertTrue(worktree.inspect_worktree_diff(str(repo), "HEAD", 10)["diff_truncated"])
        self.assertEqual(self.git(repo, "status", "--porcelain"), before)

    def test_git_errors_never_look_like_clean_checkout(self):
        with self.assertRaisesRegex(RuntimeError, "git rev-parse failed"):
            worktree.inspect_worktree_diff(str(self.root))
        repo = self.make_repo()
        with self.assertRaisesRegex(RuntimeError, "git diff failed"):
            worktree.inspect_worktree_diff(str(repo), "no-such-branch")
        for failure in ("status", "ls-files", "--no-index"):
            def fake_git(args, cwd):
                if failure in args:
                    return subprocess.CompletedProcess(args, 1, "", "read failed")
                return subprocess.CompletedProcess(args, 0, "new\0" if "ls-files" in args else "", "")

            with self.subTest(failure=failure), mock.patch.object(worktree, "_run_git", side_effect=fake_git):
                with self.assertRaisesRegex(RuntimeError, "read failed"):
                    worktree.inspect_worktree_diff(str(repo))


class DeepSeekLoopTests(TempCase):
    REPORT = (
        "结论: 可签收\n状态: ✅完成\n做了什么: 无\n改动文件: 无\n"
        "验收证据: 无\n遗留问题: 无\n待裁决: 无"
    )

    @staticmethod
    def response(content="", *, usage=None, tool_calls=None):
        message = {"role": "assistant", "content": content}
        if tool_calls:
            message["tool_calls"] = tool_calls
        return {"choices": [{"message": message}], "usage": usage or {}}

    def run_script(self, responses, *, env=None, prompt="test prompt", **options):
        self.store = mock.Mock()
        self.store.load_session_messages.return_value = None
        self.requests = []
        script = iter(responses)

        def complete(_base_url, _api_key, payload, **kwargs):
            self.requests.append(json.loads(json.dumps(payload)))
            response = next(script)
            if isinstance(response, Exception):
                raise response
            return response

        with (
            mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "test-only", "DEEPSEEK_FORMAT_GATE": "1",
                "DEEPSEEK_FOLD_PROMPT_TOKENS": "40000", "DEEPSEEK_FOLD_INTERVAL": "4",
                **(env or {}),
            }),
            mock.patch.object(deepseek_worker, "_chat_completion", side_effect=complete),
        ):
            return deepseek_worker.run_deepseek_task(
                prompt, self.root, self.store, threading.Event(),
                sandbox_mode="read-only", **options,
            )

    def test_step_budget_truncates_only_when_final_tool_work_remains(self):
        for exhausted in (True, False):
            with self.subTest(exhausted=exhausted):
                calls = [
                    {"id": f"call_{step}", "function": {"name": "list_files", "arguments": "{}"}}
                    for step in range(3)
                ]
                result = self.run_script([
                    self.response(tool_calls=[calls[0]]),
                    self.response(tool_calls=[calls[1]]),
                    self.response(tool_calls=[calls[2]]) if exhausted else self.response(self.REPORT),
                ], max_steps=3)
                self.assertTrue(result.ok)
                self.assertEqual(result.usage["steps"], 3)
                self.assertIs(result.usage["truncated"], exhausted)
                self.assertEqual(self.requests[-1]["tool_choice"], "none")
                self.assertEqual(
                    result.output, "Reached max_steps (3). Files touched: []" if exhausted else self.REPORT
                )
                saved_messages = self.store.save_session_messages.call_args.args[1]
                self.assertEqual([m["tool_call_id"] for m in saved_messages if m["role"] == "tool"],
                                 ["call_0", "call_1"])

    def test_fold_threshold_and_interval_preserve_prefix_between_folds(self):
        cases = (
            ("below threshold", "100", "3", [99] * 7, [0] * 8, 0),
            ("exact threshold", "100", "3", [99, 99] + [100] * 5, [0, 0, 0, 3, 3, 3, 6, 6], 2),
            ("interval only", "0", "4", [0] * 7, [0, 0, 0, 3, 3, 3, 3, 7], 2),
        )
        for name, threshold, interval, prompt_tokens, expected, folds in cases:
            with self.subTest(name=name):
                responses = [
                    self.response(
                        usage={"prompt_tokens": tokens},
                        tool_calls=[
                            {"id": f"call-{step}-{idx}", "type": "function",
                             "function": {"name": "list_files", "arguments": "{}"}}
                            for idx in range(7 if step == 0 else 1)
                        ],
                    )
                    for step, tokens in enumerate(prompt_tokens)
                ]
                responses.append(self.response(self.REPORT))
                with (
                    mock.patch.object(deepseek_worker, "_execute_tool", return_value="x" * 700),
                    mock.patch.object(deepseek_worker, "_fold_old_tool_messages",
                                      wraps=deepseek_worker._fold_old_tool_messages) as fold,
                ):
                    result = self.run_script(responses, env={
                        "DEEPSEEK_FOLD_PROMPT_TOKENS": threshold, "DEEPSEEK_FOLD_INTERVAL": interval,
                    })
                self.assertTrue(result.ok)
                observed = [
                    sum(m["role"] == "tool" and m["content"].startswith(deepseek_worker.FOLDED_PREFIX)
                        for m in request["messages"])
                    for request in self.requests
                ]
                self.assertEqual(observed, expected)
                self.assertEqual(fold.call_count, folds)
                self.assertEqual(result.usage["fold_count"], folds)
                self.assertEqual(result.usage["folded_messages"], expected[-1])

    def test_fold_invalidates_only_reads_whose_results_were_folded(self):
        for path in ("old.txt", "recent.txt"):
            (self.root / path).write_text("x" * 1000 + "\n", encoding="utf-8")

        def read(call_id, path):
            return {"id": call_id, "type": "function",
                    "function": {"name": "read_file", "arguments": json.dumps({"path": path})}}

        fillers = [
            {"id": f"list-{idx}", "type": "function", "function": {"name": "list_files", "arguments": "{}"}}
            for idx in range(5)
        ]
        result = self.run_script([
            self.response(tool_calls=[read("old", "old.txt"), *fillers, read("recent", "recent.txt")],
                          usage={"prompt_tokens": 40000}),
            self.response(tool_calls=[read("old-again", "old.txt"), read("recent-again", "recent.txt")]),
            self.response(self.REPORT),
        ], env={"DEEPSEEK_FOLD_INTERVAL": "2"})
        outputs = {m["tool_call_id"]: m["content"] for m in self.requests[-1]["messages"] if m["role"] == "tool"}
        self.assertTrue(outputs["old"].startswith(deepseek_worker.FOLDED_PREFIX))
        self.assertTrue(outputs["old-again"].startswith("File: old.txt"))
        self.assertTrue(outputs["recent-again"].startswith("[Already read recent.txt"))
        self.assertEqual(result.usage["folded_messages"], 1)

    def test_compliant_reports_skip_rewrite(self):
        reports = (
            self.REPORT,
            self.REPORT.replace(":", "：").replace("\n", "\r\n") + "\r\n",
            self.REPORT + "\n补充" * 18,
        )
        for report in reports:
            with self.subTest(report=report):
                result = self.run_script([self.response(report)])
                self.assertEqual(result.output, report)
                self.assertEqual(result.usage["format_retry"], 0)
                self.assertIs(result.usage["format_valid"], True)
                self.assertEqual(len(self.requests), 1)

    def test_report_violations_trigger_one_same_thread_text_rewrite(self):
        cases = (
            (self.REPORT.replace("待裁决: 无", "前文中的待裁决: 无"), "Missing field at the start of a line: 待裁决:"),
            ("汇报如下\n" + self.REPORT, "The first line must start with '结论:'"),
            ("\n" + self.REPORT, "The first line must start with '结论:'"),
            (self.REPORT + "\n补充" * 19, "Report exceeds 25 lines"),
            ("", "Empty report"),
        )
        for original, violation in cases:
            with self.subTest(violation=violation, original=original):
                first_usage = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
                rewrite_usage = {
                    "prompt_tokens": 20, "completion_tokens": 3, "total_tokens": 23,
                    "prompt_cache_hit_tokens": 8, "completion_tokens_details": {"reasoning_tokens": 1},
                }
                result = self.run_script([
                    self.response(original, usage=first_usage),
                    self.response(self.REPORT, usage=rewrite_usage),
                ])
                self.assertTrue(result.ok)
                self.assertEqual(result.output, self.REPORT)
                self.assertEqual(result.usage["format_retry"], 1)
                self.assertIs(result.usage["format_valid"], True)
                self.assertEqual(result.usage["steps"], 1)
                self.assertEqual(result.usage["prompt_tokens"], 30)
                self.assertEqual(result.usage["completion_tokens"], 5)
                self.assertEqual(result.usage["total_tokens"], 35)
                self.assertEqual(result.usage["cached_input_tokens"], 8)
                self.assertEqual(result.usage["prompt_cache_miss_tokens"], 22)
                self.assertEqual(result.usage["reasoning_tokens"], 1)
                first, rewrite = self.requests
                self.assertEqual(first["tool_choice"], "auto")
                self.assertEqual(rewrite["tool_choice"], "none")
                self.assertEqual(rewrite["messages"][:-2], first["messages"])
                self.assertEqual(rewrite["messages"][-2], {"role": "assistant", "content": original})
                self.assertEqual(rewrite["messages"][-1]["role"], "user")
                self.assertIn(violation, rewrite["messages"][-1]["content"])
                _, saved = self.store.save_session_messages.call_args.args
                self.assertEqual(saved[:-1], rewrite["messages"])
                self.assertEqual(saved[-1], {"role": "assistant", "content": self.REPORT})

    def test_failed_and_empty_rewrites_keep_original(self):
        original = self.response("结论: 原回复")
        for extra, prompt_tokens in (
            ([], 0),
            ([TimeoutError("rewrite timed out")], 0),
            ([self.response("  \n", usage={"prompt_tokens": 5})], 5),
        ):
            with self.subTest(extra=extra):
                result = self.run_script([original, *extra])
                self.assertTrue(result.ok)
                self.assertEqual(result.output, "结论: 原回复")
                self.assertEqual(result.usage["format_retry"], 1)
                self.assertIs(result.usage["format_valid"], False)
                self.assertEqual(result.usage["prompt_tokens"], prompt_tokens)
                self.assertEqual(len(self.requests), 2)
                _, saved = self.store.save_session_messages.call_args.args
                self.assertEqual(saved[-1], {"role": "assistant", "content": "结论: 原回复"})

    def test_nonempty_invalid_rewrite_is_returned_without_second_retry(self):
        result = self.run_script([self.response("原回复"), self.response("仍缺字段")])
        self.assertEqual(result.output, "仍缺字段")
        self.assertEqual(result.usage["format_retry"], 1)
        self.assertIs(result.usage["format_valid"], False)
        self.assertEqual(len(self.requests), 2)

    def test_disabled_gate_or_short_deadline_skips_rewrite(self):
        for options in ({"env": {"DEEPSEEK_FORMAT_GATE": "0"}}, {"timeout_seconds": 5}):
            with self.subTest(options=options):
                result = self.run_script([self.response("原回复")], **options)
                self.assertEqual(result.output, "原回复")
                self.assertEqual(result.usage["format_retry"], 0)
                self.assertIs(result.usage["format_valid"], False)
                self.assertEqual(len(self.requests), 1)

    def test_blind_judge_keeps_its_json_output_contract(self):
        from dispatcher.benchmark import _build_blind_judge_prompt

        prompt = _build_blind_judge_prompt(
            "Review", "benchmark", ["quality"],
            [{"blind_label": "Candidate A", "output": "sample A"},
             {"blind_label": "Candidate B", "output": "sample B"}],
        )
        verdict = '{"winner":"Candidate A","evaluations":[]}'
        result = self.run_script([self.response(verdict)], prompt=prompt)
        self.assertEqual(result.output, verdict)
        self.assertEqual(result.usage["format_retry"], 0)
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn(deepseek_worker.WORKER_REPORT_FORMAT_RULE, self.requests[0]["messages"][0]["content"])


class UnifiedReportFormatTests(unittest.TestCase):
    REQUIRED_FIELDS = ("结论:", "状态:", "做了什么:", "改动文件:", "验收证据:", "遗留问题:", "待裁决:")

    def test_deepseek_system_prompt_and_worker_skill_enforce_report_format(self):
        repo_root = Path(__file__).resolve().parent.parent
        agents_md = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
        worker_skill = (repo_root / "skill" / "meeting-room-worker" / "SKILL.md").read_text(encoding="utf-8")
        claude_md = (repo_root / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("AGENTS.md", claude_md)
        canonical_template = agents_md.split("```text\n", 1)[1].split("\n```", 1)[0]
        self.assertIn(canonical_template, worker_skill)
        self.assertIn(canonical_template, deepseek_worker.WORKER_REPORT_FORMAT_RULE)
        for field in self.REQUIRED_FIELDS:
            self.assertIn(field, deepseek_worker.WORKER_REPORT_FORMAT_RULE)
            self.assertIn(field, worker_skill)

        captured_messages: list[dict] = []

        def fake_completion(_base_url, _api_key, payload, **_kwargs):
            captured_messages.extend(payload["messages"])
            return {
                "choices": [{"message": {"role": "assistant", "content": "结论: ok"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }

        with tempfile.TemporaryDirectory() as tmp:
            store = mock.MagicMock()
            store.load_session_messages.return_value = None
            with (
                mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-1234567890"}),
                mock.patch.object(deepseek_worker, "_chat_completion", side_effect=fake_completion),
            ):
                res = deepseek_worker.run_deepseek_task(
                    prompt="test prompt",
                    working_dir=Path(tmp),
                    store=store,
                    cancel_event=threading.Event(),
                    sandbox_mode="read-only",
                )
        self.assertTrue(res.ok)
        self.assertTrue(captured_messages and captured_messages[0]["role"] == "system")
        for field in self.REQUIRED_FIELDS:
            self.assertIn(field, captured_messages[0]["content"])


if __name__ == "__main__":
    unittest.main()
