"""Tests for canonical MMDD｜类型｜主题 task title formatting across all three workers."""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from dispatcher import manager as manager_mod
from dispatcher.benchmark import BenchmarkManager
from dispatcher.manager import DispatchManager
from dispatcher.naming import (
    MAX_CJK_TOPIC_LEN,
    MAX_MIXED_TOPIC_LEN,
    MIN_TOPIC_LEN,
    TITLE_SEPARATOR,
    VALID_TASK_TYPES,
    extract_topic,
    format_dispatch_mmdd,
    format_task_label,
    infer_task_type,
    sanitize_topic,
)
from dispatcher.workers.base import WorkerResult


CANONICAL_TITLE_RE = re.compile(
    r"^\d{4}｜(?:功能|设计|修复|优化|发布|探索|文档|研究)｜[^｜|\r\n]+$"
)


class NamingUnitTests(unittest.TestCase):
    def test_mmdd_respects_user_timezone_env_and_epoch_zero(self) -> None:
        # 2026-01-05 16:30:00 UTC -> 2026-01-06 01:30:00 in Asia/Tokyo (+09:00),
        # 2026-01-05 11:30:00 in UTC-05:00.
        ts = datetime(2026, 1, 5, 16, 30, 0, tzinfo=timezone.utc).timestamp()
        tokyo = timezone(timedelta(hours=9))
        new_york = timezone(timedelta(hours=-5))
        self.assertEqual(format_dispatch_mmdd(ts, tz=tokyo), "0106")
        self.assertEqual(format_dispatch_mmdd(ts, tz=new_york), "0105")

        # Unix epoch 0 must NOT fall back to current time
        self.assertEqual(format_dispatch_mmdd(0, tz=timezone.utc), "0101")

        # MULTI_AGENT_TZ env override (when tzdata / ZoneInfo is available)
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo("Asia/Tokyo")
            has_tzdata = True
        except Exception:
            has_tzdata = False
        if has_tzdata:
            with mock.patch.dict(os.environ, {"MULTI_AGENT_TZ": "Asia/Tokyo"}, clear=False):
                self.assertEqual(format_dispatch_mmdd(ts), "0106")

    def test_type_priority_and_cjk_adjacent_english_keywords(self) -> None:
        # 修复 > 发布 > 功能 > 优化 > 设计 > 文档 > 研究 > 探索
        self.assertEqual(infer_task_type("新增功能并修复崩溃然后发布文档"), "修复")
        self.assertEqual(infer_task_type("构建发布新功能并优化性能"), "发布")
        self.assertEqual(infer_task_type("新增接口并优化架构设计文档"), "功能")
        self.assertEqual(infer_task_type("重构优化提示词并更新文档"), "优化")
        self.assertEqual(infer_task_type("接口架构设计方案并撰写文档"), "设计")
        self.assertEqual(infer_task_type("更新说明文档并做竞品研究"), "文档")
        self.assertEqual(infer_task_type("红队审计与可行性探索"), "研究")
        self.assertEqual(infer_task_type("技术路线探索调研"), "探索")

        # CJK-adjacent English keywords must match, while substring inside ASCII word must not
        self.assertEqual(infer_task_type("请fix登录超时", sandbox_mode="read-only"), "修复")
        self.assertEqual(infer_task_type("分析error日志", sandbox_mode="read-only"), "修复")
        self.assertEqual(infer_task_type("prefix matching check", sandbox_mode="read-only"), "研究")

        # Fallback when no keyword matches
        self.assertEqual(infer_task_type("处理一下这件事", sandbox_mode="read-only"), "研究")
        self.assertEqual(infer_task_type("处理一下这件事", sandbox_mode="workspace-write"), "功能")

    def test_label_first_type_inference_ignores_prompt_noise(self) -> None:
        ts = datetime(2026, 3, 9, 10, 0, 0, tzinfo=timezone(timedelta(hours=9))).timestamp()
        tz = timezone(timedelta(hours=9))
        # Label says 审阅 (研究), prompt mentions 不要修复缺陷 -> label wins
        res = format_task_label(
            "审阅权限模块",
            prompt="只审阅代码，不要修复缺陷或报错",
            created_at=ts,
            sandbox_mode="read-only",
            tz=tz,
        )
        self.assertEqual(res, "0309｜研究｜审阅权限模块")

    def test_preserves_valid_type_and_enforces_authoritative_mmdd(self) -> None:
        ts = datetime(2026, 3, 9, 10, 0, 0, tzinfo=timezone(timedelta(hours=9))).timestamp()
        tz = timezone(timedelta(hours=9))
        res = format_task_label("0101 | 优化 | 派单标题规范化", created_at=ts, tz=tz)
        self.assertEqual(res, "0309｜优化｜派单标题规范化")
        res2 = format_task_label("文档｜更新接口说明", created_at=ts, tz=tz)
        self.assertEqual(res2, "0309｜文档｜更新接口说明")

    def test_project_name_stripping_cjk_and_punctuation_adjacent(self) -> None:
        self.assertEqual(
            sanitize_topic("修复multi-agent-mcp登录超时", project_name="multi-agent-mcp"),
            "修复登录超时",
        )
        self.assertEqual(
            sanitize_topic("multi-agent-mcp，登录超时", project_name="multi-agent-mcp"),
            "登录超时",
        )
        cleaned = sanitize_topic(
            "multi-agent-mcp：派单|标题\n规范化！！",
            project_name="multi-agent-mcp",
        )
        self.assertNotIn("multi-agent-mcp", cleaned)
        self.assertNotIn("|", cleaned)
        self.assertNotIn(TITLE_SEPARATOR, cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertEqual(cleaned, "派单 标题 规范化")
        # Internal repeated punctuation cleaned
        self.assertEqual(sanitize_topic("登录！！超时"), "登录 超时")

    def test_topic_min_max_length_post_truncation_and_word_boundary(self) -> None:
        ts = datetime(2026, 3, 9, 10, 0, 0, tzinfo=timezone(timedelta(hours=9))).timestamp()
        tz = timezone(timedelta(hours=9))

        # Too short (< 4 chars) without prompt -> fallback
        short_res = format_task_label("修复｜好", created_at=ts, tz=tz)
        self.assertGreaterEqual(len(short_res.split(TITLE_SEPARATOR)[2]), MIN_TOPIC_LEN)

        # Too short (< 4 chars) with prompt -> supplemented from prompt
        supp_res = format_task_label("修复｜好", prompt="修复登录超时重试异常", created_at=ts, tz=tz)
        self.assertIn("修复登录超时", supp_res)

        # Pure CJK (including CJK Extension B) capped at 14 chars
        cjk_long = "一二三四五六七八九十甲乙丙丁戊己"
        self.assertEqual(len(sanitize_topic(cjk_long)), MAX_CJK_TOPIC_LEN)
        ext_b_long = "𠀀" * 16
        self.assertEqual(len(sanitize_topic(ext_b_long)), MAX_CJK_TOPIC_LEN)

        # Post-truncation CJK re-check: 24 CJK chars + trailing ASCII 'A' must NOT stay 24 CJK chars!
        tricky = "甲" * 24 + "A"
        self.assertEqual(len(sanitize_topic(tricky)), MAX_CJK_TOPIC_LEN)

        # Mixed CJK/ASCII capped at 24 chars
        mixed_long = "MREPT 论文摘要去AI腔与逻辑一致性深度润色"
        self.assertLessEqual(len(sanitize_topic(mixed_long)), MAX_MIXED_TOPIC_LEN)

        # English truncation avoids chopping a word in half
        en_long = "Fix timeout error in worker subprocess"
        en_cut = sanitize_topic(en_long)
        self.assertLessEqual(len(en_cut), MAX_MIXED_TOPIC_LEN)
        self.assertEqual(en_cut, "Fix timeout error in")

    def test_benchmark_subtask_labels_locked_to_research_and_topic_first(self) -> None:
        ts = datetime(2026, 3, 9, 10, 0, 0, tzinfo=timezone(timedelta(hours=9))).timestamp()
        tz = timezone(timedelta(hours=9))
        # Candidate output contains "We fixed a bug" — judge MUST still be 研究, and core topic comes first!
        judge_label = format_task_label(
            "[盲测评委] MREPT 摘要去AI腔",
            prompt="Candidate A: We fixed a bug and crashed.",
            created_at=ts,
            sandbox_mode="read-only",
            tz=tz,
        )
        self.assertEqual(judge_label, "0309｜研究｜MREPT 摘要去AI腔 评委")

        cand_label = format_task_label(
            "[盲测候选 1] Authentication endpoints",
            prompt="Fix authentication bug",
            created_at=ts,
            sandbox_mode="read-only",
            tz=tz,
        )
        self.assertTrue(cand_label.startswith("0309｜研究｜Authentication"))
        self.assertTrue(cand_label.endswith("候选1"))
        self.assertLessEqual(len(cand_label.split(TITLE_SEPARATOR)[2]), MAX_MIXED_TOPIC_LEN)

    def test_extract_topic(self) -> None:
        self.assertEqual(extract_topic("1215｜研究｜盲测能力对比"), "盲测能力对比")
        self.assertEqual(extract_topic("修复｜登录超时"), "登录超时")
        self.assertEqual(extract_topic("普通标签"), "普通标签")


class DispatchNamingIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / ".state"
        self.workspace = self.root / "multi-agent-mcp"
        self.workspace.mkdir(parents=True, exist_ok=True)
        git_status = mock.patch.object(manager_mod, "_git_status_files", return_value=[])
        git_status.start()
        self.addCleanup(git_status.stop)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_all_three_workers_return_canonical_title_and_cross_day_revise_preserves_mmdd(self) -> None:
        ok_res = WorkerResult(ok=True, output="done", session_id="sess_1")
        day1_ts = datetime(2026, 1, 5, 10, 0, 0).astimezone().timestamp()
        day2_ts = datetime(2026, 1, 6, 10, 0, 0).astimezone().timestamp()
        expected_day1_mmdd = format_dispatch_mmdd(day1_ts)

        with (
            mock.patch.object(manager_mod, "run_claude_task", return_value=ok_res),
            mock.patch.object(manager_mod, "run_codex_task", return_value=ok_res),
            mock.patch.object(manager_mod, "run_deepseek_task", return_value=ok_res),
        ):
            mgr = DispatchManager(self.state_dir)
            cases = [
                ("claude", "设计｜派单标题规范方案", "设计派单标题规范", "read-only"),
                ("codex", "修复超时报错", "Fix timeout error in worker loop", "workspace-write"),
                ("deepseek", None, "审计multi-agent-mcp权限边界", "read-only"),
            ]
            for worker, raw_label, prompt, sandbox in cases:
                with mock.patch.object(manager_mod.time, "time", return_value=day1_ts):
                    view = mgr.dispatch_task(
                        worker=worker,
                        prompt=prompt,
                        working_dir=str(self.workspace),
                        sandbox_mode=sandbox,
                        task_label=raw_label,
                        wait_seconds=5,
                    )
                label = view["label"]
                self.assertRegex(label, CANONICAL_TITLE_RE, msg=f"{worker} label invalid: {label!r}")
                mmdd, t_type, topic = label.split(TITLE_SEPARATOR)
                self.assertEqual(mmdd, expected_day1_mmdd)
                self.assertIn(t_type, VALID_TASK_TYPES)
                self.assertNotIn("multi-agent-mcp", topic)
                self.assertGreaterEqual(len(topic), MIN_TOPIC_LEN)

                # Revise on the NEXT day (day2_ts): label MUST keep day1 MMDD, never update to day2!
                with mock.patch.object(manager_mod.time, "time", return_value=day2_ts):
                    revised = mgr.revise_task(
                        task_id=view["task_id"],
                        feedback="请补充边界测试",
                        wait_seconds=5,
                    )
                self.assertEqual(revised["label"], label)

    def test_benchmark_title_and_subtask_labels_are_canonical_and_unpolluted(self) -> None:
        # Candidate output intentionally includes "We fixed a bug" to verify judge stays 研究.
        cand_res = WorkerResult(ok=True, output="We fixed a critical bug and crashed.", session_id="sess_c")
        judge_json = (
            '{"winner":"Candidate A","summary":"A更好","evaluations":['
            '{"candidate":"Candidate A","overall_score":9.0,"dimension_scores":{"质量":9.0},"strengths":["好"],"weaknesses":[]},'
            '{"candidate":"Candidate B","overall_score":8.0,"dimension_scores":{"质量":8.0},"strengths":["行"],"weaknesses":[]}]}'
        )
        judge_res = WorkerResult(ok=True, output=judge_json, session_id="sess_j")

        with (
            mock.patch.object(manager_mod, "run_claude_task", return_value=cand_res),
            mock.patch.object(manager_mod, "run_codex_task", return_value=cand_res),
            mock.patch.object(manager_mod, "run_deepseek_task", return_value=judge_res),
        ):
            mgr = DispatchManager(self.state_dir)
            bench = BenchmarkManager(self.state_dir, mgr)
            res = bench.start_benchmark(
                prompt="对比两段英文摘要的去AI腔效果",
                working_dir=str(self.workspace),
                category="academic_writing",
                title="MREPT 摘要去AI腔盲测",
                candidates=[
                    {"worker": "claude", "reasoning_effort": "medium"},
                    {"worker": "codex", "reasoning_effort": "medium"},
                ],
                rubric=["质量"],
                judge_worker="deepseek",
                judge_effort="high",
                wait_seconds=15,
            )
            self.assertEqual(res["status"], "completed")
            self.assertRegex(res["title"], CANONICAL_TITLE_RE)
            tasks = mgr.store.list_tasks(limit=10)
            self.assertEqual(len(tasks), 3)
            labels = [t["label"] for t in tasks]
            for lbl in labels:
                self.assertRegex(lbl, CANONICAL_TITLE_RE)
                self.assertEqual(lbl.split(TITLE_SEPARATOR)[1], "研究")
            self.assertEqual(sum(1 for lbl in labels if lbl.endswith("评委")), 1)
            self.assertEqual(sum(1 for lbl in labels if "候选" in lbl), 2)


if __name__ == "__main__":
    unittest.main()
