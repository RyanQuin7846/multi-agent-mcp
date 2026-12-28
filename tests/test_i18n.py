"""Locale behavior across dispatch, benchmark, and monitor boundaries."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server
from dispatcher.benchmark import BenchmarkManager
from dispatcher.i18n import get_locale, get_report_locale, normalize_locale
from dispatcher.manager import DispatchManager
from dispatcher.report_format import REPORT_FORMAT, get_report_format, revision_reminder
from dispatcher.report_parse import parse_ac_gate, parse_report
from dispatcher.workers.base import WorkerResult


class LocaleTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in ("MULTI_AGENT_LOCALE", "MULTI_AGENT_REPORT_LOCALE"):
            os.environ.pop(key, None)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_normalization_and_priority(self):
        for tag in ("en", "en-US", "ZH", "zh-CN", "zh-Hans", "zh-TW", "ja", "JA-jp"):
            self.assertEqual(normalize_locale(tag), tag[:2].lower())
        for tag in (None, "", " ", "fr", "japanese", "en-"):
            self.assertIsNone(normalize_locale(tag))
        self.assertEqual((get_locale(), get_report_locale()), ("en", "zh"))
        self.assertEqual(get_report_format(), REPORT_FORMAT)
        os.environ.update(MULTI_AGENT_LOCALE="bad", MULTI_AGENT_REPORT_LOCALE="bad")
        self.assertEqual((get_locale(), get_report_locale()), ("en", "zh"))
        os.environ["MULTI_AGENT_LOCALE"] = "en-US"
        self.assertEqual(get_report_locale(), "en")
        os.environ["MULTI_AGENT_REPORT_LOCALE"] = "ja-JP"
        self.assertEqual((get_locale(), get_report_locale()), ("en", "ja"))

    def test_report_round_trip(self):
        for locale, headers in {
            "zh": "结论|状态|做了什么|改动文件|验收证据|遗留问题|待裁决",
            "ja": "結論|状態|実施内容|変更ファイル|検証結果|残課題|要判断",
            "en": "Conclusion|Status|Changes|Files|Verification|Open issues|Pending",
        }.items():
            with self.subTest(locale=locale):
                template = get_report_format(locale)
                lines = template.splitlines()
                self.assertLessEqual(len(lines), 25)
                self.assertEqual([line.split(":")[0] for line in lines[1:] if not line.startswith(" ")],
                                 headers.split("|"))
                report = parse_report(template)
                self.assertTrue(report["conform"])
                self.assertEqual(report["status"], "✅")
                self.assertEqual(report["pending"], lines[-1].split(": ", 1)[1])
                reminder = revision_reminder(locale)
                self.assertEqual(len(reminder.splitlines()), 1)
                self.assertIn(headers.split("|")[0] + ":", reminder)
                self.assertIn("[AC-n]", reminder)

    def test_gate_and_sanitized_hints(self):
        for marker in ("未执行", "Not run", "未実行", "UNEXECUTED"):
            self.assertEqual(parse_ac_gate(f"[AC-1] {marker}", ["check"])["unexecuted"], [1])
        view = DispatchManager._format_task_view({
            "status": "completed", "output": "", "acceptance": ["已验证 VERIFIED 検証済み"]
        })
        self.assertIn("[AC-1] … … …", view["hint"])

    @patch("dispatcher.manager._git_status_files", return_value=[])
    def test_dispatch_locks_locale(self, _git):
        manager = DispatchManager(self.root / "state")
        result = WorkerResult(ok=True, output="done", session_id="session")
        os.environ["MULTI_AGENT_REPORT_LOCALE"] = "ja-JP"
        with patch("dispatcher.manager.run_claude_task", return_value=result) as worker:
            task = manager.dispatch_task("claude", "Review", str(self.root), wait_seconds=10)
            self.assertEqual(manager.store.get_task(task["task_id"])["report_locale"], "ja")
            self.assertTrue(worker.call_args.kwargs["prompt"].endswith(get_report_format("ja")))
            os.environ["MULTI_AGENT_REPORT_LOCALE"] = "en"
            manager.revise_task(task["task_id"], "Retry", wait_seconds=10)
            self.assertTrue(worker.call_args.kwargs["prompt"].endswith(revision_reminder("ja")))

    @patch("dispatcher.benchmark.is_worker_enabled", return_value=True)
    def test_benchmark_children(self, _enabled):
        for locale, candidate, judge, language in (
            ("en", "Blind candidate", "Blind judge", "English"),
            ("zh", "盲测候选", "盲测评委", "Simplified Chinese"),
            ("ja", "ブラインドテスト候補", "ブラインドテスト審査員", "Japanese"),
        ):
            os.environ["MULTI_AGENT_REPORT_LOCALE"] = locale
            dispatcher = Mock()
            dispatcher.dispatch_task.side_effect = [{"task_id": name} for name in ("a", "b", "j")]
            dispatcher.check_task.return_value = {"status": "completed", "output": "answer"}
            bench = BenchmarkManager(self.root, dispatcher)
            result = bench.start_benchmark(
                prompt="Compare", working_dir=str(self.root), title="Test",
                candidates=[{"worker": "claude"}, {"worker": "codex"}],
                confirm_critical_quota=True, wait_seconds=10,
            )
            a, b, j = [call.kwargs for call in dispatcher.dispatch_task.call_args_list]
            for child in (a, b, j):
                self.assertEqual(child["benchmark_id"], result["benchmark_id"])
            self.assertIn(f"[{candidate} 1]", a["task_label"])
            self.assertIn(f"[{candidate} 2]", b["task_label"])
            self.assertIn(f"[{judge}]", j["task_label"])
            self.assertIn(f"in concise {language}.", j["prompt"])

    def test_monitor_snapshot(self):
        os.environ.update(MULTI_AGENT_LOCALE="zh-TW", MULTI_AGENT_REPORT_LOCALE="ja")
        with patch.object(server.QuotaService, "get_cached_quotas", return_value={}):
            srv = server.build_server(state_dir=self.root, compact_mode=False)
            response = srv.handle_message({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "monitor_snapshot", "arguments": {}},
            })
        snap = response["result"]["structuredContent"]
        self.assertEqual((snap["locale"], snap["report_locale"]), ("zh", "ja"))

    def test_monitor_selection(self):
        script = """
import {selectLocale, saveLocale, t} from './ui/src/i18n/index.ts';
import assert from 'node:assert/strict';
Object.defineProperty(globalThis, 'navigator', { value: { language: 'ja-JP' } });
const storage = new Map();
Object.defineProperty(globalThis, 'localStorage', { value: {
  getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)
}});
assert.equal(selectLocale(), 'ja');
assert.equal(t('Tasks'), 'タスク');
assert.equal(selectLocale('zh-CN'), 'zh');
assert.equal(t('Tasks'), '任务');
storage.set('monitor.locale', 'en-US');
assert.equal(selectLocale('zh'), 'en');
saveLocale('ja');
assert.equal(storage.get('monitor.locale'), 'ja');
assert.equal(selectLocale('en'), 'ja');
assert.equal(t('{time} ago', { time: '5s' }), '5s前');
"""
        subprocess.run(["node", "--experimental-strip-types", "--input-type=module"],
                       input=script, encoding="utf-8", check=True, cwd=Path(__file__).resolve().parents[1])
