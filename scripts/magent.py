#!/usr/bin/env python3
"""magent - the minimal, composable CLI layer for multi-agent meetings.

Design goals:
  * pure Python standard library, zero third-party dependencies;
  * every command supports ``--help`` and ``--json``;
  * deterministic, bounded output (token friendly for team leads);
  * preset queries only read defaults and optional MULTI_AGENT_PRESETS_FILE.

Commands:
  doctor        check .agent/BOARD.md, .agent/rejected.md, git status, worktrees
  preset        list | show ROLE
  board         board init | show [--limit N] | append --owner ROLE --text MSG
  reject        reject add --id ID --title T --location L --reason R [--reopen C] | list
  diff-summary  compact ``git status --short`` + ``git diff --stat`` (<= 40 lines)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dispatcher.credentials import _redact_credentials


AGENT_DIRNAME = ".agent"
BOARD_FILENAME = "BOARD.md"
REJECTED_FILENAME = "rejected.md"

DEFAULT_BOARD_LIMIT = 60
DEFAULT_BOARD_ARCHIVE_KEEP = 10
DEFAULT_DIFF_LIMIT = 40
MAX_BOARD_TEXT = 200
GIT_TIMEOUT = 30

STATUS_PREVIEW_LINES = 10
REJECT_KEYS = ("location", "reason", "reopen", "recorded")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_HEAD_RE = re.compile(r"^\[(?P<id>[^\]]+)\]\s*(?P<title>.*)$")
_BOARD_STAMP_TAG_RE = re.compile(r"^\[\d{4}\s+\d{2}:\d{2}\]\s*")
_BOARD_LOG_LINE_RE = re.compile(r"^(?:-\s+)?\[[^\[\]\s]+\]\[\d{4}\s+\d{2}:\d{2}\]\s+")

BOARD_TEMPLATE = """# 协作白板 (BOARD)

## 用户原话（逐字引用，只读禁改）
> <在此粘贴用户原话，禁止改写>

## Team Lead 假设（待验证，Worker 须先证伪/证实）
- [H1] 待填

## 目标契约（可选占位，来自 `/define-goal`；明确任务可省略）
- 成果（交付物）：待填
- 验证证据与阈值（验收证据、通过门槛及是否需用户确认）：待填
- Non-goals（本次不做的事项）：待填
- 止损触发（停止条件与交接动作）：待填

## 冻结契约与所有权
- **阶段**：`scaffold`（搭架子） / `converge`（收敛微调）
- 冻结契约项（冻结后除主写方外只读）：待填
- 所有权（文件 / 目录 → 唯一写者）：待填
- **客观验收命令**：待填

## 当前状态与下一步
- 当前状态：待填
- 下一步：待填

## 会议室对齐记录
- [TeamLead][0000 00:00] 白板由 `magent board init` 初始化
"""

REJECT_TEMPLATE = """# 驳回记录 (rejected)

> 由 `magent reject add` 追加；既有条目只读，不得手工改写。
"""


class CliError(Exception):
    """User-facing failure (bad input or missing prerequisite)."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


