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
from unittest import mock

from dispatcher import mcp_protocol, worktree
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
                    with mock.patch.object(os, "replace", wraps=os.replace) as replace:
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
                with mock.patch.object(os, "replace") as replace:
                    self.assertIn("error", self.edit("old", replacement).lower())
                replace.assert_not_called()
                self.assertEqual(self.path.read_bytes(), data)
                self.assertFalse(self.touched)

    def test_failed_replace_leaves_original_and_removes_temp(self):
        self.path.write_bytes(b"old\r\n")
        with mock.patch.object(os, "replace", side_effect=OSError("locked")):
            self.assertIn("locked", self.edit("old", "new"))
        self.assertEqual(self.path.read_bytes(), b"old\r\n")
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertFalse(self.touched)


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
