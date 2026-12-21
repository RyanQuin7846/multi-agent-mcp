"""Batch 2 P1 tests: DeepSeek read cap / dedup / folding, interface clamps, benchmark usage + critical-quota guard."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server as server_mod  # noqa: E402
from dispatcher import quota as quota_mod  # noqa: E402
from dispatcher.benchmark import BenchmarkManager  # noqa: E402
from dispatcher.manager import (  # noqa: E402
    DispatchManager,
    MAX_TASK_IDS,
    clamp_limit,
    clamp_max_output_chars,
)
from dispatcher.store import TaskStore  # noqa: E402
from dispatcher.workers import deepseek_worker as dw  # noqa: E402


def _exec(td: Path, name: str, args: dict, cache: dict, call_id: str = "c1", mode: str = "full-access") -> str:
    return dw._execute_tool(name, args, td, mode, set(), read_cache=cache, call_id=call_id)


class TestReadFileCap(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.td = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_default_constant(self) -> None:
        self.assertEqual(dw.DEFAULT_READ_FILE_MAX_CHARS, 14000)

    def test_small_read_untouched(self) -> None:
        (self.td / "a.txt").write_text("x\ny\n", encoding="utf-8")
        out = _exec(self.td, "read_file", {"path": "a.txt"}, {})
        self.assertIn("1: x", out)
        self.assertNotIn("capped", out)

    def test_truncates_at_line_boundary_with_pagination_hint(self) -> None:
        (self.td / "big.txt").write_text("\n".join(f"line{i:04d} " + "z" * 90 for i in range(1, 301)), encoding="utf-8")
        with mock.patch.dict("os.environ", {"DEEPSEEK_READ_FILE_MAX_CHARS": "2000"}):
            out = _exec(self.td, "read_file", {"path": "big.txt"}, {})
        self.assertLessEqual(len(out), 2000)  # strict: header + body + hint never exceed the cap
        self.assertIn("capped at 2000 chars", out)
        self.assertIn("search_text", out)
        body, _, _hint = out.partition("\n[Output capped")
        last_line = body.splitlines()[-1]
        self.assertTrue(last_line.endswith("z" * 90))  # whole line kept, not cut mid-line
        shown_last = int(last_line.split(":")[0])
        self.assertIn(f"start_line={shown_last + 1}", out)
        self.assertIn("end_line=300", out)

    def test_single_oversize_line_cut_at_char_boundary(self) -> None:
        (self.td / "one.txt").write_text("q" * 10000 + "\nsecond\n", encoding="utf-8")
        with mock.patch.dict("os.environ", {"DEEPSEEK_READ_FILE_MAX_CHARS": "1000"}):
            out = _exec(self.td, "read_file", {"path": "one.txt"}, {})
        self.assertLessEqual(len(out), 1000)
        self.assertIn("was cut at the cap", out)
        self.assertIn("search_text", out)
        # Must never tell the model to re-read the same start line (livelock); continues at the NEXT line instead.
        self.assertNotIn("start_line=1,", out)
        self.assertIn("start_line=2", out)

    def test_one_line_oversize_file_no_livelock(self) -> None:
        (self.td / "mono.txt").write_text("q" * 10000, encoding="utf-8")
        cache: dict = {}
        with mock.patch.dict("os.environ", {"DEEPSEEK_READ_FILE_MAX_CHARS": "1000"}):
            first = _exec(self.td, "read_file", {"path": "mono.txt"}, cache)
            second = _exec(self.td, "read_file", {"path": "mono.txt"}, cache, "c2")
        self.assertLessEqual(len(first), 1000)
        self.assertIn("was cut at the cap", first)
        self.assertNotIn("start_line=1", first)
        self.assertEqual(cache, {})  # partial reads are never cached
        self.assertEqual(first, second)  # repeat is the same real output, not a dedup notice
        self.assertNotIn("Already read", second)

    def test_strict_cap_across_caps(self) -> None:
        (self.td / "m.txt").write_text("\n".join("w" * n for n in (5, 400, 3000, 7, 90) * 40), encoding="utf-8")
        for cap in (500, 800, 1000, 5000):
            with mock.patch.dict("os.environ", {"DEEPSEEK_READ_FILE_MAX_CHARS": str(cap)}):
                out = _exec(self.td, "read_file", {"path": "m.txt", "end_line": 200}, {})
            self.assertLessEqual(len(out), cap, cap)

    def test_empty_file_and_start_past_end(self) -> None:
        (self.td / "empty.txt").write_text("", encoding="utf-8")
        (self.td / "short.txt").write_text("a\nb\n", encoding="utf-8")
        self.assertIn("empty", _exec(self.td, "read_file", {"path": "empty.txt"}, {}))
        out = _exec(self.td, "read_file", {"path": "short.txt", "start_line": 500, "end_line": 600}, {})
        self.assertIn("only 2 lines", out)
        self.assertNotRegex(out, r"lines \d+-\d+ of")

    def test_header_reports_total_for_small_file(self) -> None:
        (self.td / "short.txt").write_text("a\nb\n", encoding="utf-8")
        self.assertTrue(_exec(self.td, "read_file", {"path": "short.txt"}, {}).startswith("File: short.txt (lines 1-2 of 2)"))

    def test_huge_file_rejected_without_reading(self) -> None:
        (self.td / "huge.bin").write_text("x", encoding="utf-8")
        with mock.patch.object(dw, "READ_FILE_MAX_BYTES", 0):
            out = _exec(self.td, "read_file", {"path": "huge.bin"}, {})
        self.assertIn("too large", out)
        self.assertIn("search_text", out)

    def test_stops_streaming_after_end_line(self) -> None:
        (self.td / "many.txt").write_text("\n".join(f"r{i}" for i in range(1, 2001)), encoding="utf-8")
        out = _exec(self.td, "read_file", {"path": "many.txt", "start_line": 10, "end_line": 12}, {})
        self.assertIn("10: r10", out)
        self.assertIn("12: r12", out)
        self.assertNotIn("13: r13", out)

    def test_env_override_and_invalid_fallback(self) -> None:
        with mock.patch.dict("os.environ", {"DEEPSEEK_READ_FILE_MAX_CHARS": "3000"}):
            self.assertEqual(dw._read_file_max_chars(), 3000)
        with mock.patch.dict("os.environ", {"DEEPSEEK_READ_FILE_MAX_CHARS": "abc"}):
            self.assertEqual(dw._read_file_max_chars(), 14000)


class TestReadDedup(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.td = Path(self.tmp.name)
        (self.td / "f.py").write_text("a = 1\nb = 2\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_duplicate_returns_short_notice(self) -> None:
        cache: dict = {}
        first = _exec(self.td, "read_file", {"path": "f.py"}, cache)
        second = _exec(self.td, "read_file", {"path": "f.py"}, cache, call_id="c2")
        self.assertIn("a = 1", first)
        self.assertTrue(second.startswith("[Already read f.py lines 1-300 ("))
        self.assertIn(f"({len(first)} chars)", second)
        self.assertNotIn("a = 1", second)

    def test_default_range_normalized_same_as_explicit(self) -> None:
        cache: dict = {}
        _exec(self.td, "read_file", {"path": "f.py"}, cache)
        again = _exec(self.td, "read_file", {"path": "f.py", "start_line": 1, "end_line": 300}, cache, "c2")
        self.assertIn("Already read", again)

    def test_different_range_not_deduped(self) -> None:
        cache: dict = {}
        _exec(self.td, "read_file", {"path": "f.py", "start_line": 1, "end_line": 1}, cache)
        other = _exec(self.td, "read_file", {"path": "f.py", "start_line": 2, "end_line": 2}, cache, "c2")
        self.assertIn("2: b = 2", other)

    def test_edit_file_invalidates_only_that_path(self) -> None:
        (self.td / "g.py").write_text("g\n", encoding="utf-8")
        cache: dict = {}
        _exec(self.td, "read_file", {"path": "f.py"}, cache)
        _exec(self.td, "read_file", {"path": "g.py"}, cache, "c2")
        res = _exec(self.td, "edit_file", {"path": "f.py", "target": "a = 1", "replacement": "a = 9"}, cache, "c3")
        self.assertIn("Edited", res)
        self.assertIn("a = 9", _exec(self.td, "read_file", {"path": "f.py"}, cache, "c4"))
        self.assertIn("Already read", _exec(self.td, "read_file", {"path": "g.py"}, cache, "c5"))

    def test_write_file_invalidates(self) -> None:
        cache: dict = {}
        _exec(self.td, "read_file", {"path": "f.py"}, cache)
        _exec(self.td, "write_file", {"path": "f.py", "content": "new\n"}, cache, "c2")
        self.assertIn("1: new", _exec(self.td, "read_file", {"path": "f.py"}, cache, "c3"))

    def test_run_command_invalidates_everything(self) -> None:
        cache: dict = {}
        _exec(self.td, "read_file", {"path": "f.py"}, cache)
        self.assertTrue(cache)
        _exec(self.td, "run_command", {"command": "echo hi"}, cache, "c2")
        self.assertEqual(cache, {})
        self.assertIn("a = 1", _exec(self.td, "read_file", {"path": "f.py"}, cache, "c3"))


class TestReadCacheExpansion(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "data.txt"
        self.file.write_text("search needle", encoding="utf-8")
        self.cache = {}

    def test_search_normalizes_path_and_query_and_invalidates_on_edit(self):
        self.assertIn("data.txt:1:", _exec(self.root, "search_text", {"query": "NEEDLE"}, self.cache))
        with mock.patch.object(dw.os, "walk", side_effect=AssertionError("repeat must not scan")):
            result = _exec(self.root, "search_text", {"path": "./", "query": "needle"}, self.cache)
        self.assertIn("[Already ran search_text", result)
        self.assertIn("Edited", _exec(self.root, "edit_file", {
            "path": "data.txt", "target": "search needle", "replacement": "changed",
        }, self.cache))
        self.assertEqual(_exec(self.root, "search_text", {"query": "needle"}, self.cache), "No matches found.")

    def test_listing_normalizes_defaults_and_invalidates_on_write(self):
        self.assertEqual(_exec(self.root, "list_files", {}, self.cache), "data.txt")
        with mock.patch.object(dw.os, "walk", side_effect=AssertionError("repeat must not scan")):
            result = _exec(self.root, "list_files", {"max_entries": 200, "path": "."}, self.cache)
        self.assertIn("[Already ran list_files", result)
        _exec(self.root, "write_file", {"path": "new.txt", "content": "new"}, self.cache)
        self.assertEqual(_exec(self.root, "list_files", {}, self.cache), "data.txt\nnew.txt")

    def test_file_version_tracks_external_changes_and_replacement(self):
        args = {"path": "data.txt"}
        self.assertIn("search needle", _exec(self.root, "read_file", args, self.cache))
        self.assertIn("[Already read", _exec(self.root, "read_file", args, self.cache))
        original = self.file.stat()
        self.file.write_text("search update", encoding="utf-8")
        os.utime(self.file, ns=(original.st_atime_ns, original.st_mtime_ns + 1_000_000_000))
        self.assertIn("search update", _exec(self.root, "read_file", args, self.cache))
        version = self.file.stat()
        replacement = self.root / "replacement"
        replacement.write_text("search latest", encoding="utf-8")
        os.utime(replacement, ns=(version.st_atime_ns, version.st_mtime_ns))
        replacement.replace(self.file)
        self.assertIn("search latest", _exec(self.root, "read_file", args, self.cache))
        self.assertIn("[Already read", _exec(self.root, "read_file", args, self.cache))


class TestFolding(unittest.TestCase):
    @staticmethod
    def _convo(n_tools: int, size: int = 2000) -> list[dict[str, Any]]:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": "S" * 3000}, {"role": "user", "content": "U" * 3000}]
        for i in range(n_tools):
            msgs.append(
                {
                    "role": "assistant",
                    "content": "A" * 1000,
                    "tool_calls": [
                        {"id": f"id{i}", "type": "function",
                         "function": {"name": "read_file", "arguments": json.dumps({"path": f"f{i}.py"})}}
                    ],
                }
            )
            msgs.append(
                {"role": "tool", "tool_call_id": f"id{i}", "content": f"File: f{i}.py (lines 1-300 of 900)\n" + "x" * size}
            )
        return msgs

    def test_constants(self) -> None:
        self.assertEqual(dw.KEEP_RECENT_TOOL_MESSAGES, 6)

    def test_keeps_recent_six_and_folds_older(self) -> None:
        msgs = self._convo(10)
        before = [dict(m) for m in msgs]
        folded = dw._fold_old_tool_messages(msgs)
        self.assertEqual(folded, {"id0", "id1", "id2", "id3"})
        tools = [m for m in msgs if m["role"] == "tool"]
        self.assertEqual(len(tools), 10)  # nothing deleted
        for m in tools[:4]:
            self.assertTrue(m["content"].startswith("[folded read_file result: f"))
            self.assertIn("originally", m["content"])
            self.assertLess(len(m["content"]), 200)
        for m, old in zip(tools[4:], [b for b in before if b["role"] == "tool"][4:]):
            self.assertEqual(m["content"], old["content"])

    def test_pairing_and_other_roles_untouched(self) -> None:
        msgs = self._convo(9)
        before = json.loads(json.dumps(msgs))
        dw._fold_old_tool_messages(msgs)
        self.assertEqual(len(msgs), len(before))
        for new, old in zip(msgs, before):
            self.assertEqual(new["role"], old["role"])
            if new["role"] == "tool":
                self.assertEqual(new["tool_call_id"], old["tool_call_id"])
            else:
                self.assertEqual(new, old)
        call_ids = {c["id"] for m in msgs if m["role"] == "assistant" for c in m["tool_calls"]}
        self.assertEqual(call_ids, {m["tool_call_id"] for m in msgs if m["role"] == "tool"})

    def test_idempotent_and_deterministic(self) -> None:
        a, b = self._convo(10), self._convo(10)
        dw._fold_old_tool_messages(a)
        dw._fold_old_tool_messages(b)
        self.assertEqual(a, b)
        self.assertEqual(dw._fold_old_tool_messages(a), set())
        self.assertEqual(a, b)

    def test_missing_ids_do_not_crash_and_are_consistent(self) -> None:
        msgs = self._convo(8)
        for m in msgs:
            if m["role"] == "tool" and m["tool_call_id"] == "id0":
                m["tool_call_id"] = None
        folded = dw._fold_old_tool_messages(msgs)
        self.assertIn("", folded)  # None normalized to "" rather than the string "None"
        self.assertNotIn("None", folded)

    def test_cache_call_id_is_string(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "f.txt").write_text("a\n", encoding="utf-8")
            cache: dict = {}
            dw._execute_tool("read_file", {"path": "f.txt"}, Path(td), "read-only", set(), read_cache=cache, call_id=None)
            self.assertEqual([v["call_id"] for v in cache.values()], [""])

    def test_small_results_and_few_messages_not_folded(self) -> None:
        small = self._convo(10, size=100)
        self.assertEqual(dw._fold_old_tool_messages(small), set())
        self.assertEqual(dw._fold_old_tool_messages(self._convo(6)), set())

    def _run_scripted(self, calls: list[tuple[str, dict]]) -> tuple[list[list[dict]], Any]:
        """Run the real loop with scripted tool calls; returns deep-copied message snapshots per request."""
        snaps: list[list[dict]] = []
        script = list(calls)

        def fake_chat(base_url, api_key, payload, timeout_seconds=None, **_retry_options):  # noqa: ANN001
            snaps.append(json.loads(json.dumps(payload["messages"])))
            if script:
                name, args = script.pop(0)
                msg = {
                    "role": "assistant", "content": "",
                    "tool_calls": [{"id": f"call{len(snaps)}", "type": "function",
                                    "function": {"name": name, "arguments": json.dumps(args)}}],
                }
            else:
                msg = {"role": "assistant", "content": "done"}
            return {"choices": [{"message": msg}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}

        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "k"}), \
                mock.patch.object(dw, "_chat_completion", side_effect=fake_chat):
            (Path(td) / "a.py").write_text("\n".join(f"v{i} = {i}" for i in range(200)), encoding="utf-8")
            res = dw.run_deepseek_task(
                prompt="go", working_dir=Path(td), store=TaskStore(Path(td) / "st"),
                cancel_event=threading.Event(), model="deepseek-chat", max_steps=30,
            )
        return snaps, res

    @mock.patch.dict("os.environ", {
        "DEEPSEEK_FOLD_PROMPT_TOKENS": "0", "DEEPSEEK_FOLD_INTERVAL": "1", "DEEPSEEK_FORMAT_GATE": "0",
    })
    def test_reread_denied_while_recent_but_allowed_after_fold(self) -> None:
        # immediate duplicate -> notice
        snaps, res = self._run_scripted([("read_file", {"path": "a.py"}), ("read_file", {"path": "a.py"})])
        self.assertTrue(res.ok)
        last_tool = [m for m in snaps[-1] if m["role"] == "tool"][-1]
        self.assertTrue(last_tool["content"].startswith("[Already read a.py"))

        # first read ages out (6 more tool results) -> folded -> re-read returns real content
        script = [("read_file", {"path": "a.py"})] + [("list_files", {})] * 6 + [("read_file", {"path": "a.py"})]
        snaps, res = self._run_scripted(script)
        self.assertTrue(res.ok)
        tools = [m for m in snaps[-1] if m["role"] == "tool"]
        self.assertTrue(tools[0]["content"].startswith("[folded read_file result: a.py"))
        self.assertTrue(tools[-1]["content"].startswith("File: a.py"))

    @mock.patch.dict("os.environ", {
        "DEEPSEEK_FOLD_PROMPT_TOKENS": "0", "DEEPSEEK_FOLD_INTERVAL": "1", "DEEPSEEK_FORMAT_GATE": "0",
    })
    def test_search_reexecutes_after_original_result_is_folded(self):
        search = ("search_text", {"query": "="})
        script = [search, search] + [("list_files", {})] * 5 + [search]
        snapshots, result = self._run_scripted(script)
        self.assertTrue(result.ok)
        tools = [message["content"] for message in snapshots[-1] if message["role"] == "tool"]
        self.assertTrue(tools[0].startswith("[folded search_text result:"))
        self.assertTrue(tools[1].startswith("[Already ran search_text"))
        self.assertTrue(tools[-1].startswith("a.py:1: v0 = 0"))


class TestRepeatCircuitBreaker(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = TaskStore(self.root / ".state")

    def reply(self, content, *calls):
        return {
            "choices": [{"message": {
                "content": content,
                "tool_calls": [
                    {"id": str(i), "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                    for i, (name, args) in enumerate(calls)
                ],
            }}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
        }

    def run_script(self, replies, execute):
        requests = []

        def respond(_url, _key, payload, **options):
            requests.append((json.loads(json.dumps(payload)), options))
            return next(replies)

        with (
            mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-only", "DEEPSEEK_FORMAT_GATE": "1"}),
            mock.patch.object(dw, "_chat_completion", side_effect=respond),
            mock.patch.object(dw, "_execute_tool", side_effect=execute) as tool,
        ):
            result = dw.run_deepseek_task(
                "test", self.root, self.store, threading.Event(), max_steps=10, sandbox_mode="full-access",
            )
        return result, requests, tool

    def test_same_failure_blocks_third_call_and_preserves_work_and_usage(self):
        write = ("write_file", {"path": "output", "content": "done"})
        edit = ("edit_file", {"path": "output", "target": "missing", "replacement": "new"})
        reordered_edit = (edit[0], dict(reversed(list(edit[1].items()))))
        result, requests, tool = self.run_script(iter([
            self.reply("Partial result", write, edit),
            self.reply("", reordered_edit),
            self.reply("", edit, ("write_file", {"path": "unexpected", "content": "other"})),
            self.reply("", write),  # Even a tool request returned during wrap-up is ignored.
        ]), dw._execute_tool)
        self.assertEqual([call.args[0] for call in tool.call_args_list], ["write_file", "edit_file", "edit_file"])
        self.assertIn("[NO-PROGRESS]", requests[2][0]["messages"][-1]["content"])
        self.assertEqual([payload["tool_choice"] for payload, _ in requests], ["auto", "auto", "auto", "none"])
        self.assertEqual(requests[-1][1]["max_retries"], 0)
        self.assertTrue(result.ok)
        self.assertEqual(result.output, "Partial result")
        self.assertEqual(result.files_touched, ["output"])
        self.assertFalse((self.root / "unexpected").exists())
        self.assertEqual(result.usage["total_tokens"], 48)
        self.assertEqual(result.usage["repeat_nudges"], 1)
        self.assertEqual(result.usage["repeat_blocked"], 1)
        self.assertTrue(result.usage["tool_loop_stopped"])
        self.assertEqual(result.usage["format_retry"], 0)
        messages = self.store.load_session_messages(result.session_id)
        self.assertEqual(messages[-1]["role"], "user")
        self.assertIn("[NO-PROGRESS]", messages[-1]["content"])

    def test_stable_output_blocks_fifth_call_with_one_text_wrapup(self):
        search = ("search_text", {"pattern": "needle"})
        result, requests, tool = self.run_script(
            iter([self.reply("", search)] * 5 + [self.reply("Stopped with partial results")]),
            lambda *_args, **_kwargs: "stable result",
        )
        self.assertEqual(tool.call_count, 4)
        self.assertEqual(result.output, "Stopped with partial results")
        self.assertEqual(result.usage["repeat_nudges"], 1)
        self.assertEqual(result.usage["repeat_blocked"], 1)
        self.assertEqual([payload["tool_choice"] for payload, _ in requests].count("none"), 1)

    def test_different_arguments_and_successful_polling_keep_running(self):
        edits = [
            self.reply("", ("edit_file", {"path": "data", "target": str(i), "replacement": "new"}))
            for i in range(3)
        ]
        polls = [self.reply("", ("run_command", {"command": "poll"}))] * 5

        def execute(name, *_args, **_kwargs):
            return "Exit code: 0\nwaiting" if name == "run_command" else "Error: target snippet not found in data."

        result, requests, tool = self.run_script(iter(edits + polls + [self.reply("done"), self.reply("done")]), execute)
        self.assertEqual(tool.call_count, 8)
        self.assertFalse(result.usage["tool_loop_stopped"])
        self.assertEqual(result.usage["repeat_blocked"], 0)
        self.assertEqual(result.usage["repeat_nudges"], 0)
        self.assertEqual(result.output, "done")


class TestClamps(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_clamp_max_output_chars(self) -> None:
        self.assertEqual(clamp_max_output_chars(0), 1200)  # 0 must not disable truncation
        self.assertEqual(clamp_max_output_chars(-5), 1200)
        self.assertEqual(clamp_max_output_chars(None), 1200)
        self.assertEqual(clamp_max_output_chars("abc"), 1200)
        self.assertEqual(clamp_max_output_chars(True), 1200)
        self.assertEqual(clamp_max_output_chars(10**9), 20000)
        self.assertEqual(clamp_max_output_chars(500), 500)
        self.assertEqual(clamp_max_output_chars(0, default=2500), 2500)

    def test_clamp_limit(self) -> None:
        self.assertEqual(clamp_limit(None), 20)
        self.assertEqual(clamp_limit(0), 20)
        self.assertEqual(clamp_limit(-1), 20)
        self.assertEqual(clamp_limit(10**6), 100)
        self.assertEqual(clamp_limit(7), 7)
        self.assertEqual(clamp_limit("x", 15), 15)

    def test_manager_check_task_clamps_output_and_limit(self) -> None:
        mgr = DispatchManager(self.state)
        for i in range(3):
            mgr.store.create_task(f"claude_t{i}", {"worker": "claude", "label": "x", "status": "completed",
                                                   "output": "o" * 30000, "rounds": 1})
        zero = mgr.check_task(task_id="claude_t0", max_output_chars=0)
        self.assertTrue(zero["output_truncated"])
        self.assertLess(len(zero["output"]), 1500)
        huge = mgr.check_task(task_id="claude_t0", max_output_chars=10**9)
        self.assertTrue(huge["output_truncated"])
        self.assertLess(len(huge["output"]), 20500)
        self.assertEqual(mgr.check_task(limit=0)["count"], 3)
        self.assertEqual(mgr.check_task(limit=10**6)["count"], 3)

    def test_manager_task_ids_limit(self) -> None:
        mgr = DispatchManager(self.state)
        ok = mgr.check_task(task_ids=[f"nope{i}" for i in range(MAX_TASK_IDS)])
        self.assertEqual(len(ok["tasks"]), MAX_TASK_IDS)
        with self.assertRaises(ValueError) as ctx:
            mgr.check_task(task_ids=[f"nope{i}" for i in range(MAX_TASK_IDS + 1)])
        self.assertIn(str(MAX_TASK_IDS), str(ctx.exception))

    def test_server_check_task_clamps(self) -> None:
        TaskStore(self.state).create_task(
            "claude_big", {"worker": "claude", "label": "b", "status": "completed", "output": "y" * 30000, "rounds": 1}
        )
        srv = server_mod.build_server(state_dir=self.state, compact_mode=False)

        def call(args: dict) -> dict:
            resp = srv.handle_message(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "check_task", "arguments": args}}
            )
            return resp["result"]

        sc = call({"task_id": "claude_big", "max_output_chars": 0})["structuredContent"]
        self.assertTrue(sc.get("output_truncated"))
        self.assertLess(len(sc["output"]), 1500)
        sc = call({"task_id": "claude_big", "max_output_chars": 10**9})["structuredContent"]
        self.assertLess(len(sc["output"]), 20500)
        self.assertEqual(call({"limit": 10**6})["structuredContent"]["count"], 1)
        res = call({"task_ids": [f"n{i}" for i in range(MAX_TASK_IDS + 1)]})
        self.assertTrue(res.get("isError"))


# ---------------------------------------------------------------- benchmark


def _claude_quota(five_hour: float, weekly: float = 90.0) -> dict:
    return {
        "status": "ok",
        "five_hour": {"remaining_percent": five_hour, "resets_at": "2099-12-11T12:00:00Z"},
        "weekly": {"remaining_percent": weekly, "resets_at": "2099-12-17T00:00:00Z"},
    }


def _svc(quotas: dict) -> quota_mod.QuotaService:
    svc = quota_mod.QuotaService(ttl_seconds=600, min_force_interval=15)
    svc._cache = quotas
    svc._last_fetch = 1e18
    return svc


class _BenchDispatcher:
    """Candidates finish immediately; judge scores the first blind label highest. Reports compact usage."""

    def __init__(self, quota_service: Any = None) -> None:
        self.quota_service = quota_service
        self.lock = threading.Lock()
        self.dispatched: list[dict[str, Any]] = []
        self.prompts: dict[str, str] = {}

    def dispatch_task(self, **kwargs: Any) -> dict[str, Any]:
        with self.lock:
            tid = f"task_{len(self.dispatched)}"
            self.dispatched.append({"task_id": tid, **kwargs})
            self.prompts[tid] = kwargs.get("prompt", "")
        return {"task_id": tid, "status": "running"}

    def check_task(self, task_id: str, wait_seconds: int = 0, full_output: bool = False) -> dict[str, Any]:
        prompt = self.prompts[task_id]
        labels = re.findall(r"^=== (Candidate [A-Z]) ===$", prompt, flags=re.MULTILINE)
        if labels:  # judge
            rubric = re.findall(r"^\s+- (.+?) \(0-10", prompt, flags=re.MULTILINE)
            evals = [
                {"candidate": lb, "overall_score": 9.0 - 3 * i, "dimension_scores": {r: 9.0 - 3 * i for r in rubric},
                 "strengths": ["s"], "weaknesses": ["w"]}
                for i, lb in enumerate(labels)
            ]
            out = json.dumps({"winner": labels[0], "summary": "ok", "evaluations": evals}, ensure_ascii=False)
            usage = {"input_tokens": 700, "output_tokens": 70, "cost_usd": 0.07}
        else:
            out = f"answer from {task_id}"
            usage = {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 40, "cost_usd": 0.01}
        return {"task_id": task_id, "status": "completed", "output": out, "elapsed_seconds": 1.5, "usage": usage}

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        return {"task_id": task_id, "cancelled": False}


class TestBenchmarkUsageAndQuota(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.ws = self.base / "ws"
        self.ws.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _start(self, disp: _BenchDispatcher, candidates=None, **kw: Any) -> tuple[BenchmarkManager, dict]:
        mgr = BenchmarkManager(self.base / "state", dispatch_manager=disp)  # type: ignore[arg-type]
        view = mgr.start_benchmark(
            prompt="compare", working_dir=str(self.ws), rubric=["准确"],
            candidates=candidates or [{"worker": "claude"}, {"worker": "codex"}],
            wait_seconds=0, timeout_seconds=60, **kw,
        )
        return mgr, view

    def _wait(self, mgr: BenchmarkManager, bid: str) -> dict[str, Any]:
        end = time.time() + 20
        rec: dict[str, Any] = {}
        while time.time() < end:
            rec = mgr.store.get(bid) or {}
            if rec.get("status") not in ("running", "judging"):
                break
            time.sleep(0.02)
        return rec

    def test_write_mode_rejects_shared_candidate_directory(self) -> None:
        disp = _BenchDispatcher()
        candidates = [{"worker": "claude"}, {"worker": "codex", "working_dir": "."}]
        for mode in ("workspace-write", "full-access"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "read-only.*separate worktree"):
                self._start(disp, candidates, sandbox_mode=mode)
        self.assertEqual(disp.dispatched, [])

    def test_read_only_allows_shared_candidate_directory(self) -> None:
        disp = _BenchDispatcher()
        mgr, view = self._start(disp, sandbox_mode="read-only")
        rec = self._wait(mgr, view["benchmark_id"])
        self.assertEqual(rec["status"], "completed", rec.get("error"))
        self.assertEqual([d["working_dir"] for d in disp.dispatched[:2]], [str(self.ws.resolve())] * 2)
        self.assertEqual([d["sandbox_mode"] for d in disp.dispatched[:2]], ["read-only"] * 2)

    def test_rejects_candidate_directories_outside_benchmark_root(self) -> None:
        disp = _BenchDispatcher()
        outside = self.base / "outside"
        outside.mkdir()
        for raw_dir in ("../outside", str(outside.resolve())):
            candidates = [{"worker": "claude"}, {"worker": "codex", "working_dir": raw_dir}]
            with self.subTest(raw_dir=raw_dir), self.assertRaisesRegex(ValueError, "within the benchmark working_dir"):
                self._start(disp, candidates, sandbox_mode="read-only")
        self.assertEqual(disp.dispatched, [])

    def test_write_mode_rejects_nested_candidate_directories(self) -> None:
        disp = _BenchDispatcher()
        (self.ws / "parent" / "child").mkdir(parents=True)
        candidates = [
            {"worker": "claude", "working_dir": "parent"},
            {"worker": "codex", "working_dir": "parent/child"},
        ]
        for order in (candidates, candidates[::-1]):
            with self.subTest(order=order), self.assertRaisesRegex(ValueError, "directories overlap"):
                self._start(disp, order, sandbox_mode="workspace-write")
        self.assertEqual(disp.dispatched, [])

    def test_write_mode_dispatches_independent_candidate_directories(self) -> None:
        disp = _BenchDispatcher()
        first, second = self.ws / "first", self.ws / "second"
        first.mkdir()
        second.mkdir()
        mgr, view = self._start(disp, [
            {"worker": "claude", "working_dir": str(first)},
            {"worker": "codex", "working_dir": "second"},
        ], sandbox_mode="workspace-write")
        rec = self._wait(mgr, view["benchmark_id"])
        self.assertEqual(rec["status"], "completed", rec.get("error"))
        self.assertEqual([d["working_dir"] for d in disp.dispatched[:2]], [str(first.resolve()), str(second.resolve())])
        self.assertEqual([d["sandbox_mode"] for d in disp.dispatched[:2]], ["workspace-write"] * 2)
        self.assertEqual(disp.dispatched[2]["working_dir"], str(self.ws.resolve()))
        self.assertEqual(disp.dispatched[2]["sandbox_mode"], "read-only")

    def test_usage_in_reveal_check_and_export_plus_judge_record(self) -> None:
        mgr, view = self._start(_BenchDispatcher())
        rec = self._wait(mgr, view["benchmark_id"])
        self.assertEqual(rec["status"], "completed", rec.get("error"))

        checked = mgr.check_benchmark(benchmark_id=view["benchmark_id"])
        for res in checked["results"]:
            self.assertEqual(res["usage"]["input_tokens"], 100)
            self.assertEqual(res["usage"]["cost_usd"], 0.01)
            self.assertEqual(res["elapsed_seconds"], 1.5)
        for cand in checked["candidates"]:
            self.assertEqual(cand["usage"]["output_tokens"], 10)
            self.assertEqual(cand["usage"]["cache_read_tokens"], 40)  # compact fields preserved
            self.assertEqual(cand["elapsed_seconds"], 1.5)

        judge = rec["judge"]
        self.assertEqual(judge["judge_task_id"], judge["task_id"])
        self.assertEqual(judge["usage"]["input_tokens"], 700)
        self.assertEqual(judge["cost_usd"], 0.07)
        self.assertEqual(checked["judge"]["usage"]["output_tokens"], 70)

        exported = mgr.export_benchmark(view["benchmark_id"])
        self.assertEqual(exported["total_usage"]["input_tokens"], 100 * 2 + 700)
        self.assertEqual(exported["total_usage"]["output_tokens"], 10 * 2 + 70)
        self.assertAlmostEqual(exported["total_usage"]["cost_usd"], 0.09, places=4)
        self.assertTrue(all("usage" in r and "elapsed_seconds" in r for r in exported["results"]))
        with self.assertRaises(KeyError):
            mgr.export_benchmark("bench_missing")

    def test_critical_quota_blocks_unless_confirmed(self) -> None:
        svc = _svc({"claude": _claude_quota(5.0), "codex": _claude_quota(90.0), "deepseek": _claude_quota(90.0)})
        disp = _BenchDispatcher(quota_service=svc)
        mgr = BenchmarkManager(self.base / "state", dispatch_manager=disp)  # type: ignore[arg-type]
        kwargs: dict[str, Any] = dict(
            prompt="compare", working_dir=str(self.ws), rubric=["准确"],
            candidates=[{"worker": "claude"}, {"worker": "codex"}], wait_seconds=0, timeout_seconds=60,
        )
        with self.assertRaises(ValueError) as ctx:
            mgr.start_benchmark(**kwargs)
        self.assertIn("CRITICAL", str(ctx.exception))
        self.assertIn("claude", str(ctx.exception))
        self.assertIn("confirm_critical_quota", str(ctx.exception))
        self.assertEqual(disp.dispatched, [])  # nothing launched, no record created
        self.assertEqual(mgr.store.list_recent(), [])

        view = mgr.start_benchmark(**kwargs, confirm_critical_quota=True)
        rec = self._wait(mgr, view["benchmark_id"])
        self.assertEqual(rec["status"], "completed", rec.get("error"))
        self.assertTrue(all(d.get("auto_downgrade") is False for d in disp.dispatched))

    def test_critical_judge_worker_also_blocks(self) -> None:
        svc = _svc({"claude": _claude_quota(90.0), "codex": _claude_quota(90.0), "deepseek": _claude_quota(90.0)})
        svc._cache["deepseek"] = _claude_quota(3.0)
        disp = _BenchDispatcher(quota_service=svc)
        mgr = BenchmarkManager(self.base / "state", dispatch_manager=disp)  # type: ignore[arg-type]
        with self.assertRaises(ValueError) as ctx:
            mgr.start_benchmark(
                prompt="p", working_dir=str(self.ws), judge_worker="deepseek",
                candidates=[{"worker": "claude"}, {"worker": "codex"}], wait_seconds=0,
            )
        self.assertIn("deepseek", str(ctx.exception))
        self.assertEqual(disp.dispatched, [])

    def test_format_view_clamps_candidate_output_unless_full(self) -> None:
        rec = {"status": "completed", "candidates": [{"worker": "claude", "profile": "claude", "output": "o" * 9000}]}
        clipped = BenchmarkManager.format_view(rec)["candidates"][0]
        self.assertTrue(clipped["output_truncated"])
        self.assertLess(len(clipped["output"]), 4300)
        full = BenchmarkManager.format_view(rec, full_output=True)["candidates"][0]
        self.assertEqual(len(full["output"]), 9000)
        self.assertNotIn("output_truncated", full)
        short = BenchmarkManager.format_view(
            {"candidates": [{"worker": "claude", "output": "tiny"}]}
        )["candidates"][0]
        self.assertEqual(short["output"], "tiny")

    def test_warning_level_does_not_block(self) -> None:
        svc = _svc({"claude": _claude_quota(15.0), "codex": _claude_quota(90.0), "deepseek": _claude_quota(90.0)})
        mgr, view = self._start(_BenchDispatcher(quota_service=svc), judge_worker="codex")
        self.assertEqual(self._wait(mgr, view["benchmark_id"])["status"], "completed")

    def test_server_schema_exposes_confirm_flag_and_candidate_working_dir(self) -> None:
        srv = server_mod.build_server(state_dir=self.base / "srv", compact_mode=False)
        tools = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        schema = next(t for t in tools if t["name"] == "blind_benchmark")["inputSchema"]
        self.assertEqual(schema["properties"]["confirm_critical_quota"]["type"], "boolean")
        candidate_schema = schema["properties"]["candidates"]["items"]
        self.assertEqual(candidate_schema["properties"]["working_dir"]["type"], "string")
        self.assertNotIn("working_dir", candidate_schema["required"])


if __name__ == "__main__":
    unittest.main()
