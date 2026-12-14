"""Git worktree helpers for physical workspace isolation across parallel agents."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .workers.base import windows_no_window_kwargs


def _run_git(args: list[str], cwd: Path, *, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=", "-c", "core.hooksPath=", "-c", "core.attributesFile=", *args],
        cwd=str(cwd),
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1"},
        timeout=timeout,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        **windows_no_window_kwargs(),
    )


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", value.strip().lower()).strip("-.")
    return slug[:48] or "task"


def create_worktree(
    repo_path: str,
    worker: str,
    task_slug: str,
    base_branch: str | None = None,
    worktrees_root: str | None = None,
) -> dict[str, Any]:
    """Create an isolated git worktree and branch for a worker agent."""
    repo = Path(repo_path).resolve()
    if not repo.exists():
        raise ValueError(f"Repository path does not exist: {repo}")

    check = _run_git(["rev-parse", "--show-toplevel"], cwd=repo)
    if check.returncode != 0:
        raise RuntimeError(f"Not a git repository: {repo} ({check.stderr.strip()})")
    repo_root = Path(check.stdout.strip()).resolve()

    clean_worker = _slugify(worker)
    clean_slug = _slugify(task_slug)
    branch_name = f"agent/{clean_worker}/{clean_slug}"

    if worktrees_root:
        wt_base = Path(worktrees_root).resolve()
    else:
        # Place worktrees as a sibling folder (<repo>.worktrees) so they never pollute git status.
        wt_base = repo_root.parent / f"{repo_root.name}.worktrees"
    wt_base.mkdir(parents=True, exist_ok=True)
    wt_path = wt_base / f"{clean_worker}-{clean_slug}"

    if wt_path.exists():
        return {
            "created": False,
            "reused": True,
            "repo_root": str(repo_root),
            "worktree_path": str(wt_path),
            "branch": branch_name,
            "note": "Worktree directory already exists; reusing it.",
        }

    # Determine if branch already exists
    branch_check = _run_git(["show-ref", "--verify", f"refs/heads/{branch_name}"], cwd=repo_root)
    if branch_check.returncode == 0:
        cmd = ["worktree", "add", str(wt_path), branch_name]
    else:
        ref = base_branch.strip() if base_branch else "HEAD"
        cmd = ["worktree", "add", "-b", branch_name, str(wt_path), ref]

    res = _run_git(cmd, cwd=repo_root)
    if res.returncode != 0:
        raise RuntimeError(f"git worktree add failed: {res.stderr.strip() or res.stdout.strip()}")

    return {
        "created": True,
        "reused": False,
        "repo_root": str(repo_root),
        "worktree_path": str(wt_path),
        "branch": branch_name,
        "base_ref": base_branch or "HEAD",
    }


def inspect_worktree_diff(
    worktree_path: str,
    base_ref: str | None = None,
    max_diff_chars: int = 16000,
) -> dict[str, Any]:
    """Inspect git status, changed files, and unified diff inside a worktree."""
    wt = Path(worktree_path).resolve()
    if not wt.exists():
        raise ValueError(f"Worktree path does not exist: {wt}")

    branch_res = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=wt)
    status_res = _run_git(["status", "--short"], cwd=wt)

    diff_args = ["diff"]
    stat_args = ["diff", "--stat"]
    if base_ref:
        diff_args.append(base_ref)
        stat_args.append(base_ref)

    stat_res = _run_git(stat_args, cwd=wt)
    diff_res = _run_git(diff_args, cwd=wt)

    diff_text = diff_res.stdout
    truncated = False
    if len(diff_text) > max_diff_chars:
        diff_text = diff_text[:max_diff_chars] + "\n... [diff truncated]"
        truncated = True

    untracked_res = _run_git(["ls-files", "--others", "--exclude-standard"], cwd=wt)
    untracked_files = [line for line in untracked_res.stdout.splitlines() if line.strip()]

    return {
        "worktree_path": str(wt),
        "branch": branch_res.stdout.strip(),
        "status_short": status_res.stdout.strip(),
        "diff_stat": stat_res.stdout.strip(),
        "untracked_files": untracked_files,
        "diff": diff_text,
        "diff_truncated": truncated,
    }


def cleanup_worktree(
    repo_path: str,
    worktree_path: str,
    delete_branch: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Remove a worktree and optionally delete its agent branch."""
    repo = Path(repo_path).resolve()
    wt = Path(worktree_path).resolve()

    branch_name = ""
    if wt.exists():
        b_res = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=wt)
        if b_res.returncode == 0:
            branch_name = b_res.stdout.strip()

    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(wt))

    res = _run_git(args, cwd=repo)
    if res.returncode != 0:
        raise RuntimeError(f"git worktree remove failed: {res.stderr.strip() or res.stdout.strip()}")

    branch_deleted = False
    branch_note = ""
    if delete_branch and branch_name and branch_name.startswith("agent/"):
        del_flag = "-D" if force else "-d"
        d_res = _run_git(["branch", del_flag, branch_name], cwd=repo)
        if d_res.returncode == 0:
            branch_deleted = True
        else:
            branch_note = d_res.stderr.strip()

    return {
        "removed": True,
        "worktree_path": str(wt),
        "branch": branch_name,
        "branch_deleted": branch_deleted,
        "branch_note": branch_note,
    }