# --------------------------------------------------------------------------- #
# small utilities
# --------------------------------------------------------------------------- #
def _force_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # pragma: no cover - very old / non standard streams
            pass


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _write_text(path: Path, text: str) -> None:
    """Write UTF-8 with LF newlines (no CRLF on Windows)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("%m%d %H:%M")


def _dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _positive_int(value: int, flag: str) -> int:
    if value is None:
        raise CliError(f"{flag} requires an integer value")
    if value < 1:
        raise CliError(f"{flag} must be >= 1 (got {value})")
    return value


def _single_line(value: str, flag: str, *, limit: int | None = None) -> str:
    text = (value or "").strip()
    if not text:
        raise CliError(f"{flag} must not be empty")
    if len(text.splitlines()) > 1:
        raise CliError(f"{flag} must be a single line")
    if limit is not None and len(text) > limit:
        raise CliError(f"{flag} too long: {len(text)} chars > {limit} limit")
    return text


# --------------------------------------------------------------------------- #
# git helpers
# --------------------------------------------------------------------------- #
def _git(repo: Path, *args: str) -> subprocess.CompletedProcess | None:
    """Run git; return None when git is unavailable or times out."""
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(repo),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _git_out(repo: Path, *args: str) -> str | None:
    proc = _git(repo, *args)
    if proc is None or proc.returncode != 0:
        return None
    return proc.stdout


def _git_toplevel(path: Path) -> Path | None:
    out = _git_out(path, "rev-parse", "--show-toplevel")
    if not out:
        return None
    out = out.strip()
    return Path(out) if out else None


def _default_repo() -> Path:
    """cwd's git root, else this script's git root, else cwd."""
    cwd = Path.cwd()
    top = _git_toplevel(cwd)
    if top is not None:
        return top
    return cwd


def _resolve_repo(args: argparse.Namespace) -> Path:
    raw = getattr(args, "repo", None)
    if raw:
        repo = Path(raw).expanduser()
        if not repo.is_dir():
            raise CliError(f"--repo is not a directory: {repo}")
        return repo.resolve()
    return _default_repo()


def _require_git_repo(repo: Path, action: str) -> None:
    """Refuse implicit writes when `repo` is not inside a git repository.

    The cwd is never silently swapped for this script's own source repo: if the
    caller is outside any repository, writes are rejected instead.
    """
    if _git_toplevel(repo) is None:
        raise CliError(
            f"refusing to {action} outside a git repository: {repo} "
            "(pass --repo pointing at a git repository)"
        )


# --------------------------------------------------------------------------- #
# .agent paths
# --------------------------------------------------------------------------- #
def _board_path(repo: Path) -> Path:
    return repo / AGENT_DIRNAME / BOARD_FILENAME


def _rejected_path(repo: Path) -> Path:
    return repo / AGENT_DIRNAME / REJECTED_FILENAME


def _parse_rejected(text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("### "):
            match = _HEAD_RE.match(line[4:].strip())
            if match:
                current = {"id": match.group("id").strip(), "title": match.group("title").strip()}
                entries.append(current)
            else:
                current = None
            continue
        if current is not None and line.startswith("- ") and ":" in line:
            key, _, value = line[2:].partition(":")
            key = key.strip().lower()
            if key in REJECT_KEYS:
                current[key] = value.strip()
    for entry in entries:
        for key in ("id", "title", *REJECT_KEYS):
            entry.setdefault(key, "")
    return entries


# --------------------------------------------------------------------------- #
# preset
# --------------------------------------------------------------------------- #
def cmd_preset(args: argparse.Namespace, json_out: bool) -> int:
    from dispatcher.presets import load_presets

    presets, warnings = load_presets()
    role = args.role if args.preset_action == "show" else None
    if role is not None and role not in presets:
        raise CliError(f"unknown preset role (choose from {', '.join(presets)})")
    if json_out:
        data = {"presets": presets} if role is None else {"role": role, **presets[role]}
        print(_dump({"ok": True, **data, "warnings": warnings}))
        return 0

    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if role is None:
        for name, preset in presets.items():
            print(f"{name:14} {preset['worker']:9} {preset['tier']}  {preset['sandbox_mode']}")
    else:
        print(f"role: {role}")
        for key, value in presets[role].items():
            print(f"{key}: {value}")
    return 0


# --------------------------------------------------------------------------- #
# doctor
# --------------------------------------------------------------------------- #
def cmd_doctor(args: argparse.Namespace, json_out: bool) -> int:
    repo = _resolve_repo(args)
    board = _board_path(repo)
    rejected = _rejected_path(repo)
    problems: list[str] = []
    warnings: list[str] = []

    board_info: dict[str, object] = {"path": str(board), "exists": board.exists()}
    if board.exists():
        text = _read_text(board)
        board_info["lines"] = len(text.splitlines())
        board_info["chars"] = len(text)
    else:
        board_info["lines"] = 0
        problems.append(f"missing {AGENT_DIRNAME}/{BOARD_FILENAME} (run `magent board init`)")

    rejected_info: dict[str, object] = {"path": str(rejected), "exists": rejected.exists()}
    if rejected.exists():
        rejected_info["entries"] = len(_parse_rejected(_read_text(rejected)))
    else:
        rejected_info["entries"] = 0
        warnings.append(f"missing {AGENT_DIRNAME}/{REJECTED_FILENAME} (run `magent reject add ...`)")

    git_info: dict[str, object] = {
        "available": True,
        "is_repo": False,
        "toplevel": None,
        "branch": None,
        "dirty": None,
        "status_preview": [],
    }
    worktrees: list[str] = []

    if _git(repo, "--version") is None:
        git_info["available"] = False
        problems.append("git executable not found")
    else:
        top = _git_toplevel(repo)
        if top is None:
            problems.append(f"{repo} is not inside a git repository")
        else:
            git_info["is_repo"] = True
            git_info["toplevel"] = str(top)
            branch = _git_out(repo, "rev-parse", "--verify", "--abbrev-ref", "HEAD")
            if branch is None:
                branch = _git_out(repo, "symbolic-ref", "--quiet", "--short", "HEAD")
            git_info["branch"] = branch.strip() if branch else None
            status = _git_out(repo, "status", "--short")
            if status is None:
                problems.append("`git status --short` failed")
            else:
                lines = [line for line in status.splitlines() if line.strip()]
                git_info["dirty"] = len(lines)
                git_info["status_preview"] = lines[:STATUS_PREVIEW_LINES]
                if len(lines) > STATUS_PREVIEW_LINES:
                    git_info["status_truncated"] = len(lines) - STATUS_PREVIEW_LINES
            wt = _git_out(repo, "worktree", "list")
            if wt:
                worktrees = [line.rstrip() for line in wt.splitlines() if line.strip()]

    payload = {
        "ok": not problems,
        "repo": str(repo),
        "board": board_info,
        "rejected": rejected_info,
        "git": git_info,
        "worktrees": worktrees,
        "problems": problems,
        "warnings": warnings,
    }

    if json_out:
        print(_dump(payload))
        return 1 if problems else 0

    print(f"repo: {repo}")
    state = "OK" if board_info["exists"] else "MISSING"
    print(f"board: {state} ({board_info['lines']} lines) -> {board}")
    rstate = "OK" if rejected_info["exists"] else "MISSING"
    print(f"rejected: {rstate} ({rejected_info['entries']} entries) -> {rejected}")
    if not git_info["available"]:
        print("git: NOT FOUND")
    elif not git_info["is_repo"]:
        print("git: NOT A REPOSITORY")
    else:
        print(
            f"git: branch={git_info['branch']} dirty={git_info['dirty']} "
            f"toplevel={git_info['toplevel']}"
        )
        for line in git_info["status_preview"]:  # type: ignore[union-attr]
            print(f"  {line}")
        if git_info.get("status_truncated"):
            print(f"  ... ({git_info['status_truncated']} more changed paths)")
    print(f"worktrees: {len(worktrees)}")
    for line in worktrees:
        print(f"  {line}")
    for msg in warnings:
        print(f"WARN: {msg}")
    for msg in problems:
        print(f"PROBLEM: {msg}")
    return 1 if problems else 0


# --------------------------------------------------------------------------- #
# board
# --------------------------------------------------------------------------- #
def cmd_board_init(args: argparse.Namespace, json_out: bool) -> int:
    repo = _resolve_repo(args)
    _require_git_repo(repo, "initialise a board")
    board = _board_path(repo)
    created = False
    if not board.exists():
        _write_text(board, BOARD_TEMPLATE)
        created = True
    payload = {
        "ok": True,
        "path": str(board),
        "created": created,
        "lines": len(_read_text(board).splitlines()),
    }
    if json_out:
        print(_dump(payload))
        return 0
    verb = "created" if created else "already present"
    print(f"board {verb}: {board} ({payload['lines']} lines)")
    return 0


def cmd_board_show(args: argparse.Namespace, json_out: bool) -> int:
    repo = _resolve_repo(args)
    limit = _positive_int(args.limit, "--limit")
    board = _board_path(repo)
    if not board.exists():
        raise CliError(f"missing {AGENT_DIRNAME}/{BOARD_FILENAME} at {board} (run `magent board init`)")

    all_lines = _read_text(board).splitlines()
    total = len(all_lines)
    shown = all_lines[-limit:] if total > limit else all_lines
    truncated = total > len(shown)
    payload = {
        "ok": True,
        "path": str(board),
        "limit": limit,
        "total_lines": total,
        "shown_lines": len(shown),
        "truncated": truncated,
        "omitted_lines": total - len(shown),
        "lines": shown,
    }
    if json_out:
        print(_dump(payload))
        return 0
    note = f"showing last {len(shown)}/{total}" if truncated else f"{total} lines"
    print(f"# board: {board} ({note})")
    if truncated:
        print(f"# ... {total - len(shown)} earlier lines omitted (use --limit to widen)")
    for line in shown:
        print(line)
    return 0


def _strip_redundant_board_prefix(text: str, owner: str) -> str:
    """Strip redundant leading [owner] or [MMDD HH:MM] tags from board append text."""
    owner_tags = {owner.lower(), "teamlead", "team-lead", "lead"}
    cleaned = text
    while True:
        m_ts = _BOARD_STAMP_TAG_RE.match(cleaned)
        if m_ts:
            cleaned = cleaned[m_ts.end():]
            continue
        if cleaned.startswith("["):
            end = cleaned.find("]")
            if end > 1 and cleaned[1:end].strip().lower() in owner_tags:
                cleaned = cleaned[end + 1:].lstrip()
                continue
        break
    return cleaned.strip() or text


def cmd_board_append(args: argparse.Namespace, json_out: bool) -> int:
    repo = _resolve_repo(args)
    _require_git_repo(repo, "append to a board")
    owner = _single_line(args.owner, "--owner")
    if any(ch in owner for ch in "[]"):
        raise CliError("--owner must not contain '[' or ']'")
    if any(ch.isspace() for ch in owner):
        raise CliError("--owner must not contain whitespace")
    raw_text = _single_line(args.text, "--text", limit=MAX_BOARD_TEXT)
    text = _redact_credentials(_strip_redundant_board_prefix(raw_text, owner))
    text = _single_line(text, "--text", limit=MAX_BOARD_TEXT)

    board = _board_path(repo)
    existed = board.exists()
    existing = _read_text(board) if existed else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    line = f"[{owner}][{_stamp()}] {text}"
    merged = existing + line + "\n"
    _write_text(board, merged)

    payload = {
        "ok": True,
        "path": str(board),
        "owner": owner,
        "text": text,
        "line": line,
        "chars": len(text),
        "created": not existed,
        "lines": len(merged.splitlines()),
    }
    if json_out:
        print(_dump(payload))
        return 0
    print(f"appended: {line}")
    return 0


def cmd_board_archive(args: argparse.Namespace, json_out: bool) -> int:
    repo = _resolve_repo(args)
    _require_git_repo(repo, "archive a board")
    keep = args.keep
    if keep < 0:
        raise CliError("--keep must be >= 0")

    board = _board_path(repo)
    if not board.exists():
        raise CliError(f"board not found: {board} (run `magent board init`)")

    lines = _read_text(board).splitlines()
    log_indices = [i for i, ln in enumerate(lines) if _BOARD_LOG_LINE_RE.match(ln)]
    if len(log_indices) <= keep:
        payload = {
            "ok": True,
            "path": str(board),
            "archived_count": 0,
            "kept_count": len(log_indices),
            "archive_path": None,
        }
        if json_out:
            print(_dump(payload))
            return 0
        print(f"nothing to archive ({len(log_indices)} log entries <= keep {keep})")
        return 0

    cut = len(log_indices) - keep
    to_archive_idx = set(log_indices[:cut])
    archived_lines = [lines[i] for i in log_indices[:cut]]
    remaining_lines = [ln for i, ln in enumerate(lines) if i not in to_archive_idx]

    archive_dir = repo / AGENT_DIRNAME / "archive"
    date_tag = datetime.now().strftime("%Y%m%d")
    archive_path = archive_dir / f"BOARD-{date_tag}.md"
    existing_arch = _read_text(archive_path) if archive_path.exists() else f"# BOARD Archive ({date_tag})\n\n"
    if existing_arch and not existing_arch.endswith("\n"):
        existing_arch += "\n"
    _write_text(archive_path, existing_arch + "\n".join(archived_lines) + "\n")
    _write_text(board, "\n".join(remaining_lines) + ("\n" if remaining_lines else ""))

    payload = {
        "ok": True,
        "path": str(board),
        "archived_count": len(archived_lines),
        "kept_count": keep,
        "archive_path": str(archive_path),
        "remaining_lines": len(remaining_lines),
    }
    if json_out:
        print(_dump(payload))
        return 0
    print(f"archived {len(archived_lines)} entries -> {archive_path} (kept {keep})")
    return 0


# --------------------------------------------------------------------------- #
# reject
# --------------------------------------------------------------------------- #
def cmd_reject_add(args: argparse.Namespace, json_out: bool) -> int:
    repo = _resolve_repo(args)
    _require_git_repo(repo, "record a rejected entry")
    entry_id = _single_line(args.id, "--id")
    if not _ID_RE.match(entry_id):
        raise CliError("--id must match [A-Za-z0-9][A-Za-z0-9._-]*")
    title = _redact_credentials(_single_line(args.title, "--title"))
    location = _redact_credentials(_single_line(args.location, "--location"))
    reason = _redact_credentials(_single_line(args.reason, "--reason"))
    reopen = _redact_credentials(_single_line(args.reopen, "--reopen")) if args.reopen else ""

    path = _rejected_path(repo)
    existing = _read_text(path) if path.exists() else REJECT_TEMPLATE
    if entry_id in {entry["id"] for entry in _parse_rejected(existing)}:
        raise CliError(f"reject id already recorded: {entry_id}")

    entry = {
        "id": entry_id,
        "title": title,
        "location": location,
        "reason": reason,
        "reopen": reopen,
        "recorded": _stamp(),
    }
    block = [
        f"### [{entry_id}] {title}",
        f"- recorded: {entry['recorded']}",
        f"- location: {location}",
        f"- reason: {reason}",
    ]
    if reopen:
        block.append(f"- reopen: {reopen}")
    block.append("")

    if existing and not existing.endswith("\n"):
        existing += "\n"
    if existing and not existing.endswith("\n\n"):
        existing += "\n"
    _write_text(path, existing + "\n".join(block) + "\n")

    payload = {"ok": True, "path": str(path), "entry": entry, "count": len(_parse_rejected(_read_text(path)))}
    if json_out:
        print(_dump(payload))
        return 0
    print(f"recorded [{entry_id}] {title} -> {path}")
    return 0


def cmd_reject_list(args: argparse.Namespace, json_out: bool) -> int:
    repo = _resolve_repo(args)
    path = _rejected_path(repo)
    exists = path.exists()
    entries = _parse_rejected(_read_text(path)) if exists else []
    payload = {"ok": True, "path": str(path), "exists": exists, "count": len(entries), "entries": entries}
    if json_out:
        print(_dump(payload))
        return 0
    if not entries:
        print(f"# no rejected entries ({path})")
        return 0
    print(f"# rejected entries: {len(entries)} ({path})")
    for entry in entries:
        parts = [f"[{entry['id']}] {entry['title']}", f"location: {entry['location']}", f"reason: {entry['reason']}"]
        if entry["reopen"]:
            parts.append(f"reopen: {entry['reopen']}")
        print(" | ".join(parts))
    return 0


# --------------------------------------------------------------------------- #
# diff-summary
# --------------------------------------------------------------------------- #
def _bounded(lines: list[str], limit: int) -> tuple[list[str], int]:
    """Trim to <= limit lines, keeping a single trailing omission marker."""
    if len(lines) <= limit:
        return lines, 0
    if limit == 1:
        return [f"... ({len(lines)} lines omitted)"], len(lines)
    kept = lines[: limit - 1]
    omitted = len(lines) - len(kept)
    return [*kept, f"... ({omitted} more lines omitted)"], omitted


def cmd_diff_summary(args: argparse.Namespace, json_out: bool) -> int:
    repo = _resolve_repo(args)
    limit = _positive_int(args.limit, "--limit")
    pathspec = args.path

    if _git(repo, "--version") is None:
        raise CliError("git executable not found")
    if _git_toplevel(repo) is None:
        raise CliError(f"not a git repository: {repo}")

    def _git_lines(*cmd: str) -> list[str] | None:
        proc = _git(repo, *cmd)
        if proc is None:
            return None
        if proc.returncode != 0:
            return None
        return [line.rstrip() for line in proc.stdout.splitlines() if line.strip()]

    paths = ("--", pathspec) if pathspec else ("--",)
    status_lines = _git_lines("status", "--short", *paths)
    if status_lines is None:
        raise CliError("`git status --short` failed")

    base = args.base
    if base is not None and (not base or base.startswith("-")):
        raise CliError("--base requires a Git ref")
    base_ref = base
    if base_ref is None and _git_out(repo, "rev-parse", "--verify", "HEAD") is not None:
        base_ref = "HEAD"
    diff_ref = base_ref
    if diff_ref is None:
        empty_tree = _git_out(repo, "hash-object", "-t", "tree", "--stdin")
        if not empty_tree:
            raise CliError("could not resolve Git's empty tree")
        diff_ref = empty_tree.strip()
    diff_lines = _git_lines("diff", "--stat", diff_ref, *paths)
    if diff_lines is None:
        raise CliError(f"`git diff --stat {base_ref or '(empty tree)'}` failed")

    composed: list[str] = []
    composed.append("# git status --short")
    composed.extend(status_lines or ["(clean)"])
    composed.append(f"# git diff --stat {base_ref or '(worktree)'}")
    composed.extend(diff_lines or ["(no tracked changes)"])

    shown, omitted = _bounded(composed, limit)
    status_shown, status_omitted = _bounded(status_lines, limit)
    diff_shown, diff_omitted = _bounded(diff_lines, limit)
    payload = {
        "ok": True,
        "repo": str(repo),
        "base": base_ref,
        "path": pathspec,
        "limit": limit,
        "status_lines": status_shown,
        "diff_stat_lines": diff_shown,
        "status_omitted_lines": status_omitted,
        "diff_omitted_lines": diff_omitted,
        "changed_paths": len(status_lines),
        "truncated": omitted > 0,
        "omitted_lines": omitted,
        "lines": shown,
    }
    if json_out:
        print(_dump(payload))
        return 0
    for line in shown:
        print(line)
    return 0


# --------------------------------------------------------------------------- #
# stats (batch telemetry)
# --------------------------------------------------------------------------- #
def _load_stored_tasks(state_dir: Path) -> dict[str, dict]:
    path = state_dir / "tasks.json"
    if not path.is_file():
        raise CliError(f"task store not found: {path} (use --state-dir or MULTI_AGENT_STATE_DIR)")
    try:
        data = json.loads(_read_text(path))
    except ValueError as exc:
        raise CliError(f"task store is not valid JSON: {path} ({exc})")
    if isinstance(data, dict) and isinstance(data.get("tasks"), dict):
        data = data["tasks"]
    if not isinstance(data, dict):
        raise CliError(f"unexpected task store layout: {path}")
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _fmt_ratio(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _fmt_secs(value: float | None) -> str:
    return "n/a" if value is None else f"{value}s"


def _resolve_state_dir(args: argparse.Namespace) -> Path:
    default_state = _resolve_repo(args) / ".state" if args.repo else ROOT_DIR / ".state"
    return Path(args.state_dir or os.environ.get("MULTI_AGENT_STATE_DIR") or default_state).expanduser()


def cmd_worktree_pr(args: argparse.Namespace, json_out: bool) -> int:
    """Preview committed changes from the merge base and optionally hand off to gh."""
    from dispatcher.report_parse import parse_ac_gate, parse_report

    repo = _resolve_repo(args)
    _require_git_repo(repo, "prepare a PR")
    branch = (_git_out(repo, "branch", "--show-current") or "").strip()
    if not branch:
        raise CliError("cannot determine current branch; check out a branch first")
    base = args.base
    if base.startswith("-") or _git_out(repo, "check-ref-format", "refs/heads/" + base) is None:
        raise CliError("invalid base branch")
    commit = _git_out(repo, "rev-parse", "--verify", "--end-of-options", f"refs/heads/{base}^{{commit}}")
    if not commit:
        commit = _git_out(repo, "rev-parse", "--verify", "--end-of-options", f"refs/remotes/origin/{base}^{{commit}}")
    if not commit:
        raise CliError(f"base branch not found: {base}")
    revision = commit.strip() + "...HEAD"
    status = _git_out(repo, "status", "--porcelain", "--untracked-files=normal")
    if status is None:
        raise CliError("cannot inspect working tree")
    if args.create and branch == base:
        raise CliError("cannot create a PR from the base branch")
    if args.create and status:
        raise CliError("cannot create a PR with a dirty working tree")
    names = _git_out(repo, "diff", "--name-only", "-z", revision, "--")
    stat = _git_out(repo, "diff", "--stat", revision, "--")
    if names is None or stat is None:
        raise CliError(f"cannot compare {branch} with {base}; check the merge base")
    files = names.rstrip("\0").split("\0") if names else []
    title = _single_line(args.title or branch, "--title")
    lines = ["## Summary", f"{title} (`{branch}` → `{base}`)", "", "## Changed files"]
    lines.extend([f"- `{path}`" for path in files] or ["No committed changes."])
    lines.extend(["", "## Diff stat", "```text", stat.rstrip(), "```"])
    task_info = None
    if args.task_id is not None:
        if not _ID_RE.fullmatch(args.task_id):
            raise CliError("invalid task id")
        task = _load_stored_tasks(_resolve_state_dir(args)).get(args.task_id)
        if task is None:
            raise CliError(f"task not found: {args.task_id}")
        report = parse_report(task.get("output")) or {}
        gate = task.get("ac_gate")
        if gate is None and task.get("status") != "running":
            gate = parse_ac_gate(task.get("output"), task.get("acceptance"))
        task_info = {"task_id": args.task_id, "status": task.get("status"),
                     "verdict": task.get("verdict") or report.get("status") or None, "ac_gate": gate}
        lines.extend(["", "## Task verification", "```json", _redact_credentials(_dump(task_info)), "```"])
    body = "\n".join(lines)
    result = {"ok": True, "dry_run": not args.create, "branch": branch, "base": base,
              "dirty": bool(status), "title": title, "body": body, "changed_files": files,
              "diff_stat": stat.rstrip(), "task": task_info, "draft": args.draft}
    if args.create:
        gh = shutil.which("gh")
        if not gh:
            raise CliError("gh not found; install GitHub CLI to create a PR")
        command = [gh, "pr", "create", "--base", base, "--title", title, "--body", body]
        if args.draft:
            command.append("--draft")
        try:
            proc = subprocess.run(command, cwd=repo, stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=120,
                                  env={**os.environ, "GH_PROMPT_DISABLED": "1"})
        except subprocess.TimeoutExpired:
            raise CliError("gh pr create timed out; check GitHub before retrying")
        if proc.returncode:
            raise CliError(f"gh pr create failed ({proc.returncode}): " + _redact_credentials(proc.stderr.strip()))
        result["url"] = proc.stdout.strip()
    if json_out:
        print(_redact_credentials(_dump(result)))
    elif args.create:
        print(result["url"])
    else:
        print("Dry run" + (" (dirty working tree; uncommitted changes excluded)" if status else ""))
        print(body)
    return 0


def cmd_stats(args: argparse.Namespace, json_out: bool) -> int:
    from dispatcher.usage import summarize_tasks_telemetry

    last = _positive_int(args.last, "--last")
    state_dir = _resolve_state_dir(args)
    task_map = _load_stored_tasks(state_dir)
    if args.task_ids:
        wanted = [t.strip() for t in args.task_ids.split(",") if t.strip()]
        if not wanted:
            raise CliError("--task-ids must list at least one id")
        missing = [t for t in wanted if t not in task_map]
        selected = [task_map[t] for t in wanted if t in task_map]
    else:
        missing = []
        selected = sorted(task_map.values(), key=lambda t: t.get("updated_at") or 0, reverse=True)[:last]
    summary = summarize_tasks_telemetry(selected)
    if missing:
        summary["missing_task_ids"] = missing
    payload = {"ok": True, "state_dir": str(state_dir), **summary}
    if json_out:
        print(_dump(payload))
        return 0
    s = summary
    print(
        f"tasks={s['total_tasks']} completed={s['completed']} failed={s['failed']} running={s['running']} "
        f"cancelled={s['cancelled']} interrupted={s['interrupted']} pass_rate={_fmt_ratio(s['pass_rate'])}"
    )
    print(f"revise: rounds_total={s['revise_rounds_total']} revised_tasks={s['revised_tasks_count']}")
    wall = s["end_to_end_wall_seconds"]
    print(
        f"time: end_to_end_wall={'n/a' if wall is None else f'{wall}s'} "
        f"sum_worker_elapsed={s['sum_worker_elapsed_seconds']}s"
    )
    print(
        f"latency: p50={_fmt_secs(s['p50_elapsed_seconds'])} p90={_fmt_secs(s['p90_elapsed_seconds'])} "
        f"N={s['elapsed_sample_count']}{' ref(N<20)' if s['percentile_low_sample_warning'] else ''} "
        f"timeouts={s['timeout_count']}"
    )
    for arm, a in s["by_arm"].items():
        print(
            f"  arm {arm}: n={a['count']} ok={a['completed']} pass={_fmt_ratio(a['pass_rate'])} "
            f"p50={_fmt_secs(a['p50_elapsed_seconds'])} p90={_fmt_secs(a['p90_elapsed_seconds'])} "
            f"timeouts={a['timeout_count']} cache={_fmt_ratio(a['cache_read_ratio'])} "
            f"revise={a['revise_rounds_total']}"
        )
    print(
        f"tokens: input={s['input_tokens_total']} cache_read={s['cache_read_tokens_total']} "
        f"cache_read_ratio={_fmt_ratio(s['cache_read_ratio'])} usage_missing={s['usage_missing_count']} "
        f"partial={s['partial_count']}"
    )
    cost = s["api_cost_usd_total"]
    print(
        f"api_cost_usd={'n/a' if cost is None else f'{cost:.4f}'} "
        f"(priced={s['cost_usd_tasks_count']} unknown={s['cost_unknown_count']}; subscription quota not included)"
    )
    for worker, bw in sorted(s["by_worker"].items()):
        print(
            f"  {worker}: tasks={bw['tasks']} ok={bw['completed']} fail={bw['failed']} "
            f"in={bw['input_tokens']} cache={bw['cache_read_tokens']} out={bw['output_tokens']} "
            f"elapsed={bw['elapsed_seconds']}s"
        )
    if missing:
        print(f"WARN: unknown task ids: {', '.join(missing)}")
    return 0


def cmd_why(args: argparse.Namespace, json_out: bool) -> int:
    from dispatcher.usage import is_timeout_task, normalize_usage

    if not _ID_RE.fullmatch(args.task_id):
        raise CliError("invalid task id")
    state_dir = _resolve_state_dir(args)
    task = _load_stored_tasks(state_dir).get(args.task_id)
    if task is None:
        raise CliError("task not found")

    def fields(record: object, keys: tuple[str, ...]) -> dict:
        if not isinstance(record, dict):
            return {}
        selected = {}
        for key in keys:
            value = record.get(key)
            if isinstance(value, (int, float)):
                selected[key] = value
            elif isinstance(value, str) and re.fullmatch(r"[\w./:@+-]{1,128}", value):
                selected[key] = _redact_credentials(value)
        return selected

    result = {"ok": True, "task_id": _redact_credentials(args.task_id)}
    result.update(fields(task, ("status", "worker", "model", "reasoning_effort", "rounds", "stage")))
    result["quota"] = fields(task.get("quota_guard"), (
        "level", "window", "resets_at", "remaining_percent", "balance", "currency",
        "requested_model", "effective_model", "requested_effort", "effective_effort",
        "auto_downgraded", "bypass",
    ))
    if task.get("quota_recovered"):
        result["quota"]["recovered"] = True
    result["fanout"] = fields(task.get("fanout"), ("decision", "running_count", "max_concurrent", "enforced"))
    audit = task.get("read_only_audit")
    if isinstance(audit, dict):
        paths = audit.get("violations")
        result["read_only_audit"] = fields(audit, ("status",))
        result["read_only_audit"]["violations"] = [
            _redact_credentials(path).replace("\r", "").replace("\n", " ")[:256]
            for path in (paths[:20] if isinstance(paths, list) else [])
            if isinstance(path, str)
        ]
    raw_usage = task.get("usage")
    usage = normalize_usage(raw_usage, result.get("worker") if isinstance(result.get("worker"), str) else None)
    result["usage"] = {key: usage[key] for key in ("input_total", "input_cached", "output", "steps", "cost_usd")}
    result["usage"].update(fields(raw_usage, ("repeat_nudges", "repeat_blocked", "tool_loop_stopped")))
    result["usage"].update(partial=bool(task.get("usage_partial")), missing=bool(task.get("usage_missing")))
    # Old records can contain arbitrary provider stderr in error. Emit a
    # cause from known failure categories without replaying that text.
    if task.get("status") == "cancelled":
        result["reason"] = "cancelled_by_user_or_orchestrator"
    elif task.get("status") == "interrupted":
        result["reason"] = "interrupted_round"
    elif is_timeout_task(task):
        result["reason"] = "timeout"
    elif task.get("error") or task.get("status") == "failed":
        result["reason"] = "worker_error"
    if json_out:
        print(_dump(result))
    else:
        for key, value in result.items():
            if key != "ok":
                print(f"{key}: {_dump(value) if isinstance(value, dict) else value}")
    return 0


# --------------------------------------------------------------------------- #
# argparse wiring
# --------------------------------------------------------------------------- #
def _add_common(parser: argparse.ArgumentParser, *, leaf: bool) -> None:
    """Add --json / --repo.

    Leaves use ``SUPPRESS`` defaults so a value given at the parent level
    (``magent --json board show``) survives the sub-parse.
    """
    default = argparse.SUPPRESS if leaf else False
    parser.add_argument(
        "--json",
        action="store_true",
        default=default,
        help="emit machine-readable JSON",
    )
    parser.add_argument(
        "--repo",
        metavar="PATH",
        default=argparse.SUPPRESS if leaf else None,
        help="repository root (default: cwd git root, else cwd; never this script's repo)",
    )


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliError(message)


def build_parser(*, json_errors: bool = False) -> argparse.ArgumentParser:
    parser_class = JsonArgumentParser if json_errors else argparse.ArgumentParser
    parser = parser_class(
        prog="magent",
        description="magent - minimal composable CLI for multi-agent meetings (stdlib only)",
    )
    _add_common(parser, leaf=False)
    parser.add_argument("--state-dir", metavar="PATH", help="task state directory")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    worktree = sub.add_parser("worktree", help="prepare a worktree handoff")
    pr = worktree.add_subparsers(dest="worktree_action", required=True).add_parser(
        "pr", help="preview a PR for committed changes, or create it with --create")
    _add_common(pr, leaf=True)
    pr.add_argument("--state-dir", default=argparse.SUPPRESS)
    pr.add_argument("--base", default="main")
    pr.add_argument("--title")
    pr.add_argument("--task-id")
    pr.add_argument("--draft", action="store_true")
    pr.add_argument("--create", action="store_true", help="invoke gh pr create from a clean branch")

    # doctor ---------------------------------------------------------------
    p_doctor = sub.add_parser(
        "doctor",
        help="check .agent/BOARD.md, .agent/rejected.md, git status and worktrees",
        description="Check .agent/BOARD.md, .agent/rejected.md, git status and git worktree list.",
    )
    _add_common(p_doctor, leaf=True)

    p_preset = sub.add_parser("preset", help="inspect worker role presets")
    _add_common(p_preset, leaf=True)
    preset_sub = p_preset.add_subparsers(dest="preset_action", required=True)
    p_list = preset_sub.add_parser("list", help="list worker roles")
    _add_common(p_list, leaf=True)
    p_show = preset_sub.add_parser("show", help="show resolved defaults for a role")
    _add_common(p_show, leaf=True)
    p_show.add_argument("role")

    # board ----------------------------------------------------------------
    p_board = sub.add_parser(
        "board",
        help="meeting board commands (init | show | append | archive)",
        description="Read, append, and archive the shared .agent/BOARD.md.",
    )
    _add_common(p_board, leaf=True)
    board_sub = p_board.add_subparsers(dest="board_action", metavar="ACTION")

    p_board_init = board_sub.add_parser(
        "init", help="create .agent/BOARD.md from the template (idempotent)"
    )
    _add_common(p_board_init, leaf=True)

    p_board_show = board_sub.add_parser("show", help="print the tail of .agent/BOARD.md")
    _add_common(p_board_show, leaf=True)
    p_board_show.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=DEFAULT_BOARD_LIMIT,
        help=f"max lines to print (default {DEFAULT_BOARD_LIMIT})",
    )

    p_board_append = board_sub.add_parser(
        "append", help="append `[ROLE][MMDD HH:MM] MSG` (MSG <= 200 chars)"
    )
    _add_common(p_board_append, leaf=True)
    p_board_append.add_argument("--owner", metavar="ROLE", required=True, help="role tag, e.g. codex")
    p_board_append.add_argument("--text", metavar="MSG", required=True, help="message, <= 200 chars")

    p_board_archive = board_sub.add_parser(
        "archive", help="move older `[ROLE][MMDD HH:MM]` lines into .agent/archive/BOARD-YYYYMMDD.md"
    )
    _add_common(p_board_archive, leaf=True)
    p_board_archive.add_argument(
        "--keep",
        metavar="N",
        type=int,
        default=DEFAULT_BOARD_ARCHIVE_KEEP,
        help=f"number of most recent log lines to keep in BOARD.md (default {DEFAULT_BOARD_ARCHIVE_KEEP})",
    )

    # reject ---------------------------------------------------------------
    p_reject = sub.add_parser(
        "reject",
        help="rejected-idea log commands (add | list)",
        description="Read and append .agent/rejected.md.",
    )
    _add_common(p_reject, leaf=True)
    reject_sub = p_reject.add_subparsers(dest="reject_action", metavar="ACTION")

    p_reject_add = reject_sub.add_parser("add", help="record a rejected idea / revert decision")
    _add_common(p_reject_add, leaf=True)
    p_reject_add.add_argument("--id", required=True, help="short unique id, e.g. R-001")
    p_reject_add.add_argument("--title", required=True, help="one-line title")
    p_reject_add.add_argument("--location", required=True, help="file/section the decision applies to")
    p_reject_add.add_argument("--reason", required=True, help="why it was rejected")
    p_reject_add.add_argument("--reopen", default=None, metavar="COND", help="condition to reopen")

    p_reject_list = reject_sub.add_parser("list", help="list recorded rejected entries")
    _add_common(p_reject_list, leaf=True)

    # diff-summary ---------------------------------------------------------
    p_diff = sub.add_parser(
        "diff-summary",
        help=f"compact `git status --short` + `git diff --stat` (<= {DEFAULT_DIFF_LIMIT} lines)",
        description="Compact change summary: `git status --short` plus `git diff --stat`, bounded.",
    )
    _add_common(p_diff, leaf=True)
    p_diff.add_argument("path", nargs="?", default=None, help="optional pathspec to narrow the summary")
    p_diff.add_argument("--base", metavar="REF", default=None, help="diff against REF (default: HEAD)")
    p_diff.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=DEFAULT_DIFF_LIMIT,
        help=f"max output lines (default {DEFAULT_DIFF_LIMIT})",
    )

    # stats ----------------------------------------------------------------
    p_stats = sub.add_parser(
        "stats",
        help="batch telemetry summary over stored tasks (pass rate, revise rounds, cache ratio, cost)",
        description="Aggregate task telemetry from the local task store (tasks.json).",
    )
    _add_common(p_stats, leaf=True)
    p_stats.add_argument("--last", metavar="N", type=int, default=10, help="most recent N tasks (default 10)")
    p_stats.add_argument("--task-ids", metavar="IDS", default=None, help="comma-separated task ids (overrides --last)")
    p_stats.add_argument(
        "--state-dir", metavar="PATH", default=None, help="task state dir (default: MULTI_AGENT_STATE_DIR or <repo>/.state)"
    )

    p_why = sub.add_parser("why", help="explain the latest recorded task round")
    _add_common(p_why, leaf=True)
    p_why.add_argument("task_id")
    p_why.add_argument("--state-dir", metavar="PATH", help="task state dir (default: MULTI_AGENT_STATE_DIR or .state)")

    return parser


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #
def _dispatch(args: argparse.Namespace, json_out: bool) -> int:
    command = args.command
    if command == "worktree":
        return cmd_worktree_pr(args, json_out)
    if command == "doctor":
        return cmd_doctor(args, json_out)
    if command == "preset":
        return cmd_preset(args, json_out)
    if command == "board":
        action = args.board_action
        if not action:
            raise CliError("board requires an action: init | show | append | archive")
        return {
            "init": cmd_board_init,
            "show": cmd_board_show,
            "append": cmd_board_append,
            "archive": cmd_board_archive,
        }[action](args, json_out)
    if command == "reject":
        action = args.reject_action
        if not action:
            raise CliError("reject requires an action: add | list")
        return {"add": cmd_reject_add, "list": cmd_reject_list}[action](args, json_out)
    if command == "diff-summary":
        return cmd_diff_summary(args, json_out)
    if command == "stats":
        return cmd_stats(args, json_out)
    if command == "why":
        return cmd_why(args, json_out)
    raise CliError(f"unknown command: {command}")


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    argv = sys.argv[1:] if argv is None else argv
    option_args = argv[:argv.index("--")] if "--" in argv else argv
    json_out = "--json" in option_args
    parser = build_parser(json_errors=json_out)
    try:
        args = parser.parse_args(argv)
        json_out = args.json
        if args.command is None:
            if json_out:
                raise CliError("a command is required")
            parser.print_help()
            return 0
        return _dispatch(args, json_out)
    except (CliError, OSError) as exc:
        if json_out:
            print(_dump({"ok": False, "error": str(exc)}))
        print(f"error: {exc}", file=sys.stderr)
        return exc.code if isinstance(exc, CliError) else 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
