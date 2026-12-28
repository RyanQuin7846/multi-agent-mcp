"""Unit tests for scripts/auto_update.py."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import auto_update  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return res.stdout.strip()


class TestAutoUpdate(unittest.TestCase):
    def _init_repo_pair(self) -> tuple[Path, Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        remote = base / "remote.git"
        local = base / "local"
        _git(base, "init", "--bare", str(remote))
        _git(base, "clone", str(remote), str(local))
        _git(local, "config", "user.email", "test@example.com")
        _git(local, "config", "user.name", "Test User")
        _git(local, "checkout", "-B", "main")
        (local / "README.md").write_text("v1\n", encoding="utf-8")
        _git(local, "add", "README.md")
        _git(local, "commit", "-m", "init")
        _git(local, "push", "-u", "origin", "main")
        return remote, local

    def test_up_to_date_when_no_new_commits(self) -> None:
        _, local = self._init_repo_pair()
        code, msg = auto_update.run_auto_update(local)
        self.assertEqual(code, 0)
        self.assertIn("UP_TO_DATE", msg)
        log = (local / ".state" / "auto_update.log").read_text(encoding="utf-8")
        self.assertIn("UP_TO_DATE", log)

    def test_untracked_agent_state_does_not_block_updates(self) -> None:
        _, local = self._init_repo_pair()
        (local / ".agent").mkdir()
        (local / ".agent" / "state").write_text("local")
        code, msg = auto_update.run_auto_update(local)
        self.assertEqual(code, 0)
        self.assertIn("UP_TO_DATE", msg)

    def test_skips_when_not_on_main_branch(self) -> None:
        _, local = self._init_repo_pair()
        _git(local, "checkout", "-b", "feat/work")
        code, msg = auto_update.run_auto_update(local)
        self.assertEqual(code, 0)
        self.assertIn("SKIP", msg)
        self.assertIn("feat/work", msg)

    def test_skips_when_working_tree_dirty(self) -> None:
        _, local = self._init_repo_pair()
        (local / "README.md").write_text("dirty\n", encoding="utf-8")
        code, msg = auto_update.run_auto_update(local)
        self.assertEqual(code, 0)
        self.assertIn("SKIP", msg)
        self.assertIn("uncommitted", msg)

    def test_fast_forwards_when_remote_has_new_commit(self) -> None:
        remote, local = self._init_repo_pair()
        # Push a second commit from another clone
        other = local.parent / "other"
        _git(local.parent, "clone", str(remote), str(other))
        _git(other, "config", "user.email", "test@example.com")
        _git(other, "config", "user.name", "Test User")
        _git(other, "checkout", "main")
        (other / "README.md").write_text("v2\n", encoding="utf-8")
        _git(other, "add", "README.md")
        _git(other, "commit", "-m", "update v2")
        _git(other, "push", "origin", "main")

        code, msg = auto_update.run_auto_update(local)
        self.assertEqual(code, 0)
        self.assertIn("UPDATED", msg)
        self.assertEqual((local / "README.md").read_text(encoding="utf-8").strip(), "v2")

    def test_fails_safely_on_diverged_history(self) -> None:
        remote, local = self._init_repo_pair()
        other = local.parent / "other"
        _git(local.parent, "clone", str(remote), str(other))
        _git(other, "config", "user.email", "test@example.com")
        _git(other, "config", "user.name", "Test User")
        _git(other, "checkout", "main")
        (other / "a.txt").write_text("remote\n", encoding="utf-8")
        _git(other, "add", "a.txt")
        _git(other, "commit", "-m", "remote commit")
        _git(other, "push", "origin", "main")

        (local / "b.txt").write_text("local\n", encoding="utf-8")
        _git(local, "add", "b.txt")
        _git(local, "commit", "-m", "local commit")

        code, msg = auto_update.run_auto_update(local)
        self.assertEqual(code, 1)
        self.assertIn("ERROR", msg)
        self.assertIn("pull --ff-only failed", msg)
        self.assertTrue((local / "b.txt").exists())

    def test_append_log_rolls_at_max_lines(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log_path = Path(tmp.name) / "auto_update.log"
        for idx in range(12):
            auto_update.append_log(log_path, f"entry-{idx}", max_lines=5)
        lines = log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 5)
        self.assertIn("entry-7", lines[0])
        self.assertIn("entry-11", lines[-1])


if __name__ == "__main__":
    unittest.main()
