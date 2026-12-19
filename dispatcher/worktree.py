"""Git worktree helpers for physical workspace isolation across parallel agents."""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from typing import Any

from .workers.base import build_sanitized_subprocess_env, validate_cli_arg, windows_no_window_kwargs


def _run_git(args: list[str], cwd: Path, *, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=", "-c", "core.hooksPath=", "-c", "core.attributesFile=", *args],
        cwd=str(cwd),
        env=build_sanitized_subprocess_env({"GIT_CONFIG_NOSYSTEM": "1"}),
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        **windows_no_window_kwargs(),
    )


def _git_output(args: list[str], cwd: Path) -> str:
    result = _run_git(args, cwd)
    if result.returncode:
        reason = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"git {args[0]} failed ({result.returncode}): {reason}")
    return result.stdout


def _base_ref(value: str | None) -> str:
    if value is None:
        return "HEAD"
    validate_cli_arg(value, "base_ref", r"[A-Za-z0-9._/@~^-]{1,128}")
    if ".." in value or "@{" in value:
        raise ValueError("Invalid base_ref: expected a single Git revision.")
    return value


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", value.strip().lower()).strip("-.")
    if not value.isascii() or slug in ("", "task"):
        digest = hashlib.sha1(value.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
        return f"{slug[:39].rstrip('-.') or 'task'}-{digest}"
    return slug[:48].rstrip("-.")


def _verify_worktree(repo_root: Path, path: Path, branch: str) -> None:
    """Check both the repository registration and the checkout at that location."""
    if not path.is_dir() or path.resolve() != path or not (path / ".git").is_file():
        raise ValueError(f"Refusing to reuse a non-worktree directory: {path}")
    entries = _git_output(["worktree", "list", "--porcelain", "-z"], repo_root)
    for record in entries.split("\0\0"):
        location, *fields = record.split("\0")
        if location.startswith("worktree ") and Path(location.removeprefix("worktree ")) == path:
            if f"branch refs/heads/{branch}" not in fields:
                raise ValueError(f"Worktree branch mismatch at {path}: expected {branch}")
            break
    else:
        raise ValueError(f"Worktree is not registered in {repo_root}: {path}")
    common = _git_output(["rev-parse", "--path-format=absolute", "--git-common-dir"], repo_root).strip()
    actual = _git_output(
        ["rev-parse", "--show-toplevel", "--path-format=absolute", "--git-common-dir", "--symbolic-full-name", "HEAD"],
        path,
    ).splitlines()
    if len(actual) != 3 or Path(actual[0]) != path or Path(actual[1]) != Path(common):
        raise ValueError(f"Worktree does not belong to {repo_root}: {path}")
    if actual[2] != f"refs/heads/{branch}":
        raise ValueError(f"Worktree branch mismatch at {path}: expected {branch}, got {actual[2]}")


def create_worktree(
    repo_path: str,
    worker: str,
    task_slug: str,
    base_branch: str | None = None,
    worktrees_root: str | None = None,
) -> dict[str, Any]:
    """Create an isolated git worktree and branch for a worker agent."""
    ref = _base_ref(base_branch)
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
        _verify_worktree(repo_root, wt_path, branch_name)
        return {
            "created": False,
            "reused": True,
            "repo_root": str(repo_root),
            "worktree_path": str(wt_path),
            "branch": branch_name,
            "note": "Worktree directory already exists; reusing it.",
        }

    # Determine if branch already exists
    branch_check = _run_git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch_name}"], cwd=repo_root)
    if branch_check.returncode == 0:
        cmd = ["worktree", "add", str(wt_path), branch_name]
    elif branch_check.returncode == 1:
        cmd = ["worktree", "add", "-b", branch_name, str(wt_path), ref]
    else:
        raise RuntimeError(f"git show-ref failed: {branch_check.stderr.strip()}")

    res = _run_git(cmd, cwd=repo_root)
    if res.returncode != 0:
        raise RuntimeError(f"git worktree add failed: {res.stderr.strip() or res.stdout.strip()}")

    return {
        "created": True,
        "reused": False,
        "repo_root": str(repo_root),
        "worktree_path": str(wt_path),
        "branch": branch_name,
        "base_ref": ref,
    }


def inspect_worktree_diff(
    worktree_path: str,
    base_ref: str | None = None,
    max_diff_chars: int = 16000,
    summary_only: bool = False,
) -> dict[str, Any]:
    """Inspect worktree changes, optionally omitting the unified diff."""
    wt = Path(worktree_path).resolve()
    if not wt.exists():
        raise ValueError(f"Worktree path does not exist: {wt}")

    ref = _base_ref(base_ref)
    branch = _git_output(["rev-parse", "--abbrev-ref", "HEAD"], wt) if not summary_only else ""
    status = _git_output(["status", "--short"], wt)
    diff = ["diff", "--no-ext-diff", "--no-textconv"]
    stats = [_git_output([*diff, "--stat", ref, "--"], wt)]
    names = _git_output(["ls-files", "--others", "--exclude-standard", "-z"], wt)
    untracked_files = [name for name in names.split("\0") if name]
    if summary_only:
        return {
            "status_short": status.strip(),
            "diff_stat": stats[0].strip(),
            "untracked_files": untracked_files,
        }

    # Keep one extra character to detect truncation without accumulating
    # every untracked file's contents in memory.
    limit = max(0, max_diff_chars)
    diff_text = _git_output([*diff, ref, "--"], wt)[:limit + 1]
    for name in untracked_files:
        # --no-index uses exit 1 for a difference as well as some I/O errors.
        result = _run_git([*diff, "--no-index", "--stat", "--patch", "--", "/dev/null", name], wt)
        stat, marker, patch = result.stdout.partition("\ndiff --git ")
        if result.returncode != 1 or not marker:
            raise RuntimeError(f"git diff failed for {name} ({result.returncode}): {result.stderr.strip()}")
        stats.append(stat)
        if len(diff_text) <= limit:
            diff_text += (marker[1:] + patch)[:limit + 1 - len(diff_text)]

    truncated = len(diff_text) > limit
    if truncated:
        diff_text = diff_text[:limit] + "\n... [diff truncated]"

    return {
        "worktree_path": str(wt),
        "branch": branch.strip(),
        "status_short": status.strip(),
        "diff_stat": "".join(stats).strip(),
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
