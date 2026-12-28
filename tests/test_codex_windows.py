"""Codex rate-limit window selection and the Claude auto-refresh flag. Never spawns a real CLI."""

from __future__ import annotations

import os
import unittest
from unittest import mock

import server
from dispatcher import quota


def _window(used: int, mins: int | None = None) -> dict:
    window = {"usedPercent": used}
    if mins is not None:
        window["windowDurationMins"] = mins
    return window


class CodexWindowTests(unittest.TestCase):
    def test_codex_bucket_wins_over_other_limits(self):
        _, five_hour, weekly = quota._codex_windows(
            {
                "rateLimits": {"primary": _window(90, 300)},
                "rateLimitsByLimitId": {
                    "other": {"primary": _window(80, 300)},
                    "codex": {"primary": _window(10, 300), "secondary": _window(20, 10080)},
                },
            }
        )
        self.assertEqual((five_hour["used_percent"], weekly["used_percent"]), (10, 20))

    def test_unrelated_buckets_are_ignored(self):
        _, five_hour, weekly = quota._codex_windows(
            {"rateLimitsByLimitId": {"other": {"primary": _window(80, 300)}}}
        )
        self.assertEqual((five_hour, weekly), (None, None))

    def test_weekly_only_primary_is_classified_by_duration(self):
        _, five_hour, weekly = quota._codex_windows({"rateLimits": {"primary": _window(30, 10080)}})
        self.assertIsNone(five_hour)
        self.assertEqual(weekly["used_percent"], 30)

    def test_unknown_duration_is_ignored(self):
        _, five_hour, weekly = quota._codex_windows({"rateLimits": {"primary": _window(25, 60)}})
        self.assertEqual((five_hour, weekly), (None, None))

    def test_string_duration_is_supported(self):
        _, five_hour, weekly = quota._codex_windows(
            {
                "rateLimits": {
                    "primary": {"usedPercent": 20, "window_duration_mins": "10080"},
                    "secondary": {"usedPercent": 50, "window_duration_mins": "300"},
                }
            }
        )
        self.assertEqual((five_hour["used_percent"], weekly["used_percent"]), (50, 20))

    def test_missing_duration_falls_back_to_position(self):
        _, five_hour, weekly = quota._codex_windows(
            {"rateLimits": {"primary": _window(1), "secondary": _window(2)}}
        )
        self.assertEqual((five_hour["used_percent"], weekly["used_percent"]), (1, 2))

    def test_summary_never_prints_none_percent(self):
        info = {"status": "ok", "five_hour": None, "weekly": {"used_percent": 30}}
        text = server._format_quota_summary({"quotas": {"codex": info, "claude": info}})
        self.assertNotIn("None%", text)
        self.assertIn("5h used n/a, weekly used 30%", text)


class ClaudeAutoRefreshFlagTests(unittest.TestCase):
    def _enabled(self, platform: str, value: str | None) -> bool:
        with mock.patch.dict(os.environ), mock.patch.object(quota.sys, "platform", platform):
            os.environ.pop("MULTI_AGENT_CLAUDE_AUTO_REFRESH", None)
            if value is not None:
                os.environ["MULTI_AGENT_CLAUDE_AUTO_REFRESH"] = value
            return quota._claude_auto_refresh_enabled()

    def test_platform_defaults(self):
        self.assertTrue(self._enabled("win32", None))
        self.assertTrue(self._enabled("linux", None))
        self.assertFalse(self._enabled("darwin", None))

    def test_explicit_override(self):
        for value in ("0", "false", "no", "OFF"):
            self.assertFalse(self._enabled("win32", value), value)
        for value in ("1", "true", "yes", "ON"):
            self.assertTrue(self._enabled("darwin", value), value)

    def test_disabled_flag_skips_the_cli(self):
        with mock.patch.dict(os.environ, MULTI_AGENT_CLAUDE_AUTO_REFRESH="0"), \
                mock.patch.object(quota, "find_executable") as find:
            self.assertFalse(quota._refresh_claude_oauth_via_cli())
        find.assert_not_called()


if __name__ == "__main__":
    unittest.main()
