"""Zero-token, windowless daily git fast-forward updater for multi-agent-mcp.

Designed to be launched by `pythonw.exe` via Windows Task Scheduler (or cron on POSIX)
so it never flashes a console window and never touches uncommitted work or non-main branches.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_LOG_LINES = 200
DEFAULT_REMOTE = "origin"
DEFAULT_BRANCH = "main"


def _no_window_kwargs() -> dict[str, Any]:
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


def _run_git(args: list[str], repo_dir: Path, timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        env=env,
        **_no_window_kwargs(),
    )


def append_log(log_path: Path, message: str, *, max_lines: int = MAX_LOG_LINES) -> None:
    """Append a timestamped entry and keep only the latest `max_lines` lines."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {message.strip()}"
    existing: list[str] = []
    if log_path.exists():
        try:
            existing = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            existing = []
    existing.append(line)
    trimmed = existing[-max_lines:] if max_lines > 0 else existing
    log_path.write_text("\n".join(trimmed) + "\n", encoding="utf-8")


def run_auto_update(
    repo_dir: Path,
    *,
    remote: str = DEFAULT_REMOTE,
    branch: str = DEFAULT_BRANCH,
    log_path: Path | None = None,
) -> tuple[int, str]:
    """Safely fast-forward `repo_dir` on `branch` if tracked files are clean.

    Returns (exit_code, status_message). Non-fatal skips return exit code 0.
    """
    repo_dir = repo_dir.resolve()
    target_log = log_path or (repo_dir / ".state" / "auto_update.log")

    def _finish(code: int, msg: str) -> tuple[int, str]:
        try:
            append_log(target_log, msg)
        except OSError:
            pass
        return code, msg

    if not (repo_dir / ".git").exists():
        return _finish(1, f"ERROR: not a git repository: {repo_dir}")

    # 1. Verify current branch matches target branch
    cur_branch_res = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_dir, timeout=15.0)
    if cur_branch_res.returncode != 0:
        err = (cur_branch_res.stderr or cur_branch_res.stdout).strip()
        return _finish(1, f"ERROR: failed to detect current branch: {err}")
    cur_branch = cur_branch_res.stdout.strip()
    if cur_branch != branch:
        return _finish(0, f"SKIP: current branch is '{cur_branch}' (expected '{branch}').")

    # 2. Ignore untracked files such as local .agent/ state
    status_res = _run_git(["status", "--porcelain", "--untracked-files=no"], repo_dir, timeout=15.0)
    if status_res.returncode != 0:
        err = (status_res.stderr or status_res.stdout).strip()
        return _finish(1, f"ERROR: git status failed: {err}")
    if status_res.stdout.strip():
        return _finish(0, "SKIP: working tree has uncommitted changes.")

    # 3. Fetch remote ref quietly
    fetch_res = _run_git(["fetch", "--quiet", remote, branch], repo_dir, timeout=60.0)
    if fetch_res.returncode != 0:
        err = (fetch_res.stderr or fetch_res.stdout).strip()
        return _finish(1, f"ERROR: git fetch {remote}/{branch} failed: {err}")

    # 4. Compare local HEAD with remote ref
    local_res = _run_git(["rev-parse", "HEAD"], repo_dir, timeout=15.0)
    remote_res = _run_git(["rev-parse", f"{remote}/{branch}"], repo_dir, timeout=15.0)
    if local_res.returncode != 0 or remote_res.returncode != 0:
        return _finish(1, "ERROR: failed to resolve HEAD or remote tracking ref.")

    local_sha = local_res.stdout.strip()
    remote_sha = remote_res.stdout.strip()
    if local_sha == remote_sha:
        return _finish(0, f"UP_TO_DATE: {branch} @ {local_sha[:7]}")

    # 5. Fast-forward only pull (never force or create merge commits)
    pull_res = _run_git(["pull", "--ff-only", remote, branch], repo_dir, timeout=60.0)
    if pull_res.returncode != 0:
        err = (pull_res.stderr or pull_res.stdout).strip().splitlines()
        summary = err[-1] if err else "non-fast-forward or pull error"
        return _finish(1, f"ERROR: git pull --ff-only failed ({local_sha[:7]} -> {remote_sha[:7]}): {summary}")

    return _finish(
        0,
        f"UPDATED: {branch} {local_sha[:7]} -> {remote_sha[:7]} (reload MCP server to apply).",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Windowless daily git fast-forward updater for multi-agent-mcp.")
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Path to the multi-agent-mcp git repository (default: parent of scripts/).",
    )
    parser.add_argument("--remote", default=DEFAULT_REMOTE, help="Git remote name (default: origin).")
    parser.add_argument("--branch", default=DEFAULT_BRANCH, help="Git branch name (default: main).")
    args = parser.parse_args(argv)
    code, _ = run_auto_update(args.repo, remote=args.remote, branch=args.branch)
    return code


if __name__ == "__main__":
    sys.exit(main())
