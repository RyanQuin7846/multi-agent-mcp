import subprocess
import unittest
from unittest.mock import patch

from dispatcher import worktree


def success(stdout):
    return subprocess.CompletedProcess(["git"], 0, stdout, "")


@patch.object(worktree, "_run_git")
class WorktreeTimeoutTests(unittest.TestCase):
    def assert_timeout(self, result):
        self.assertIs(result["timed_out"], True)
        self.assertIn("timed out", result["error"])
        self.assertEqual(result["status_short"], "")
        self.assertEqual(result["diff_stat"], "")
        self.assertEqual(result["untracked_files"], [])

    def test_git_timeout_returns_empty_summary(self, git):
        git.side_effect = subprocess.TimeoutExpired(["git", "status"], 5)
        self.assert_timeout(worktree.inspect_worktree_diff(".", summary_only=True, timeout=5))
        git.assert_called_once()

    def test_budget_exhausted_before_ls_files(self, git):
        now = 100.0

        def slow_git(args, cwd, *, timeout):
            nonlocal now
            now += 3 if args[0] == "status" else 2
            return success("partial output")

        git.side_effect = slow_git
        with patch.object(worktree, "time") as clock:
            clock.monotonic.side_effect = lambda: now
            result = worktree.inspect_worktree_diff(".", summary_only=True, timeout=5)
        self.assert_timeout(result)
        self.assertEqual([c.args[0][0] for c in git.call_args_list], ["status", "diff"])
        self.assertEqual([c.kwargs["timeout"] for c in git.call_args_list], [5, 2])

    def test_zero_budget_skips_git(self, git):
        self.assert_timeout(worktree.inspect_worktree_diff(".", summary_only=True, timeout=0))
        git.assert_not_called()

    def test_full_diff_shares_budget_with_untracked_patch(self, git):
        git.side_effect = [
            success("main"), success("?? new"), success(""), success("new\0"),
            success(""), subprocess.TimeoutExpired(["git", "diff"], 1),
        ]
        with patch.object(worktree, "time") as clock:
            clock.monotonic.side_effect = [100, 100, 101, 102, 103, 104, 105]
            self.assert_timeout(worktree.inspect_worktree_diff(".", timeout=6))
        self.assertIn("--no-index", git.call_args.args[0])
        self.assertEqual([c.kwargs["timeout"] for c in git.call_args_list], [6, 5, 4, 3, 2, 1])

    def test_default_and_explicit_none_preserve_summary(self, git):
        for options in ({}, {"timeout": None}):
            with self.subTest(options=options):
                git.reset_mock()
                git.side_effect = [success("?? new\n"), success("stat\n"), success("new\0")]
                result = worktree.inspect_worktree_diff(".", summary_only=True, **options)
                self.assertEqual(result, {
                    "status_short": "?? new", "diff_stat": "stat", "untracked_files": ["new"],
                })
                self.assertEqual(git.call_count, 3)
                for call in git.call_args_list:
                    self.assertNotIn("timeout", call.kwargs)
