"""Unit tests for scripts/magent.py - the stage-3 minimal composable CLI.

Every test drives the real CLI (subprocess) so the frozen contract is covered
end to end: --help for every command, bounded output, --json payloads, hard
limits (MSG <= 200 chars, board tail 60 lines, diff summary <= 40 lines).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import magent  # noqa: E402

SCRIPT = ROOT / "scripts" / "magent.py"

ALL_HELP_ARGV = (
    ("--help",),
    ("doctor", "--help"),
    ("preset", "--help"),
    ("preset", "list", "--help"),
    ("preset", "show", "--help"),
    ("board", "--help"),
    ("board", "init", "--help"),
    ("board", "show", "--help"),
    ("board", "append", "--help"),
    ("reject", "--help"),
    ("reject", "add", "--help"),
    ("reject", "list", "--help"),
    ("diff-summary", "--help"),
)


def run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def run_json(*args: str, cwd: Path | None = None) -> tuple[subprocess.CompletedProcess, dict]:
    res = run_cli(*args, cwd=cwd)
    try:
        payload = json.loads(res.stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - diagnostic aid
        raise AssertionError(
            f"stdout is not JSON (rc={res.returncode}): {res.stdout!r} stderr={res.stderr!r}"
        ) from exc
    return res, payload


def git(cwd: Path, *args: str) -> str:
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


def git_toplevel(path: Path) -> Path | None:
    res = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        return None
    out = res.stdout.strip()
    return Path(out) if out else None


def norm(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


class MagentCliTestCase(unittest.TestCase):
    """Shared fixtures: temp dirs live outside the workspace repo on purpose."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="magent-cli-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def make_repo(self, name: str = "repo", *, commit: bool = True) -> Path:
        repo = self.base / name
        repo.mkdir(parents=True)
        git(repo, "init")
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "commit.gpgsign", "false")
        if commit:
            (repo / "README.md").write_text("v1\n", encoding="utf-8")
            git(repo, "add", "README.md")
            git(repo, "commit", "-m", "init")
        return repo

    def board_path(self, repo: Path) -> Path:
        return repo / ".agent" / "BOARD.md"

    def rejected_path(self, repo: Path) -> Path:
        return repo / ".agent" / "rejected.md"

    def init_board(self, repo: Path) -> None:
        res, payload = run_json("board", "init", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(payload["ok"])


class TestFrozenContract(MagentCliTestCase):
    def test_module_constants_match_frozen_contract(self) -> None:
        self.assertEqual(magent.DEFAULT_BOARD_LIMIT, 60)
        self.assertEqual(magent.DEFAULT_DIFF_LIMIT, 40)
        self.assertEqual(magent.MAX_BOARD_TEXT, 200)
        self.assertEqual(magent.BOARD_FILENAME, "BOARD.md")
        self.assertEqual(magent.REJECTED_FILENAME, "rejected.md")
        self.assertEqual(magent.AGENT_DIRNAME, ".agent")

    def test_help_works_for_every_command_and_mentions_json(self) -> None:
        for argv in ALL_HELP_ARGV:
            res = run_cli(*argv)
            self.assertEqual(res.returncode, 0, f"{argv}: {res.stderr}")
            self.assertIn("--json", res.stdout, argv)

    def test_top_level_help_lists_all_four_groups(self) -> None:
        res = run_cli("--help")
        self.assertEqual(res.returncode, 0)
        for token in ("doctor", "board", "reject", "diff-summary", "--json"):
            self.assertIn(token, res.stdout)

    def test_no_command_prints_help_and_succeeds(self) -> None:
        res = run_cli()
        self.assertEqual(res.returncode, 0)
        self.assertIn("usage:", res.stdout.lower())

    def test_main_in_process_returns_zero_and_emits_json(self) -> None:
        repo = self.make_repo()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = magent.main(["board", "init", "--repo", str(repo), "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(buf.getvalue())["created"])

    def test_main_in_process_returns_two_on_error(self) -> None:
        repo = self.make_repo()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = magent.main(["board", "show", "--repo", str(repo), "--json"])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out.getvalue())["ok"])
        self.assertIn("error:", err.getvalue())


class TestPreset(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("MULTI_AGENT_PRESETS_FILE", None)

    def test_list_outside_repo_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            res = run_cli("preset", "list", cwd=cwd)
            self.assertEqual(res.returncode, 0, res.stderr)
            roles = {line.split()[0] for line in res.stdout.splitlines()}
            self.assertEqual(roles, {"architect", "implementer", "reviewer", "scout"})
            res, payload = run_json("preset", "list", "--json", cwd=cwd)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(set(payload["presets"]), roles)
            self.assertEqual(list(cwd.iterdir()), [])

    def test_show_reviewer_json(self) -> None:
        res, payload = run_json("preset", "show", "reviewer", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["role"], "reviewer")
        self.assertEqual(payload["sandbox_mode"], "read-only")
        self.assertIn("GUESS", payload["preamble"])
        self.assertEqual(payload["warnings"], [])

    def test_bad_file_warns_in_text_and_json(self) -> None:
        os.environ["MULTI_AGENT_PRESETS_FILE"] = str(ROOT)  # directory
        res = run_cli("preset", "show", "scout")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("warning:", res.stderr)
        self.assertIn("sandbox_mode: read-only", res.stdout)
        res, payload = run_json("--json", "preset", "show", "scout")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(payload["warnings"])

    def test_unknown_role_fails(self) -> None:
        res, payload = run_json("preset", "show", "missing", "--json")
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse(payload["ok"])
        self.assertIn("unknown preset role", payload["error"])


class TestWhy(MagentCliTestCase):
    def test_stats_and_why_share_repo_state(self):
        repo = self.make_repo()
        state = repo / ".state"
        state.mkdir()
        (state / "tasks.json").write_text(
            json.dumps({"tasks": {"codex_x": {"status": "completed"}}}), encoding="utf-8"
        )
        with patch.dict(os.environ, MULTI_AGENT_STATE_DIR=""):
            result, data = run_json("stats", "--repo", str(repo), "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(data["state_dir"]), state.resolve())
            self.assertEqual(data["completed"], 1)
            result, _ = run_json("--repo", str(repo), "why", "codex_x", "--json")
            self.assertEqual(result.returncode, 0, result.stderr)

    def run_why(self, task, *, json_out=True):
        path = self.base / "tasks.json"
        path.write_text(json.dumps({"tasks": {"codex_x": task}}), encoding="utf-8")
        args = ("why", "codex_x", "--state-dir", str(self.base))
        result = run_cli(*args, "--json") if json_out else run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"tasks": {"codex_x": task}})
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), ["tasks.json"])
        return result.stdout

    def test_why_exposes_decisions_and_usage_without_body_or_error_payload(self):
        output = self.run_why({
            "worker": "codex", "model": "gpt-model", "reasoning_effort": "medium",
            "rounds": 2, "stage": "converge", "status": "failed", "error": "provider said\nBODY_SENTINEL",
            "prompt": "BODY_SENTINEL", "output": "BODY_SENTINEL", "logs": ["BODY_SENTINEL"],
            "quota_guard": {"level": "warning", "auto_downgraded": True, "message": "BODY_SENTINEL"},
            "fanout": {"decision": "soft_warning", "running_count": 3, "max_concurrent": 3},
            "read_only_audit": {"status": "changed", "violations": ["file.txt"], "note": "BODY_SENTINEL"},
            "usage": {"input_tokens": 25, "cached_input_tokens": 20, "output_tokens": 5, "repeat_blocked": 1},
        })
        self.assertNotIn("BODY_SENTINEL", output)
        self.assertNotIn("provider said", output)
        data = json.loads(output)
        self.assertEqual((data["worker"], data["model"], data["reasoning_effort"]), ("codex", "gpt-model", "medium"))
        self.assertEqual((data["rounds"], data["stage"], data["reason"]), (2, "converge", "worker_error"))
        self.assertTrue(data["quota"]["auto_downgraded"])
        self.assertEqual(data["fanout"]["decision"], "soft_warning")
        self.assertEqual(data["read_only_audit"]["violations"], ["file.txt"])
        self.assertEqual(data["usage"]["input_cached"], 20)
        self.assertEqual(data["usage"]["repeat_blocked"], 1)

    def test_why_supports_legacy_cancel_record_and_text_mode(self):
        task = {"worker": "codex", "status": "cancelled", "error": "API_TOKEN=fixture-value"}
        output = self.run_why(task, json_out=False)
        self.assertIn("cancelled_by_user_or_orchestrator", output)
        self.assertNotIn("fixture-value", output)
        result, data = run_json("why", "missing", "--state-dir", str(self.base), "--json")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(data["ok"])


