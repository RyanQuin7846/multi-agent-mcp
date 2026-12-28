"""Plain task titles and compatibility with existing call sites."""

import unittest
from datetime import timezone

from dispatcher.naming import format_task_label


class NamingTests(unittest.TestCase):
    def test_plain_title_preserves_caller_text(self):
        self.assertEqual(format_task_label(
            "  Fix\n  [REDACTED:env] | title  ", prompt="ignored", worker="claude",
            created_at=1, sandbox_mode="read-only", project_name="Fix", tz=timezone.utc,
        ), "Fix [REDACTED:env] | title")
        self.assertEqual(format_task_label("设计｜标题"), "设计｜标题")

    def test_first_nonempty_line(self):
        self.assertEqual(format_task_label("  ", prompt="\r\n  \n  Review  \nExtra"), "Review")
        self.assertEqual(format_task_label(None, prompt=" \n"), "")

    def test_length_limit(self):
        text = "題" * 75
        self.assertEqual(format_task_label(text), text[:60])
        self.assertEqual(format_task_label(None, prompt=text), text[:60])
