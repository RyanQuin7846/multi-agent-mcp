"""Role defaults, quota ladder integration and untrusted overrides."""

import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dispatcher import presets, quota


class TestPresets(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.defaults, warnings = presets.load_presets()
        self.assertEqual(warnings, [])
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "roles.json"
        os.environ["MULTI_AGENT_PRESETS_FILE"] = str(self.path)

    def load(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return presets.load_presets()

    def test_builtin_roles(self):
        expected = {
            "architect": ("claude", "S3", "workspace-write"),
            "implementer": ("codex", "S2", "workspace-write"),
            "reviewer": ("claude", "S2", "read-only"),
            "scout": ("deepseek", "S1", "read-only"),
        }
        self.assertEqual(set(self.defaults), set(expected))
        for role, values in expected.items():
            preset = self.defaults[role]
            self.assertEqual((preset["worker"], preset["tier"], preset["sandbox_mode"]), values)
            self.assertLessEqual(len(preset["preamble"]), 600)
            self.assertEqual((preset["model"], preset["reasoning_effort"]),
                             presets.resolve_tier(*values[:2]))
        self.assertIn(".agent/reports/", self.defaults["architect"]["preamble"])
        for phrase in ("Assume the implementation has defects", "file:line", "command output", "GUESS"):
            self.assertIn(phrase, self.defaults["reviewer"]["preamble"])

    def test_quota_ladders(self):
        ladders = quota._MODEL_DOWNGRADE_STEP
        high = {
            "claude": (ladders["claude"]["fable"], "high"),
            "codex": (next(iter(ladders["codex"])), "high"),
            "deepseek": (ladders["deepseek"]["deepseek-reasoner"], "max"),
        }
        for worker, (model, effort) in high.items():
            self.assertEqual(presets.resolve_tier(worker, "S3"), (model, effort))
            for tier, level in (("S2", "warning"), ("S1", "critical")):
                lower, reduced = quota._resolve_tier_downgrade(worker, model, effort, level)
                self.assertEqual(presets.resolve_tier(worker, tier), (lower or model, reduced or effort))

    def test_models_are_dynamic(self):
        source = inspect.getsource(presets)
        for ladder in quota._MODEL_DOWNGRADE_STEP.values():
            for model in set(ladder) | set(ladder.values()):
                self.assertNotIn(model, source)
        with patch.dict(quota._MODEL_DOWNGRADE_STEP, {"codex": {"future-astra": "future-floor"}}):
            self.assertEqual(presets.resolve_tier("codex", "S2"), ("future-astra", "medium"))

    def test_partial_override_recomputes_model_and_redacts_before_truncation(self):
        data, warnings = self.load({"implementer": {
            "worker": "deepseek", "tier": "S1", "sandbox_mode": "read-only",
            "preamble": "TEST_TOKEN=placeholder " + "文" * 700,
        }})
        self.assertEqual(warnings, [])
        item = data["implementer"]
        self.assertEqual(item["sandbox_mode"], "read-only")
        self.assertEqual((item["model"], item["reasoning_effort"]), presets.resolve_tier("deepseek", "S1"))
        self.assertEqual(item["worker"], "deepseek")
        self.assertEqual(item["tier"], "S1")
        self.assertEqual(len(item["preamble"]), 600)
        self.assertIn("[REDACTED:env]", item["preamble"])
        self.assertNotIn("placeholder", item["preamble"])
        self.assertEqual(data["reviewer"], self.defaults["reviewer"])
        self.assertEqual(self.load({})[0], self.defaults)

    def test_missing_or_bad_file(self):
        for content in (None, b"{", b"\xff", b"[" * 2000):
            with self.subTest(content_length=len(content or b"")):
                if content is not None:
                    self.path.write_bytes(content)
                data, warnings = presets.load_presets()
                self.assertEqual(data, self.defaults)
                self.assertTrue(warnings)

    def test_invalid_overrides_fall_back_atomically(self):
        for bad in ([], None, {"unknown": {}}, {"scout": []}, {"scout": {"model": "custom"}},
                    {"scout": {"worker": []}}, {"scout": {"tier": "S4"}},
                    {"scout": {"worker": "unknown"}}, {"scout": {"preamble": False}},
                    {"implementer": {"sandbox_mode": "full-access"}},
                    {"architect": {"tier": "S1"}, "reviewer": {"sandbox_mode": "unknown"}}):
            with self.subTest(bad=bad):
                data, warnings = self.load(bad)
                self.assertTrue(warnings)
                self.assertEqual(data, self.defaults)

    def test_read_only_ceiling_even_when_worker_changes(self):
        for role in ("reviewer", "scout"):
            for mode in ("workspace-write", "full-access"):
                with self.subTest(role=role, mode=mode):
                    data, warnings = self.load({role: {"worker": "codex", "sandbox_mode": mode}})
                    self.assertEqual(data[role]["sandbox_mode"], "read-only")
                    self.assertIn(role, warnings[0])
                    self.assertIn("read-only", warnings[0])