class TestBoardInit(MagentCliTestCase):
    def test_init_creates_board_with_template(self) -> None:
        repo = self.make_repo()
        res, payload = run_json("board", "init", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0)
        self.assertTrue(payload["created"])
        board = self.board_path(repo)
        self.assertTrue(board.exists())
        self.assertEqual(Path(payload["path"]).resolve(), board.resolve())
        text = board.read_text(encoding="utf-8")
        self.assertIn("用户原话", text)
        self.assertIn("## Team Lead 假设", text)
        self.assertIn("- [H1]", text)
        self.assertIn("**阶段**", text)
        self.assertIn("scaffold", text)
        self.assertIn("converge", text)
        self.assertIn("**客观验收命令**", text)
        self.assertIn("目标契约", text)
        self.assertIn("冻结契约与所有权", text)
        self.assertIn("## 当前状态与下一步", text)
        self.assertIn("- 当前状态：待填", text)
        self.assertIn("- 下一步：待填", text)
        self.assertIn("会议室对齐记录", text)
        for stale in ("第一刀", "第二刀", "第三刀"):
            self.assertNotIn(stale, text)
        self.assertEqual(payload["lines"], len(text.splitlines()))

    def test_init_is_idempotent(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        board = self.board_path(repo)
        first = board.read_text(encoding="utf-8")
        res, payload = run_json("board", "init", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0)
        self.assertFalse(payload["created"])
        self.assertEqual(board.read_text(encoding="utf-8"), first)

    def test_init_human_output(self) -> None:
        repo = self.make_repo()
        res = run_cli("board", "init", "--repo", str(repo))
        self.assertEqual(res.returncode, 0)
        self.assertIn("board created", res.stdout)


class TestBoardAppend(MagentCliTestCase):
    def test_append_writes_role_timestamp_line(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        before = self.board_path(repo).read_text(encoding="utf-8")
        res, payload = run_json(
            "board", "append", "--repo", str(repo), "--owner", "codex", "--text", "契约已冻结", "--json"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertRegex(payload["line"], r"^\[codex\]\[\d{4} \d{2}:\d{2}\] 契约已冻结$")
        self.assertEqual(payload["chars"], len("契约已冻结"))
        text = self.board_path(repo).read_text(encoding="utf-8")
        self.assertEqual(text, before + payload["line"] + "\n")
        self.assertEqual(text.rstrip("\n").splitlines()[-1], payload["line"])

    def test_append_accepts_exactly_200_chars(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        msg = "a" * magent.MAX_BOARD_TEXT
        res, payload = run_json(
            "board", "append", "--repo", str(repo), "--owner", "lead", "--text", msg, "--json"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["chars"], 200)
        self.assertIn(msg, self.board_path(repo).read_text(encoding="utf-8"))

    def test_append_redacts_credentials_before_writing_and_echoing(self) -> None:
        repo = self.make_repo()
        secret = "sk-AbCd0123EfGh4567IjKl8901"
        res, payload = run_json(
            "board", "append", "--owner", "lead", "--text", f"Review {secret}", "--json", cwd=repo,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["text"], "Review [REDACTED:api-key]")
        self.assertNotIn(secret, res.stdout)
        board = self.board_path(repo).read_text(encoding="utf-8")
        self.assertIn(payload["line"], board)
        self.assertNotIn(secret, board)

    def test_append_strips_redundant_timestamp_and_owner_prefix(self) -> None:
        repo = self.make_repo()
        res, payload = run_json(
            "board", "append", "--owner", "TeamLead",
            "--text", "[TeamLead][1220 05:07] [1220 05:08] actual note", "--json", cwd=repo,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["text"], "actual note")
        self.assertNotIn("[1220 05:07]", payload["line"])

    def test_append_preserves_issue_id_prefix(self) -> None:
        repo = self.make_repo()
        res, payload = run_json(
            "board", "append", "--owner", "TeamLead",
            "--text", "[R-01] keep issue tag", "--json", cwd=repo,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["text"], "[R-01] keep issue tag")

    def test_board_archive_moves_older_logs_and_keeps_header(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        for i in range(5):
            r, _ = run_json(
                "board", "append", "--owner", "TeamLead", "--text", f"entry-{i}", "--json", cwd=repo,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
        res, payload = run_json("board", "archive", "--keep", "2", "--json", cwd=repo)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["archived_count"], 4)
        self.assertEqual(payload["kept_count"], 2)
        board_text = self.board_path(repo).read_text(encoding="utf-8")
        self.assertIn("# 协作白板 (BOARD)", board_text)
        self.assertNotIn("entry-0", board_text)
        self.assertIn("entry-3", board_text)
        self.assertIn("entry-4", board_text)
        arch_text = Path(payload["archive_path"]).read_text(encoding="utf-8")
        self.assertIn("- [TeamLead][0000 00:00]", arch_text)
        self.assertNotIn("[0000 00:00]", board_text)
        self.assertIn("- [H1]", board_text)
        self.assertIn("entry-0", arch_text)
        self.assertIn("entry-2", arch_text)
        self.assertNotIn("entry-3", arch_text)

    def test_append_rejects_201_chars_without_touching_board(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        board = self.board_path(repo)
        before = board.read_text(encoding="utf-8")
        res, payload = run_json(
            "board", "append", "--repo", str(repo), "--owner", "lead", "--text", "b" * 201, "--json"
        )
        self.assertEqual(res.returncode, 2)
        self.assertFalse(payload["ok"])
        self.assertIn("200", payload["error"])
        self.assertIn("error:", res.stderr)
        self.assertEqual(board.read_text(encoding="utf-8"), before)

    def test_append_rejects_empty_text_and_bad_owner(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        res, payload = run_json(
            "board", "append", "--repo", str(repo), "--owner", "lead", "--text", "   ", "--json"
        )
        self.assertEqual(res.returncode, 2)
        self.assertFalse(payload["ok"])
        res, payload = run_json(
            "board", "append", "--repo", str(repo), "--owner", "bad owner", "--text", "hi", "--json"
        )
        self.assertEqual(res.returncode, 2)
        self.assertIn("owner", payload["error"])

    def test_append_requires_owner_and_text(self) -> None:
        repo = self.make_repo()
        res = run_cli("board", "append", "--repo", str(repo), "--owner", "lead")
        self.assertEqual(res.returncode, 2)
        self.assertIn("--text", res.stderr)

    def test_append_creates_board_when_missing(self) -> None:
        repo = self.make_repo()
        res, payload = run_json(
            "board", "append", "--repo", str(repo), "--owner", "lead", "--text", "first", "--json"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(payload["created"])
        self.assertIn("[lead]", self.board_path(repo).read_text(encoding="utf-8"))

    def test_append_keeps_existing_lines_and_normalises_newlines(self) -> None:
        repo = self.make_repo()
        board = self.board_path(repo)
        board.parent.mkdir(parents=True)
        board.write_text("# BOARD\n\nexisting line", encoding="utf-8")  # no trailing newline
        res, payload = run_json(
            "board", "append", "--repo", str(repo), "--owner", "lead", "--text", "tail", "--json"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = board.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "# BOARD")
        self.assertEqual(lines[2], "existing line")
        self.assertEqual(lines[3], payload["line"])


class TestBoardShow(MagentCliTestCase):
    def write_board(self, repo: Path, count: int = 120) -> None:
        board = self.board_path(repo)
        board.parent.mkdir(parents=True, exist_ok=True)
        board.write_text("\n".join(f"line-{i:03d}" for i in range(1, count + 1)) + "\n", encoding="utf-8")

    def test_show_defaults_to_last_60_lines(self) -> None:
        repo = self.make_repo()
        self.write_board(repo)
        res, payload = run_json("board", "show", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0)
        self.assertEqual(payload["limit"], 60)
        self.assertEqual(payload["total_lines"], 120)
        self.assertEqual(payload["shown_lines"], 60)
        self.assertEqual(payload["omitted_lines"], 60)
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["lines"][0], "line-061")
        self.assertEqual(payload["lines"][-1], "line-120")

    def test_show_respects_limit(self) -> None:
        repo = self.make_repo()
        self.write_board(repo)
        res, payload = run_json("board", "show", "--repo", str(repo), "--limit", "3", "--json")
        self.assertEqual(res.returncode, 0)
        self.assertEqual(payload["lines"], ["line-118", "line-119", "line-120"])
        self.assertTrue(payload["truncated"])

    def test_show_short_board_is_not_truncated(self) -> None:
        repo = self.make_repo()
        self.write_board(repo, count=10)
        res, payload = run_json("board", "show", "--repo", str(repo), "--json")
        self.assertEqual(payload["shown_lines"], 10)
        self.assertFalse(payload["truncated"])
        self.assertEqual(payload["omitted_lines"], 0)

    def test_show_human_output_is_bounded(self) -> None:
        repo = self.make_repo()
        self.write_board(repo)
        res = run_cli("board", "show", "--repo", str(repo), "--limit", "5")
        self.assertEqual(res.returncode, 0)
        self.assertIn("line-120", res.stdout)
        self.assertNotIn("line-001", res.stdout)
        self.assertIn("omitted", res.stdout)

    def test_show_missing_board_fails(self) -> None:
        repo = self.make_repo()
        res, payload = run_json("board", "show", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 2)
        self.assertFalse(payload["ok"])
        self.assertIn("BOARD.md", payload["error"])

    def test_show_rejects_non_positive_limit(self) -> None:
        repo = self.make_repo()
        self.write_board(repo, count=5)
        res, payload = run_json("board", "show", "--repo", str(repo), "--limit", "0", "--json")
        self.assertEqual(res.returncode, 2)
        self.assertIn("--limit", payload["error"])


class TestRejectLog(MagentCliTestCase):
    def add_entry(self, repo: Path, entry_id: str, **extra: str) -> subprocess.CompletedProcess:
        args = [
            "reject",
            "add",
            "--repo",
            str(repo),
            "--id",
            entry_id,
            "--title",
            f"title {entry_id}",
            "--location",
            "scripts/magent.py",
            "--reason",
            "零外部依赖是硬约束",
            "--json",
        ]
        for key, value in extra.items():
            args += [f"--{key}", value]
        res, payload = run_json(*args)
        self.assertEqual(payload.get("ok"), res.returncode == 0, payload)
        return res

    def test_add_then_list_roundtrip(self) -> None:
        repo = self.make_repo()
        res = self.add_entry(repo, "R-001", reopen="若用户明确要求外部依赖")
        self.assertEqual(res.returncode, 0, res.stderr)
        res = self.add_entry(repo, "R-002")
        self.assertEqual(res.returncode, 0, res.stderr)

        path = self.rejected_path(repo)
        self.assertTrue(path.exists())

        res, payload = run_json("reject", "list", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0)
        self.assertTrue(payload["exists"])
        self.assertEqual(payload["count"], 2)
        self.assertEqual([entry["id"] for entry in payload["entries"]], ["R-001", "R-002"])

        first, second = payload["entries"]
        self.assertEqual(first["title"], "title R-001")
        self.assertEqual(first["location"], "scripts/magent.py")
        self.assertEqual(first["reason"], "零外部依赖是硬约束")
        self.assertEqual(first["reopen"], "若用户明确要求外部依赖")
        self.assertRegex(first["recorded"], r"^\d{4} \d{2}:\d{2}$")
        self.assertEqual(second["reopen"], "")

    def test_add_human_and_list_human_output(self) -> None:
        repo = self.make_repo()
        res = run_cli(
            "reject", "add", "--repo", str(repo), "--id", "R-010", "--title", "标题",
            "--location", "x.py", "--reason", "原因", "--reopen", "条件",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("[R-010]", res.stdout)
        res = run_cli("reject", "list", "--repo", str(repo))
        self.assertEqual(res.returncode, 0)
        self.assertIn("[R-010]", res.stdout)
        self.assertIn("location: x.py", res.stdout)
        self.assertIn("reopen: 条件", res.stdout)

    def test_duplicate_id_is_rejected(self) -> None:
        repo = self.make_repo()
        self.assertEqual(self.add_entry(repo, "R-001").returncode, 0)
        before = self.rejected_path(repo).read_text(encoding="utf-8")
        res, payload = run_json(
            "reject", "add", "--repo", str(repo), "--id", "R-001", "--title", "dup",
            "--location", "x.py", "--reason", "dup", "--json",
        )
        self.assertEqual(res.returncode, 2)
        self.assertFalse(payload["ok"])
        self.assertIn("R-001", payload["error"])
        self.assertEqual(self.rejected_path(repo).read_text(encoding="utf-8"), before)

    def test_invalid_id_is_rejected(self) -> None:
        repo = self.make_repo()
        res, payload = run_json(
            "reject", "add", "--repo", str(repo), "--id", "R 001", "--title", "t",
            "--location", "x.py", "--reason", "r", "--json",
        )
        self.assertEqual(res.returncode, 2)
        self.assertIn("--id", payload["error"])
        self.assertFalse(self.rejected_path(repo).exists())

    def test_missing_required_flags_fail(self) -> None:
        repo = self.make_repo()
        res = run_cli("reject", "add", "--repo", str(repo), "--id", "R-001")
        self.assertEqual(res.returncode, 2)
        self.assertIn("--title", res.stderr)

    def test_list_without_file_is_empty_not_error(self) -> None:
        repo = self.make_repo()
        res, payload = run_json("reject", "list", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0)
        self.assertFalse(payload["exists"])
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["entries"], [])


class TestDoctor(MagentCliTestCase):
    def test_doctor_reports_branch_before_first_commit(self) -> None:
        repo = self.make_repo(commit=False)
        git(repo, "symbolic-ref", "HEAD", "refs/heads/first")
        (repo / "HEAD").touch()
        res, payload = run_json("doctor", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 1, res.stderr)  # no board yet -> ok=false
        self.assertTrue(payload["git"]["is_repo"])
        self.assertEqual(payload["git"]["branch"], "first")

    def test_doctor_reports_missing_board_then_ok_when_ready(self) -> None:
        repo = self.make_repo()
        res, payload = run_json("doctor", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["board"]["exists"])
        self.assertEqual(payload["board"]["lines"], 0)
        self.assertTrue(payload["git"]["is_repo"])
        self.assertEqual(norm(payload["git"]["toplevel"]), norm(repo))
        self.assertGreaterEqual(len(payload["worktrees"]), 1)
        self.assertTrue(any("BOARD.md" in msg for msg in payload["problems"]))

        self.init_board(repo)
        res, payload = run_json(
            "reject", "add", "--repo", str(repo), "--id", "R-001", "--title", "t",
            "--location", "x.py", "--reason", "r", "--json",
        )
        self.assertEqual(res.returncode, 0, res.stderr)

        res, payload = run_json("doctor", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["problems"], [])
        self.assertEqual(payload["warnings"], [])
        self.assertTrue(payload["board"]["exists"])
        self.assertGreater(payload["board"]["lines"], 0)
        self.assertEqual(payload["rejected"]["entries"], 1)
        self.assertEqual(norm(payload["repo"]), norm(repo))

    def test_doctor_counts_dirty_paths_and_previews_status(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        (repo / "README.md").write_text("v2\n", encoding="utf-8")
        res, payload = run_json("doctor", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0)
        self.assertGreaterEqual(payload["git"]["dirty"], 2)  # .agent/ + README.md
        self.assertTrue(any("README.md" in line for line in payload["git"]["status_preview"]))

    def test_doctor_lists_multiple_worktrees(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        git(repo, "worktree", "add", "-b", "side", str(self.base / "wt"))
        res, payload = run_json("doctor", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0)
        self.assertGreaterEqual(len(payload["worktrees"]), 2)

    def test_doctor_human_output(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        res = run_cli("doctor", "--repo", str(repo))
        self.assertEqual(res.returncode, 0)
        for token in ("repo:", "board: OK", "rejected:", "git:", "worktrees:"):
            self.assertIn(token, res.stdout)

    def test_doctor_reports_non_git_directory(self) -> None:
        plain = self.base / "plain"
        plain.mkdir()
        if git_toplevel(plain) is not None:  # pragma: no cover - depends on the host temp dir
            self.skipTest("temp dir is inside a git repository")
        res, payload = run_json("doctor", "--repo", str(plain), "--json")
        self.assertEqual(res.returncode, 1)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["git"]["is_repo"])
        self.assertEqual(norm(payload["repo"]), norm(plain))
        self.assertTrue(any("not inside a git repository" in msg for msg in payload["problems"]))

    def test_doctor_rejects_missing_repo_path(self) -> None:
        res, payload = run_json("doctor", "--repo", str(self.base / "nope"), "--json")
        self.assertEqual(res.returncode, 2)
        self.assertIn("--repo", payload["error"])


class TestDiffSummary(MagentCliTestCase):
    def test_diff_summary_empty_repo(self) -> None:
        repo = self.make_repo(commit=False)
        res, payload = run_json("diff-summary", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIsNone(payload["base"])
        self.assertEqual(payload["status_lines"], [])
        self.assertEqual(payload["diff_stat_lines"], [])

    def test_diff_summary_includes_staged_files_before_first_commit(self) -> None:
        repo = self.make_repo(commit=False)
        (repo / "README.md").write_text("staged\n", encoding="utf-8")
        git(repo, "add", "README.md")
        res, payload = run_json("diff-summary", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIsNone(payload["base"])
        self.assertIn("A  README.md", payload["status_lines"])
        self.assertTrue(any("README.md" in line for line in payload["diff_stat_lines"]))

    def test_diff_summary_handles_absolute_path_with_spaces_and_unicode(self) -> None:
        repo = self.make_repo("中文 repo")
        folder = repo / "空间 dir"
        folder.mkdir()
        target = folder / "HEAD"
        target.write_text("staged\n", encoding="utf-8")
        git(repo, "add", "--", str(target))
        (repo / "README.md").write_text("unrelated\n", encoding="utf-8")
        res, payload = run_json("diff-summary", str(target), "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["changed_paths"], 1)
        self.assertTrue(any("HEAD" in line for line in payload["diff_stat_lines"]))
        self.assertFalse(any("README.md" in line for line in payload["diff_stat_lines"]))

    def test_diff_summary_handles_path_named_like_option(self) -> None:
        repo = self.make_repo()
        (repo / "--json").write_text("staged\n", encoding="utf-8")
        git(repo, "add", "--", "--json")
        res, payload = run_json("diff-summary", "--repo", str(repo), "--json", "--", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["status_lines"], ["A  --json"])
        self.assertTrue(any("--json" in line for line in payload["diff_stat_lines"]))

    def test_diff_summary_is_bounded_and_compact(self) -> None:
        repo = self.make_repo()
        (repo / "README.md").write_text("v2\n", encoding="utf-8")
        (repo / "extra.txt").write_text("new\n", encoding="utf-8")
        res, payload = run_json("diff-summary", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["limit"], 40)
        self.assertLessEqual(len(payload["lines"]), 40)
        self.assertFalse(payload["truncated"])
        self.assertTrue(any("README.md" in line for line in payload["status_lines"]))
        self.assertTrue(any("extra.txt" in line for line in payload["status_lines"]))
        self.assertTrue(any("README.md" in line for line in payload["diff_stat_lines"]))
        self.assertEqual(payload["base"], "HEAD")

    def test_diff_summary_respects_limit_and_marks_truncation(self) -> None:
        repo = self.make_repo()
        for i in range(6):
            (repo / f"f{i}.txt").write_text("x\n", encoding="utf-8")
        res, payload = run_json("diff-summary", "--repo", str(repo), "--limit", "2", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(payload["lines"]), 2)
        self.assertTrue(payload["truncated"])
        self.assertIn("omitted", payload["lines"][-1])
        self.assertGreater(payload["omitted_lines"], 0)
        self.assertLessEqual(len(payload["status_lines"]), 2)
        self.assertLessEqual(len(payload["diff_stat_lines"]), 2)
        self.assertGreater(payload["status_omitted_lines"], 0)
        self.assertGreaterEqual(payload["diff_omitted_lines"], 0)

    def test_diff_summary_human_output_stays_within_limit(self) -> None:
        repo = self.make_repo()
        (repo / "README.md").write_text("v2\n", encoding="utf-8")
        res = run_cli("diff-summary", "--repo", str(repo), "--limit", "6")
        self.assertEqual(res.returncode, 0)
        lines = res.stdout.splitlines()
        self.assertLessEqual(len(lines), 6)
        self.assertIn("# git status --short", res.stdout)
        self.assertIn("# git diff --stat", res.stdout)

    def test_diff_summary_path_filter(self) -> None:
        repo = self.make_repo()
        sub = repo / "sub"
        sub.mkdir()
        (sub / "a.txt").write_text("a\n", encoding="utf-8")
        (repo / "README.md").write_text("v2\n", encoding="utf-8")
        res, payload = run_json("diff-summary", "sub", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["path"], "sub")
        self.assertGreaterEqual(len(payload["status_lines"]), 1)
        self.assertFalse(any("README.md" in line for line in payload["status_lines"]))

    def test_diff_summary_base_ref(self) -> None:
        repo = self.make_repo()
        (repo / "README.md").write_text("v2\n", encoding="utf-8")
        git(repo, "commit", "-am", "second")
        (repo / "README.md").write_text("v3\n", encoding="utf-8")
        res, payload = run_json("diff-summary", "--repo", str(repo), "--base", "HEAD~1", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["base"], "HEAD~1")
        self.assertTrue(any("README.md" in line for line in payload["diff_stat_lines"]))

    def test_diff_summary_clean_repo(self) -> None:
        repo = self.make_repo()
        res, payload = run_json("diff-summary", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["status_lines"], [])
        self.assertEqual(payload["changed_paths"], 0)
        self.assertIn("(clean)", " ".join(payload["lines"]))

    def test_diff_summary_rejects_non_git_directory(self) -> None:
        plain = self.base / "plain-diff"
        plain.mkdir()
        if git_toplevel(plain) is not None:  # pragma: no cover - depends on the host temp dir
            self.skipTest("temp dir is inside a git repository")
        res, payload = run_json("diff-summary", "--repo", str(plain), "--json")
        self.assertEqual(res.returncode, 2)
        self.assertFalse(payload["ok"])
        self.assertIn("not a git repository", payload["error"])

    def test_diff_summary_rejects_bad_base_ref(self) -> None:
        repo = self.make_repo()
        res, payload = run_json("diff-summary", "--repo", str(repo), "--base", "no/such/ref", "--json")
        self.assertEqual(res.returncode, 2)
        self.assertFalse(payload["ok"])


class TestFlagPlacementAndRepoResolution(MagentCliTestCase):
    def test_parse_errors_are_json_at_each_flag_level(self) -> None:
        cases = (
            (("--json",), "command"),
            (("--json", "unknown"), "invalid choice"),
            (("board", "--json", "append"), "--owner"),
            (("board", "show", "--limit", "bad", "--json"), "--limit"),
        )
        for argv, message in cases:
            with self.subTest(argv=argv):
                res, payload = run_json(*argv)
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertFalse(payload["ok"])
                self.assertIn(message, payload["error"])

    def test_json_flag_accepted_at_group_level(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        res, payload = run_json("board", "--json", "show", "--repo", str(repo))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(payload["ok"])
        self.assertIn("lines", payload)

    def test_json_flag_accepted_before_subcommand(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        res, payload = run_json("--json", "reject", "list", "--repo", str(repo))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["count"], 0)

    def test_no_repo_never_falls_back_to_script_repository(self) -> None:
        plain = self.base / "plain-default"
        plain.mkdir()
        if git_toplevel(plain) is not None:  # pragma: no cover - depends on the host temp dir
            self.skipTest("temp dir is inside a git repository")
        if git_toplevel(ROOT) is None:  # pragma: no cover - workspace is expected to be a repo
            self.skipTest("workspace is not a git repository")
        res, payload = run_json("doctor", "--json", cwd=plain)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(norm(payload["repo"]), norm(plain))
        self.assertNotEqual(norm(payload["repo"]), norm(ROOT))
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["git"]["is_repo"])
        self.assertTrue(payload["problems"])
        self.assertFalse((plain / ".agent").exists())

    def test_write_commands_refuse_non_git_cwd(self) -> None:
        plain = self.base / "plain-write"
        plain.mkdir()
        if git_toplevel(plain) is not None:  # pragma: no cover - depends on the host temp dir
            self.skipTest("temp dir is inside a git repository")
        cases = (
            (("board", "init", "--json"), "git repository"),
            (
                ("board", "append", "--owner", "TeamLead", "--text", "hello", "--json"),
                "git repository",
            ),
            (
                (
                    "reject", "add", "--id", "R-001", "--title", "t",
                    "--location", "x.py", "--reason", "r", "--json",
                ),
                "git repository",
            ),
        )
        for argv, message in cases:
            with self.subTest(argv=argv):
                res, payload = run_json(*argv, cwd=plain)
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertFalse(payload["ok"])
                self.assertIn(message, payload["error"])
        self.assertFalse((plain / ".agent").exists())
        self.assertEqual(list(plain.iterdir()), [])

    def test_default_repo_prefers_cwd_repository(self) -> None:
        repo = self.make_repo()
        self.init_board(repo)
        res, payload = run_json("board", "show", "--json", cwd=repo)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(norm(payload["path"]), norm(self.board_path(repo)))

    def template_rejected_example(self) -> str:
        """Pull the standard `### [R-01] ...` example straight out of the reference doc."""
        doc = ROOT / "skill/multi-agent-orchestrator/references/meeting_room_templates.md"
        block: list[str] = []
        inside = False
        for line in doc.read_text(encoding="utf-8").splitlines():
            if line.startswith("```"):
                if inside and any("### [R-01]" in item for item in block):
                    return "\n".join(block).strip() + "\n"
                inside = not inside
                if not inside:
                    block = []
                continue
            if inside:
                block.append(line)
        self.fail("`### [R-01]` example block missing from meeting_room_templates.md")

    def seeded_ledger(self, repo: Path, extra: str) -> Path:
        """Create the real ledger via `reject add`, then append `extra` to it."""
        res, _ = run_json(
            "reject", "add", "--repo", str(repo), "--id", "R-00",
            "--title", "seed", "--location", "x.py", "--reason", "seed reason", "--json",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        ledgers = [p for p in (repo / ".agent").glob("*.md") if p.name != "BOARD.md"]
        self.assertEqual(len(ledgers), 1, ledgers)
        ledger = ledgers[0]
        ledger.write_text(ledger.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + extra, encoding="utf-8")
        return ledger

    def test_meeting_room_template_example_parses_as_rejected_entry(self) -> None:
        example = self.template_rejected_example()
        self.assertIn("### [R-01]", example)
        for key in ("- recorded:", "- location:", "- reason:", "- reopen:"):
            self.assertIn(key, example)

        repo = self.make_repo()
        self.init_board(repo)
        self.seeded_ledger(repo, example)

        res, payload = run_json("reject", "list", "--repo", str(repo), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(payload["count"], 2)
        entries = {entry["id"]: entry for entry in payload["entries"]}
        self.assertIn("R-01", entries)
        entry = entries["R-01"]
        self.assertIn("被否决的方案简述", entry["title"])
        self.assertIn("文件路径", entry["location"])
        self.assertIn("实测问题", entry["reason"])
        self.assertTrue(entry["reopen"])

    def test_meeting_room_template_example_blocks_duplicate_reject_add(self) -> None:
        example = self.template_rejected_example()
        repo = self.make_repo()
        self.init_board(repo)
        ledger = self.seeded_ledger(repo, example)
        before = ledger.read_text(encoding="utf-8")

        res, payload = run_json(
            "reject", "add", "--repo", str(repo), "--id", "R-01", "--title", "dup",
            "--location", "y.py", "--reason", "dup reason", "--json",
        )
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertFalse(payload["ok"])
        self.assertIn("R-01", payload["error"])
        self.assertEqual(ledger.read_text(encoding="utf-8"), before)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
