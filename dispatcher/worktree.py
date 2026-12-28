"""Git worktree helpers for physical workspace isolation across parallel agents."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .workers.base import build_sanitized_subprocess_env, validate_cli_arg, windows_no_window_kwargs


# Matched by name at any depth. Only dependency, cache and tool-state directories belong here:
# build outputs such as ``dist`` stay audited. Writes inside excluded names are not detected.
_AUDIT_EXCLUDED = frozenset(
    {".git", ".state", ".agent", "__pycache__", ".pytest_tmp", ".pytest_cache", "node_modules", ".venv"}
)
_BASELINE_MAX_DIRTY = 1_000
_AUDIT_MAX_ENTRIES = 4_000
_AUDIT_MAX_BYTES = 32 * 1024 * 1024
_AUDIT_MAX_VIOLATIONS = 20


@dataclass(frozen=True)
class ReadOnlySnapshot:
    files: dict[Path, tuple[str, str]]
    git_status: dict[Path, str]
    note: str = ""


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _readonly_git_status(root: Path) -> dict[Path, str]:
    repo = _run_git(["rev-parse", "--show-toplevel"], root, timeout=5)
    if repo.returncode:
        if "not a git repository" in repo.stderr:
            return {}
        raise ValueError("Git root could not be verified")
    repo_root = Path(repo.stdout.strip()).resolve()
    command = [
        "--no-optional-locks", "status", "--porcelain=v1", "-z",
        "--untracked-files=all", "--no-renames", "--ignore-submodules=all", "--", ".",
    ]
    for name in sorted(_AUDIT_EXCLUDED):
        command.extend([f":(exclude,glob)**/{name}", f":(exclude,glob)**/{name}/**"])
    result = _run_git(command, root, timeout=5)
    if result.returncode:
        raise ValueError("Git status could not be verified")
    if len(result.stdout) > _AUDIT_MAX_ENTRIES * 256:
        raise ValueError("Git status exceeded the audit limit")
    records = {}
    for entry in result.stdout.split("\0"):
        if not entry:
            continue
        status, path = entry[:2], repo_root / entry[3:]
        if path.is_relative_to(root) and not any(
            part.casefold() in _AUDIT_EXCLUDED for part in path.relative_to(root).parts
        ):
            records[path] = status
            if len(records) > _AUDIT_MAX_ENTRIES:
                raise ValueError("Git status exceeded the audit limit")
    return records


def snapshot_read_only(root: Path) -> ReadOnlySnapshot:
    """Fingerprint bounded workspace contents, including dirty and ignored files."""
    files: dict[Path, tuple[str, str]] = {}
    pending = [root]
    entries_left = _AUDIT_MAX_ENTRIES
    bytes_left = _AUDIT_MAX_BYTES
    try:
        if root.resolve(strict=True) != root:
            raise ValueError("Audit root resolves through a link")
        while pending:
            directory = pending.pop()
            if _is_link(directory.lstat()):
                raise ValueError("Directory changed into a link during the audit")
            with os.scandir(directory) as entries:
                for entry in entries:
                    entries_left -= 1
                    if entries_left < 0:
                        raise ValueError("Directory entry limit exceeded")
                    if entry.name.casefold() in _AUDIT_EXCLUDED:
                        continue
                    path = Path(entry.path)
                    info = path.lstat()
                    if _is_link(info):
                        files[path] = ("link", os.readlink(path))
                    elif stat.S_ISDIR(info.st_mode):
                        files[path] = ("directory", "")
                        pending.append(path)
                    elif stat.S_ISREG(info.st_mode):
                        if info.st_size > bytes_left:
                            raise ValueError("File content limit exceeded")
                        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
                        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                        with os.fdopen(os.open(path, flags), "rb") as source:
                            if not os.path.samestat(info, os.fstat(source.fileno())):
                                raise ValueError("File changed during the audit")
                            digest = hashlib.sha256()
                            remaining = info.st_size
                            while remaining:
                                block = source.read(min(remaining, 64 * 1024))
                                if not block:
                                    raise ValueError("File changed during the audit")
                                digest.update(block)
                                remaining -= len(block)
                            current = os.fstat(source.fileno())
                            if (info.st_size, info.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
                                raise ValueError("File changed during the audit")
                        bytes_left -= info.st_size
                        files[path] = ("file", f"{info.st_mode}:{digest.hexdigest()}")
                    else:
                        raise ValueError("Unsupported filesystem entry in audit scope")
        return ReadOnlySnapshot(files, _readonly_git_status(root))
    except ValueError as exc:
        return ReadOnlySnapshot({}, {}, str(exc))
    except (OSError, subprocess.SubprocessError):
        return ReadOnlySnapshot({}, {}, "Filesystem or Git snapshot could not be read")


def diff_read_only(before: dict[Path, ReadOnlySnapshot]) -> dict[str, Any]:
    violations: set[Path] = set()
    notes: set[str] = set()
    for root, initial in before.items():
        final = snapshot_read_only(root)
        if initial.note or final.note:
            notes.update(note for note in (initial.note, final.note) if note)
            continue
        for old, new in ((initial.files, final.files), (initial.git_status, final.git_status)):
            violations.update(path for path in old.keys() | new.keys() if old.get(path) != new.get(path))
    paths = sorted(str(path) for path in violations)
    status = "unverified" if notes else ("changed" if paths else "clean")
    if len(paths) > _AUDIT_MAX_VIOLATIONS:
        notes.add(f"Showing the first {_AUDIT_MAX_VIOLATIONS} of {len(paths)} changed paths")
    return {"status": status, "violations": paths[:_AUDIT_MAX_VIOLATIONS], "note": "; ".join(sorted(notes))}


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


def _run_git_before_deadline(
    args: list[str], cwd: Path, deadline: float | None
) -> subprocess.CompletedProcess[str]:
    if deadline is None:
        return _run_git(args, cwd)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(["git", *args], 0)
    return _run_git(args, cwd, timeout=remaining)


def _git_output(args: list[str], cwd: Path, *, deadline: float | None = None) -> str:
    result = _run_git_before_deadline(args, cwd, deadline)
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


def capture_baseline(cwd: Path) -> tuple[str | None, list[str]]:
    """Return (base commit, already-dirty repo-relative paths) for later diffs; best effort.

    A repository with an unborn HEAD uses the empty tree as its base. Non-git directories yield ``(None, [])``.
    """
    try:
        head = _run_git(["rev-parse", "--verify", "--quiet", "HEAD"], cwd, timeout=5)
        if head.returncode:
            inside = _run_git(["rev-parse", "--is-inside-work-tree"], cwd, timeout=5)
            if inside.returncode or inside.stdout.strip() != "true":
                return None, []
            head = _run_git(["hash-object", "-t", "tree", "--stdin"], cwd, timeout=5)
        base = "" if head.returncode else head.stdout.strip()
    except Exception:  # noqa: BLE001 - a baseline probe must never fail a dispatch
        return None, []
    if not base:
        return None, []
    try:
        status = _run_git(
            ["--no-optional-locks", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"],
            cwd, timeout=5,
        )
        entries = status.stdout.split("\0") if status.returncode == 0 else []
    except Exception:  # noqa: BLE001
        entries = []
    return base, [entry[3:] for entry in entries if entry][:_BASELINE_MAX_DIRTY]


def inspect_worktree_diff(
    worktree_path: str,
    base_ref: str | None = None,
    max_diff_chars: int = 16000,
    summary_only: bool = False,
    timeout: float | None = None,
    include_changed_files: bool = False,
) -> dict[str, Any]:
    """Inspect changes with an optional shared timeout in seconds for all Git calls.

    When ``include_changed_files`` is true alongside ``summary_only`` and an explicit ``base_ref``,
    the summary also lists ``changed_files`` (repo-relative), including committed ones.
    """
    deadline = time.monotonic() + timeout if timeout is not None else None
    wt = Path(worktree_path).resolve()
    if not wt.exists():
        raise ValueError(f"Worktree path does not exist: {wt}")

    ref = _base_ref(base_ref)
    try:
        result = _inspect_worktree_diff(wt, ref, max_diff_chars, summary_only, deadline)
        if summary_only and base_ref is not None and include_changed_files:
            tracked = _git_output(["diff", "--name-only", "--no-renames", "-z", ref, "--"], wt, deadline=deadline)
            others = _git_output(
                ["ls-files", "--others", "--exclude-standard", "--full-name", "-z"], wt, deadline=deadline
            )
            result["changed_files"] = sorted({name for name in (tracked + others).split("\0") if name})
        return result
    except subprocess.TimeoutExpired:
        return {
            "status_short": "",
            "diff_stat": "",
            "untracked_files": [],
            "error": "Worktree diff inspection timed out",
            "timed_out": True,
        }


def _inspect_worktree_diff(
    wt: Path, ref: str, max_diff_chars: int, summary_only: bool, deadline: float | None
) -> dict[str, Any]:
    def output(args: list[str]) -> str:
        return _git_output(args, wt, deadline=deadline)

    branch = output(["rev-parse", "--abbrev-ref", "HEAD"]) if not summary_only else ""
    status = output(["status", "--short"])
    diff = ["diff", "--no-ext-diff", "--no-textconv"]
    stats = [output([*diff, "--stat", ref, "--"])]
    names = output(["ls-files", "--others", "--exclude-standard", "-z"])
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
    diff_text = output([*diff, ref, "--"])[:limit + 1]
    for name in untracked_files:
        # --no-index uses exit 1 for a difference as well as some I/O errors.
        result = _run_git_before_deadline(
            [*diff, "--no-index", "--stat", "--patch", "--", "/dev/null", name], wt, deadline
        )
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
