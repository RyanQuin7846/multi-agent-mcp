"""DeepSeek API worker with a sandboxed tool-calling coding loop and same-thread resumption."""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from ..credentials import _redact_credentials
from ..store import TaskStore
from .base import (
    LogCallback,
    WorkerResult,
    _assign_process_to_job,
    _close_win_handle,
    _resume_win_process,
    _terminate_process_tree,
    build_sanitized_subprocess_env,
    windows_no_window_kwargs,
)


DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_REASONER_MODEL = "deepseek-reasoner"
DEFAULT_MAX_STEPS = 40
REQUEST_TIMEOUT = 120
# Two retries absorb short outages without letting one completion dominate the task budget.
_MAX_REQUEST_RETRIES = 2
_MAX_RETRY_AFTER_SECONDS = 30
HIGH_EFFORTS = {"high", "xhigh", "max"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
DEFAULT_READ_FILE_MAX_CHARS = 14000
KEEP_RECENT_TOOL_MESSAGES = 6
READ_FILE_MAX_BYTES = 5 * 1024 * 1024
FOLD_MIN_CHARS = 600
FOLDED_PREFIX = "[folded "
DEFAULT_FOLD_PROMPT_TOKENS = 40_000
DEFAULT_FOLD_INTERVAL = 4
FORMAT_RETRY_MIN_SECONDS = 5
WORKER_REPORT_FORMAT_RULE = (
    "6. Unified report format (MANDATORY for completion, read-only review, and revision): "
    "your final reply MUST start directly with '结论:' (no preamble/greetings/sign-off, no extra sections, no headings or Markdown tables, <=25 lines total; "
    "put long analysis or logs in .agent/reports/ and cite only the path). "
    "Use these exact 7 fields in order (write '无' if empty; missing fields or unverified ✅ will be rejected; "
    "copy 基线 from the dispatch prompt's 7-char sha or write '基线:无'; never leak secrets/tokens; "
    "✅ requires all checks actually run & passed with 遗留问题: 无; any unrun/partial check MUST be ⚠️部分/待核验):\n"
    "结论: （≤40 字一句话：结果 + 是否可签收；须与状态一致）\n"
    "状态: ✅完成 | ⚠️部分/待核验 | ❌受阻    任务:<id> 轮次:<首轮|返工> 基线:<sha7|无>\n"
    "做了什么: （≤3 条 × 40 字，动词开头，只写结果，带路径/任务 ID）\n"
    "改动文件: （≤5 条纯路径；只读任务写「无（只读）」）\n"
    "验收证据:\n"
    "- `<当轮实跑命令>` → exit <码>，<通过数/失败断言原文>\n"
    "- 范围核对: `git status --porcelain` →（仅限授权范围 | 越界:<路径> | 非本次:<路径> | 无改动 | 未执行:<原因>）\n"
    "- 未执行：<项>（原因：<一句话>）\n"
    "遗留问题: 无 | （≤3 条：[阻塞|风险|提示] 影响 + 下一步（责任人））\n"
    "待裁决: 无 | （≤2 条：选项 A/B | 推荐:<X> | 理由≤20字 | 决策人）\n"
)


def _validate_worker_report(text: str) -> list[str]:
    """Return format violations in the final report."""
    stripped = text.strip()
    if not stripped:
        return ["Empty report"]

    lines = text.splitlines()
    violations = []
    if not lines[0].startswith(("结论:", "结论：")):
        violations.append("The first line must start with '结论:'")
    for field in ("结论", "状态", "做了什么", "改动文件", "验收证据", "遗留问题", "待裁决"):
        if not any(line.startswith((f"{field}:", f"{field}：")) for line in lines):
            violations.append(f"Missing field at the start of a line: {field}:")
    if len(stripped.splitlines()) > 25:
        violations.append("Report exceeds 25 lines")
    return violations


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, ""))
    except ValueError:
        return default


def _read_file_max_chars() -> int:
    raw = os.environ.get("DEEPSEEK_READ_FILE_MAX_CHARS", "").strip()
    if raw:
        try:
            return max(500, min(200_000, int(raw)))
        except ValueError:
            pass
    return DEFAULT_READ_FILE_MAX_CHARS


def _read_key_path(target: Path) -> str:
    return os.path.normcase(str(target))


def _invalidate_reads(read_cache: dict | None, target: Path | None = None) -> None:
    """Drop cached read entries for one path (write/edit) or all of them (run_command)."""
    if read_cache is None:
        return
    if target is None:
        read_cache.clear()
        return
    norm = _read_key_path(target)
    # A file edit can change recursive search and listing results at any depth.
    for key in [k for k in read_cache if k[0] == norm or k[0] in ("list_files", "search_text")]:
        del read_cache[key]


def _remember_scan(read_cache: dict | None, key: tuple, output: str, call_id: str | None) -> str:
    if read_cache is not None:
        read_cache[key] = {"chars": len(output), "call_id": str(call_id or "")}
    return output


def _fold_old_tool_messages(
    messages: list[dict[str, Any]], *, folded_messages: list[dict[str, Any]] | None = None,
) -> set[str]:
    """Fold bulky old ``tool`` results in place; keep the newest KEEP_RECENT_TOOL_MESSAGES intact.

    Never removes messages or touches ``tool_call_id`` / non-tool roles. Idempotent and deterministic.
    Returns folded tool_call_ids and optionally collects the individual folded messages.
    """
    tool_idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_idx) <= KEEP_RECENT_TOOL_MESSAGES:
        return set()
    meta: dict[str, tuple[str, dict[str, Any]]] = {}
    for m in messages:
        if m.get("role") != "assistant":
            continue
        for call in m.get("tool_calls") or []:
            fn = call.get("function") or {}
            raw = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except (json.JSONDecodeError, TypeError, ValueError):
                args = {}
            meta[str(call.get("id") or "")] = (str(fn.get("name") or "tool"), args if isinstance(args, dict) else {})

    folded: set[str] = set()
    for i in tool_idx[:-KEEP_RECENT_TOOL_MESSAGES]:
        msg = messages[i]
        content = msg.get("content")
        if not isinstance(content, str) or len(content) <= FOLD_MIN_CHARS or content.startswith(FOLDED_PREFIX):
            continue
        call_id = str(msg.get("tool_call_id") or "")
        name, args = meta.get(call_id, ("tool", {}))
        if name == "read_file":
            first = content.split("\n", 1)[0]
            preview = first[len("File: "):] if first.startswith("File: ") else str(args.get("path") or first)
        elif name in ("write_file", "edit_file", "list_files", "search_text"):
            preview = str(args.get("path") or args.get("query") or ".")
        else:
            preview = ""
        if not preview:
            preview = content.split("\n", 1)[0]
        preview = preview.strip()[:100]
        msg["content"] = f"{FOLDED_PREFIX}{name} result: {preview}, originally {len(content)} chars]"
        folded.add(call_id)
        if folded_messages is not None:
            folded_messages.append(msg)
    return folded


def _default_max_steps() -> int:
    raw = os.environ.get("DEEPSEEK_MAX_STEPS", "").strip()
    if raw:
        try:
            return max(3, min(100, int(raw)))
        except ValueError:
            pass
    return DEFAULT_MAX_STEPS


def check_deepseek_health() -> dict[str, Any]:
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    base_url = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL).strip()
    default_model = os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL).strip()
    reasoner_model = os.environ.get("DEEPSEEK_REASONER_MODEL", DEFAULT_REASONER_MODEL).strip()
    default_effort = os.environ.get("DEEPSEEK_EFFORT", "").strip().lower() or "medium"
    if not api_key:
        return {
            "available": False,
            "base_url": base_url,
            "default_model": default_model,
            "reasoner_model": reasoner_model,
            "default_effort": default_effort,
            "hint": "DEEPSEEK_API_KEY is unset. Set it in the env section of mcp_config.json.",
        }
    return {
        "available": True,
        "base_url": base_url,
        "default_model": default_model,
        "reasoner_model": reasoner_model,
        "default_effort": default_effort,
        "api_key_masked": f"{api_key[:6]}...{api_key[-4:]}" if len(api_key) > 12 else "***",
    }


def _safe_resolve(root: Path, rel_path: str) -> Path:
    root_resolved = root.resolve()
    candidate = (root_resolved / rel_path).resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        raise ValueError(f"Access denied outside working directory: {rel_path}")
    return candidate


def _assert_writable(root: Path, target: Path) -> Path:
    root = root.resolve()
    candidate = root / target
    resolved = candidate.resolve(strict=False)
    if root not in resolved.parents:
        raise ValueError(f"Access denied: write target must be inside working directory: {target}")

    # Check both names: a link can point into Git metadata or hide a protected name.
    for path in (candidate, resolved):
        parts = path.relative_to(root).parts if path.is_relative_to(root) else path.parts
        for part in parts:
            # Win32 ignores trailing dots/spaces and accepts alternate data streams.
            name = part.partition(":")[0] if os.name == "nt" else part
            if name.rstrip(" .").lower() in {".git", ".gitmodules"}:
                raise ValueError(f"Access denied: cannot write Git metadata: {target}")
    return resolved


def _safe_resolve_read(
    working_dir: Path,
    raw_path: str,
    read_only_dirs: list[Path],
) -> tuple[Path, Path, str]:
    """Resolve a path for read-only tools inside working_dir or mounted read_only_dirs.

    Returns (resolved_target, display_root, display_prefix).
    """
    cleaned = (raw_path or ".").strip()
    norm = cleaned.replace("\\", "/")

    # Support @ref1, @ref1/subpath aliases for mounted read-only reference dirs
    if norm.startswith("@ref"):
        head, _, tail = norm.partition("/")
        idx_str = head[4:]
        if idx_str.isdigit():
            idx = int(idx_str) - 1
            if 0 <= idx < len(read_only_dirs):
                ref_root = read_only_dirs[idx].resolve()
                candidate = (ref_root / tail).resolve() if tail else ref_root
                if candidate != ref_root and ref_root not in candidate.parents:
                    raise ValueError(f"Access denied outside reference directory {head}: {raw_path}")
                return candidate, ref_root, f"{head}/"
        raise ValueError(f"Unknown read-only reference alias: {head}")

    # Support absolute paths inside working_dir or any mounted read-only dir
    p = Path(cleaned)
    if p.is_absolute():
        resolved = p.resolve()
        ws_root = working_dir.resolve()
        if resolved == ws_root or ws_root in resolved.parents:
            return resolved, ws_root, ""
        for idx, ref_dir in enumerate(read_only_dirs, start=1):
            ref_root = ref_dir.resolve()
            if resolved == ref_root or ref_root in resolved.parents:
                return resolved, ref_root, f"@ref{idx}/"
        raise ValueError(f"Access denied outside workspace and read-only reference directories: {raw_path}")

    # Default: relative path inside working_dir
    ws_root = working_dir.resolve()
    return _safe_resolve(ws_root, cleaned), ws_root, ""


def _build_tool_schemas(sandbox_mode: str) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "list_files",
                "description": "List files inside the workspace directory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative subdirectory (default '.')"},
                        "max_entries": {"type": "integer", "description": "Max entries to return (default 200)"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read lines from a text file in the workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative file path"},
                        "start_line": {"type": "integer", "description": "1-based start line (default 1)"},
                        "end_line": {"type": "integer", "description": "1-based end line inclusive (default 300)"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_text",
                "description": "Case-insensitive substring search across text files in the workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Substring to search for"},
                        "path": {"type": "string", "description": "Relative subdirectory (default '.')"},
                    },
                    "required": ["query"],
                },
            },
        },
    ]

    if sandbox_mode != "read-only":
        tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "description": "Create or overwrite a file in the workspace.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "Relative file path"},
                                "content": {"type": "string", "description": "Full file content"},
                            },
                            "required": ["path", "content"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "edit_file",
                        "description": "Replace an exact text block in an existing workspace file.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "Relative file path"},
                                "target": {"type": "string", "description": "Exact existing text to replace"},
                                "replacement": {"type": "string", "description": "Replacement text"},
                            },
                            "required": ["path", "target", "replacement"],
                        },
                    },
                },
            ]
        )

    if sandbox_mode == "full-access":
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "run_command",
                    "description": "Run a shell command inside the workspace (e.g. pytest, npm test).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string", "description": "Command string to execute"},
                            "timeout_seconds": {"type": "integer", "description": "Timeout in seconds (default 60)"},
                        },
                        "required": ["command"],
                    },
                },
            }
        )

    return tools


@contextmanager
def _command_job(proc):
    """Group the suspended shell and its descendants even where taskkill /T is denied."""
    if os.name != "nt" or not isinstance(proc._handle, int):
        yield None
        return

    import ctypes
    from ctypes import wintypes

    job = None
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.TerminateJobObject.restype = wintypes.BOOL
        job = kernel.CreateJobObjectW(None, None)
        assigned = job and _assign_process_to_job(job, proc._handle)
        if not _resume_win_process(proc._handle):
            raise OSError("Failed to resume suspended command shell")
    except BaseException:
        _close_win_handle(job)
        proc.kill()
        raise
    try:
        # An enclosing job may disallow nesting. Fall back to taskkill in that case.
        yield (lambda: kernel.TerminateJobObject(job, 1)) if assigned else None
    finally:
        _close_win_handle(job)


def _run_command(
    command: str,
    working_dir: Path,
    timeout_s: int,
    cancel_event: threading.Event | None,
    deadline: float | None,
) -> str:
    stop_at = time.monotonic() + timeout_s
    if deadline is not None:
        stop_at = min(stop_at, deadline)
    if cancel_event is not None and cancel_event.is_set():
        return "Command cancelled."
    if time.monotonic() >= stop_at:
        return "Command timed out."

    win_kwargs = windows_no_window_kwargs()
    if os.name == "nt":
        win_kwargs["creationflags"] = win_kwargs.get("creationflags", 0) | 0x00000004  # CREATE_SUSPENDED
    with subprocess.Popen(
        command,
        cwd=str(working_dir),
        shell=True,
        start_new_session=os.name != "nt",
        env=build_sanitized_subprocess_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **win_kwargs,
    ) as proc, _command_job(proc) as terminate_job:
        while True:
            remaining = stop_at - time.monotonic()
            cancelled = cancel_event is not None and cancel_event.is_set()
            if cancelled or remaining <= 0:
                # Terminate the shell's children too, including processes holding the pipes.
                if terminate_job and terminate_job():
                    proc.wait(timeout=3)
                else:
                    _terminate_process_tree(proc)
                return "Command cancelled." if cancelled else "Command timed out."
            try:
                stdout, stderr = proc.communicate(timeout=min(0.1, remaining))
                break
            except subprocess.TimeoutExpired:
                continue

        out = (stdout + ("\n[stderr]\n" + stderr if stderr else "")).strip()
        if len(out) > 8000:
            out = out[:8000] + "\n... [output truncated]"
        return f"Exit code: {proc.returncode}\n{out}"


def _decode_for_edit(raw: bytes) -> tuple[str, str, bytes]:
    """Honor BOMs (including byte order) and require a lossless round trip."""
    for bom, encoding in (
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if raw.startswith(bom):
            return raw[len(bom):].decode(encoding), encoding, bom
    for encoding in ("utf-8", "gbk", "gb18030"):
        try:
            text = raw.decode(encoding)
            if text.encode(encoding) == raw and "\0" not in text:
                return text, encoding, b""
        except UnicodeError:
            continue
    raise ValueError("Cannot determine a lossless text encoding, refusing to edit.")


def _atomic_replace(target: Path, data: bytes) -> None:
    temp = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
    temp_path = Path(temp.name)
    try:
        with temp:
            temp.write(data)
        shutil.copymode(target, temp_path)
        os.replace(temp_path, target)
    finally:
        temp_path.unlink(missing_ok=True)


def _execute_tool(
    name: str,
    args: dict[str, Any],
    working_dir: Path,
    sandbox_mode: str,
    touched: set[str],
    read_only_dirs: list[Path] | None = None,
    cancel_event: threading.Event | None = None,
    deadline: float | None = None,
    read_cache: dict[tuple, dict[str, Any]] | None = None,
    call_id: str | None = None,
) -> str:
    ref_dirs = read_only_dirs or []
    try:
        if name in ("list_files", "search_text"):
            rel = str(args.get("path") or ".")
            option = int(args.get("max_entries") or 200) if name == "list_files" else str(args["query"]).lower()
            target, disp_root, disp_prefix = _safe_resolve_read(working_dir, rel, ref_dirs)
            scan_key = (name, _read_key_path(target), _read_key_path(disp_root), disp_prefix, option)
            if read_cache is not None and scan_key in read_cache:
                chars = read_cache[scan_key]["chars"]
                return f"[Already ran {name} on {rel} ({chars} chars); refer to the earlier result.]"

        if name == "list_files":
            max_entries = option
            if not target.exists():
                return f"Path not found: {rel}"
            results: list[str] = []
            for dirpath, dirnames, filenames in os.walk(target):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for fname in sorted(filenames):
                    full = Path(dirpath) / fname
                    rel_out = str(full.relative_to(disp_root)).replace("\\", "/")
                    results.append(f"{disp_prefix}{rel_out}")
                    if len(results) >= max_entries:
                        results.append("... [truncated]")
                        return _remember_scan(read_cache, scan_key, "\n".join(results), call_id)
            return _remember_scan(read_cache, scan_key, "\n".join(results) or "(empty directory)", call_id)

        if name == "read_file":
            rel = str(args["path"])
            start = max(1, int(args.get("start_line") or 1))
            end = max(start, int(args.get("end_line") or (start + 299)))
            target, _disp_root, _disp_prefix = _safe_resolve_read(working_dir, rel, ref_dirs)
            if not target.is_file():
                return f"File not found: {rel}"
            cache_key = (_read_key_path(target), start, end)
            info = target.stat()
            version = (info.st_mtime_ns, info.st_size, info.st_dev, info.st_ino)
            prev = read_cache.get(cache_key) if read_cache is not None else None
            if prev is not None and prev["version"] == version:
                return (
                    f"[Already read {rel} lines {start}-{end} ({prev['chars']} chars) earlier in this session; "
                    "refer to prior output or read a different range / use search_text.]"
                )
            if prev is not None:
                del read_cache[cache_key]
            size = info.st_size
            if size > READ_FILE_MAX_BYTES:
                return (
                    f"File too large to read directly ({size} bytes > {READ_FILE_MAX_BYTES} limit): {rel}. "
                    "Use search_text to locate content, or run_command (e.g. head/sed/grep) if available."
                )
            cap = _read_file_max_chars()
            collected: list[str] = []
            used = 0
            overflow = False
            eof = True
            total = 0
            with open(target, "r", encoding="utf-8", errors="replace") as fh:
                for idx, raw in enumerate(fh, start=1):
                    total = idx
                    if idx < start:
                        continue
                    if idx > end or overflow:
                        eof = False
                        break
                    line = f"{idx}: {raw.rstrip(chr(13) + chr(10))}"
                    collected.append(line)
                    used += len(line) + 1
                    if used > cap:
                        overflow = True  # enough to know we must truncate; stop reading
            if eof and total == 0:
                return f"File: {rel} is empty (0 lines)."
            if eof and start > total:
                return f"File: {rel} has only {total} lines; start_line {start} is past the end of the file."
            shown_last = start + len(collected) - 1
            of_total = f" of {total}" if eof else ""
            header = f"File: {rel} (lines {start}-{shown_last}{of_total})"
            result = header + "\n" + "\n".join(collected)
            partial = False
            if overflow or len(result) > cap:

                def _hint(last: int, cut: bool) -> str:
                    if cut:
                        more = (
                            f", or read_file(path='{rel}', start_line={last + 1}, end_line={end}) for the following lines"
                            if last < end
                            else ""
                        )
                        return (
                            f"\n[Output capped at {cap} chars; line {last} was cut at the cap (very long line). "
                            f"Use search_text to locate content within it{more}.]"
                        )
                    return (
                        f"\n[Output capped at {cap} chars; showed lines {start}-{last} of the requested {start}-{end}. "
                        f"Continue with read_file(path='{rel}', start_line={last + 1}, end_line={end}) "
                        "in a smaller range, or use search_text to locate what you need.]"
                    )

                def _hdr(last: int) -> str:
                    return f"File: {rel} (lines {start}-{last}, truncated)"

                # Worst-case (max digit width) sizes so header + body + hint can never exceed the cap.
                reserve = max(len(_hint(end, True)), len(_hint(end, False))) + len(_hdr(end)) + 4
                budget = max(0, cap - reserve)
                kept: list[str] = []
                acc = 0
                for line in collected:
                    if acc + len(line) + 1 > budget:
                        break
                    kept.append(line)
                    acc += len(line) + 1
                if not kept:
                    kept = [collected[0][:budget]]
                    partial = True
                shown_last = start + len(kept) - 1
                result = (_hdr(shown_last) + "\n" + "\n".join(kept) + _hint(shown_last, partial))[:cap]
            # Never cache a cut-off single line: a repeat would otherwise be a useless dedup notice.
            if read_cache is not None and not partial:
                read_cache[cache_key] = {"chars": len(result), "call_id": str(call_id or ""), "version": version}
            return result

        if name == "search_text":
            query = option
            hits: list[str] = []
            for dirpath, dirnames, filenames in os.walk(target):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for fname in sorted(filenames):
                    fpath = Path(dirpath) / fname
                    try:
                        if fpath.stat().st_size > 512_000:
                            continue
                        content = fpath.read_text(encoding="utf-8", errors="ignore")
                    except OSError:
                        continue
                    for idx, line in enumerate(content.splitlines(), start=1):
                        if query in line.lower():
                            rel_str = str(fpath.relative_to(disp_root)).replace("\\", "/")
                            hits.append(f"{disp_prefix}{rel_str}:{idx}: {line.strip()[:200]}")
                            if len(hits) >= 80:
                                hits.append("... [search truncated]")
                                return _remember_scan(read_cache, scan_key, "\n".join(hits), call_id)
            return _remember_scan(read_cache, scan_key, "\n".join(hits) or "No matches found.", call_id)

        if name == "write_file":
            if sandbox_mode == "read-only":
                return "Error: write_file is disabled in read-only mode."
            rel = str(args["path"])
            content = str(args["content"])
            target = _assert_writable(working_dir, Path(rel))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            _invalidate_reads(read_cache, target)
            touched.add(str(target.relative_to(working_dir.resolve())).replace("\\", "/"))
            return f"Wrote {len(content)} chars to {rel}."

        if name == "edit_file":
            if sandbox_mode == "read-only":
                return "Error: edit_file is disabled in read-only mode."
            rel = str(args["path"])
            target_str = str(args["target"])
            replacement = str(args["replacement"])
            target = _assert_writable(working_dir, Path(rel))
            if not target.is_file():
                return f"File not found: {rel}"
            text, encoding, bom = _decode_for_edit(target.read_bytes())
            newline = "\r\n" if text.partition("\n")[0].endswith("\r") else "\n"
            target_str = target_str.replace("\r\n", "\n").replace("\n", newline)
            replacement = replacement.replace("\r\n", "\n").replace("\n", newline)
            if target_str not in text:
                error = f"Error: target snippet not found in {rel}."
                first_line = next((line for line in target_str.splitlines() if line.strip()), "")
                if not first_line:
                    return error
                best_score = -1.0
                closest = ""
                private_keys: dict[str, int] = {}
                matcher = SequenceMatcher(None, "", first_line)
                for line_no, line in enumerate(text.splitlines(), 1):
                    safe_line = _redact_credentials(line, private_keys)
                    if not line.strip() or not safe_line:
                        continue
                    matcher.set_seq1(line)
                    score = matcher.ratio()
                    if score > best_score:
                        best_score = score
                        closest = f' Closest match near line {line_no}: "{safe_line[:60]}"'
                        if score == 1.0:
                            break
                return error + closest
            count = text.count(target_str)
            new_text = text.replace(target_str, replacement, 1)
            _atomic_replace(target, bom + new_text.encode(encoding))
            _invalidate_reads(read_cache, target)
            touched.add(str(target.relative_to(working_dir.resolve())).replace("\\", "/"))
            note = " (replaced first occurrence)" if count > 1 else ""
            return f"Edited {rel} successfully{note}."

        if name == "run_command":
            if sandbox_mode != "full-access":
                return "Error: run_command requires sandbox_mode='full-access'."
            command = str(args["command"])
            timeout_s = min(180, max(5, int(args.get("timeout_seconds") or 60)))
            _invalidate_reads(read_cache)  # a shell command may mutate any file
            return _run_command(command, working_dir, timeout_s, cancel_event, deadline)

        return f"Unknown tool: {name}"
    except Exception as exc:  # noqa: BLE001
        return f"Tool error ({name}): {exc}"


def _repeat_outcome(name: str, output: str) -> tuple[bytes, bool] | None:
    """Fingerprint the raw tool result before adding notices to the transcript."""
    failure = output.startswith(("Error: ", "Unknown tool: "))
    failure |= name == "list_files" and output.startswith("Path not found: ")
    failure |= name == "edit_file" and output.startswith("File not found: ")
    failure |= output.startswith(f"Tool error ({name}): Access denied")
    if name == "list_files" and not failure:
        # Directory observations may intentionally poll for a new entry.
        return None
    if name == "run_command" and not failure:
        # A successful command can be an intentional poll with identical output.
        # Cancellation and timeouts have their own control path.
        first_line = output.partition("\n")[0]
        if not first_line.startswith("Exit code: ") or first_line == "Exit code: 0":
            return None
        failure = True
    return hashlib.sha256(output.encode("utf-8", errors="surrogatepass")).digest(), failure


def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    try:
        if value.isascii() and value.isdecimal():
            return float(value)
        retry_at = parsedate_to_datetime(value)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _chat_completion(
    base_url: str,
    api_key: str,
    payload: dict[str, Any],
    timeout_seconds: int | float = REQUEST_TIMEOUT,
    *,
    deadline: float | None = None,
    cancel_event: threading.Event | None = None,
    max_retries: int = _MAX_REQUEST_RETRIES,
) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url=url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    retried_timeout = False
    for attempt in range(max_retries + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Task cancelled by user/orchestrator.")
        request_timeout = timeout_seconds
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("DeepSeek task deadline reached.")
            request_timeout = min(request_timeout, remaining)

        retryable = attempt < max_retries
        delay = 0.5 * 2**attempt
        try:
            with urllib.request.urlopen(req, timeout=request_timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            with exc:
                retryable = retryable and (exc.code == 429 or 500 <= exc.code < 600)
                if retryable and exc.headers is not None:
                    retry_after = _retry_after_seconds(exc.headers.get("Retry-After"))
                    if retry_after is not None:
                        delay = retry_after
                        # Stop on long server backoffs instead of sending a request too soon.
                        retryable = delay <= _MAX_RETRY_AFTER_SECONDS
                message = f"DeepSeek API HTTP {exc.code}"
                if not retryable:
                    err_body = exc.read().decode("utf-8", errors="replace")
                    raise RuntimeError(f"{message}: {err_body}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if isinstance(reason, TimeoutError):
                message = f"DeepSeek API request timed out after {request_timeout:g}s."
                # A timed-out POST may have been billed. Allow at most one replay.
                retryable = retryable and not retried_timeout
                retried_timeout = True
            else:
                message = f"DeepSeek API connection error: {reason}"
                retryable = retryable and not isinstance(reason, ssl.SSLCertVerificationError)
            if not retryable:
                raise RuntimeError(message) from exc

        if deadline is not None and delay >= deadline - time.monotonic():
            raise RuntimeError(f"{message}. Retry delay exceeds the remaining task time.")
        if cancel_event is not None:
            if cancel_event.wait(delay):
                raise RuntimeError("Task cancelled by user/orchestrator.")
        else:
            time.sleep(delay)


def run_deepseek_task(
    prompt: str,
    working_dir: Path,
    store: TaskStore,
    cancel_event: threading.Event,
    session_id: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    sandbox_mode: str = "workspace-write",
    max_steps: int | None = None,
    read_only_dirs: list[Path] | None = None,
    on_log: LogCallback | None = None,
    timeout_seconds: int | float | None = None,
) -> WorkerResult:
    deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        return WorkerResult(
            ok=False,
            output="",
            session_id=session_id,
            error="Missing DEEPSEEK_API_KEY environment variable. Set it in mcp_config.json.",
            raw_exit_code=1,
        )

    effective_max_steps = (
        max(3, min(100, int(max_steps))) if max_steps is not None else _default_max_steps()
    )
    fold_prompt_tokens = _env_int("DEEPSEEK_FOLD_PROMPT_TOKENS", DEFAULT_FOLD_PROMPT_TOKENS)
    fold_interval = max(1, _env_int("DEEPSEEK_FOLD_INTERVAL", DEFAULT_FOLD_INTERVAL))
    # The built-in blind judge has its own JSON contract in dispatcher/benchmark.py.
    is_blind_judge = (
        sandbox_mode == "read-only"
        and (
            (prompt.startswith("You are a strict, impartial blind evaluator.\n")
             and "Return only one valid JSON object" in prompt)
            or (prompt.startswith("你是一位严格、客观的匿名盲测评委（Blind Evaluator）。\n")
                and "请只输出一个合法 JSON 对象" in prompt)
        )
    )
    format_gate = not is_blind_judge and os.environ.get("DEEPSEEK_FORMAT_GATE", "1").strip() != "0"
    resolved_ref_dirs: list[Path] = []
    for rd in read_only_dirs or []:
        rp = Path(rd).resolve()
        if rp.exists() and rp.is_dir() and rp not in resolved_ref_dirs:
            resolved_ref_dirs.append(rp)

    base_url = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL).strip()
    effective_effort = (reasoning_effort or os.environ.get("DEEPSEEK_EFFORT", "")).strip().lower() or "medium"
    if model and model.strip():
        resolved_model = model.strip()
    elif effective_effort in HIGH_EFFORTS:
        resolved_model = os.environ.get("DEEPSEEK_REASONER_MODEL", DEFAULT_REASONER_MODEL).strip()
    else:
        resolved_model = os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL).strip()
    resolved_session = session_id or f"ds_{uuid.uuid4().hex[:12]}"

    ref_dir_note = ""
    if resolved_ref_dirs:
        ref_lines = "\n".join(f"  - @ref{i} -> {p}" for i, p in enumerate(resolved_ref_dirs, start=1))
        ref_dir_note = (
            "\nMounted read-only reference directories (inspect via list_files/read_file/search_text using "
            "@refN/... or absolute paths; strictly read-only, never writable):\n"
            f"{ref_lines}\n"
        )

    messages = store.load_session_messages(resolved_session)
    if messages is None:
        if session_id:
            raise RuntimeError(
                f"DeepSeek session '{resolved_session}' history missing or corrupted; refusing silent cold-start."
            )
        report_rule = "" if is_blind_judge else WORKER_REPORT_FORMAT_RULE
        system_prompt = (
            "You are DeepSeek, a fast, pragmatic software engineering and research worker agent dispatched by a Team Lead.\n"
            f"Workspace root: {working_dir}\n"
            f"Sandbox mode: {sandbox_mode}\n"
            f"Tool-step budget: {effective_max_steps} steps (reserve the final step for a concise, complete summary).\n"
            f"{ref_dir_note}"
            "Meeting-room worker rules:\n"
            "1. Read .agent/BOARD.md & .agent/rejected.md first via context_files/read_only_dirs when present; never retry rejected approaches.\n"
            "2. Separate verbatim user quotes from Team Lead hypotheses; challenge faulty assumptions early instead of blindly following.\n"
            "3. Never build throwaway media/screenshot scripts in .pytest_tmp/; reuse repo scripts or scripts/magent.py.\n"
            "4. Static tests/frames != dynamic UX; if dynamic verification is missing, explicitly state 'pending user verification'.\n"
            "5. Stop and report when hitting Stop Condition or 2 green test rounds without convergence; on revise_task, keep '结论:' on line 1 and list per-ID status (ACCEPT/PARTIAL/REJECT) right after.\n"
            f"{report_rule}"
            "Use the provided workspace tools to inspect files and apply exact changes when allowed.\n"
            "Stay strictly within the scope of the assigned task."
        )
        messages = [{"role": "system", "content": system_prompt}]
    else:
        # Strip reasoning_content from prior turns and filter old user prompts before reusing the session.
        for msg in messages:
            if msg.get("role") == "assistant" and "reasoning_content" in msg:
                msg.pop("reasoning_content", None)
            elif msg.get("role") == "user" and isinstance(msg.get("content"), str):
                msg["content"] = _redact_credentials(msg["content"])

    prompt = _redact_credentials(prompt)
    user_prompt = f"{prompt}\n{ref_dir_note}" if (ref_dir_note and session_id) else prompt
    messages.append({"role": "user", "content": user_prompt})
    tools = _build_tool_schemas(sandbox_mode)
    touched: set[str] = set()
    # (normalized_path, start, end) -> {"chars", "call_id"} for reads still visible in context (per run).
    read_cache: dict[tuple, dict[str, Any]] = {}
    repeated_calls: dict[tuple[str, bytes], tuple[tuple[bytes, bool], int]] = {}
    # cached_input_tokens is always present (0 = measured zero hits; absent = legacy record without telemetry).
    # prompt_tokens already INCLUDES cached_input_tokens; reasoning_tokens are INCLUDED in completion_tokens.
    usage_totals = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "steps": 0,
        "cached_input_tokens": 0,
        "prompt_cache_miss_tokens": 0,
        "reasoning_tokens": 0,
        "fold_count": 0,
        "folded_messages": 0,
        "format_retry": 0,
        "format_valid": False,
        "truncated": False,
        "repeat_nudges": 0,
        "repeat_blocked": 0,
        "tool_loop_stopped": False,
    }
    last_prompt_tokens = 0
    last_fold_check_step = 0

    def _account_usage(response: dict[str, Any]) -> int:
        step_usage = response.get("usage") or {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            usage_totals[key] += int(step_usage.get(key) or 0)
        details = step_usage.get("prompt_tokens_details")
        if not isinstance(details, dict):
            details = {}
        cache_hit = int(
            step_usage.get("prompt_cache_hit_tokens")
            or step_usage.get("cached_tokens")
            or details.get("cached_tokens")
            or 0
        )
        usage_totals["cached_input_tokens"] += cache_hit
        step_prompt = int(step_usage.get("prompt_tokens") or 0)
        raw_miss = step_usage.get("prompt_cache_miss_tokens")
        usage_totals["prompt_cache_miss_tokens"] += (
            int(raw_miss) if isinstance(raw_miss, (int, float)) and not isinstance(raw_miss, bool)
            else max(0, step_prompt - cache_hit)
        )
        comp_details = step_usage.get("completion_tokens_details")
        if isinstance(comp_details, dict):
            usage_totals["reasoning_tokens"] += int(comp_details.get("reasoning_tokens") or 0)
        return step_prompt

    if on_log:
        ref_tag = f" refs={len(resolved_ref_dirs)}" if resolved_ref_dirs else ""
        on_log(
            f"[deepseek] starting model={resolved_model} effort={effective_effort} "
            f"session={resolved_session} sandbox={sandbox_mode} max_steps={effective_max_steps}{ref_tag}"
        )

    final_content = ""
    last_nonempty_content = ""

    def _stop_reason() -> str | None:
        if cancel_event.is_set():
            return "Task cancelled by user/orchestrator."
        if deadline is not None and time.monotonic() >= deadline:
            return f"DeepSeek task timed out after {timeout_seconds}s."
        return None

    def _fail(error: str) -> WorkerResult:
        store.save_session_messages(resolved_session, messages)
        return WorkerResult(
            ok=False,
            output=last_nonempty_content,
            session_id=resolved_session,
            error=error,
            usage=usage_totals,
            # Stopped (timeout/cancel/API error) mid-run: the in-flight request's tokens are not counted.
            usage_partial=usage_totals["steps"] > 0,
            raw_exit_code=1,
            files_touched=sorted(touched),
        )

    for step in range(1, effective_max_steps + 1):
        if reason := _stop_reason():
            return _fail(reason)

        stopping_tools = usage_totals["tool_loop_stopped"]
        is_final_step = step == effective_max_steps or stopping_tools
        if (
            (fold_prompt_tokens <= 0 or last_prompt_tokens >= fold_prompt_tokens)
            and step - last_fold_check_step >= fold_interval
        ):
            last_fold_check_step = step
            folded_messages = []
            folded_ids = _fold_old_tool_messages(messages, folded_messages=folded_messages)
            if folded_messages:
                usage_totals["fold_count"] += 1
                usage_totals["folded_messages"] += len(folded_messages)
                # A folded read is no longer "earlier output", so allow re-reading it.
                for key in [k for k, v in read_cache.items() if v.get("call_id") in folded_ids]:
                    del read_cache[key]
        payload: dict[str, Any] = {
            "model": resolved_model,
            "messages": messages,
        }
        ds_effort = {"low": "low", "medium": "medium", "high": "high", "xhigh": "max", "max": "max"}.get(effective_effort)
        if ds_effort and (resolved_model in ("deepseek-flash", "deepseek-v4-pro") or effective_effort in ("low", "high", "xhigh", "max")):
            payload["reasoning_effort"] = ds_effort
        # On the final step, force a text summary (tool_choice='none') so work is never lost to a hard cap.
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "none" if is_final_step else "auto"

        try:
            if stopping_tools:
                resp = _chat_completion(
                    base_url, api_key, payload, deadline=deadline, cancel_event=cancel_event, max_retries=0,
                )
            else:
                resp = _chat_completion(base_url, api_key, payload, deadline=deadline, cancel_event=cancel_event)
        except Exception as exc:  # noqa: BLE001
            return _fail(_stop_reason() or str(exc))
        # Failed attempts, including potentially billable timeouts, have no reported usage to count.
        # Account the response we already paid for BEFORE honouring a timeout/cancel that arrived meanwhile.
        usage_totals["steps"] = step
        last_prompt_tokens = _account_usage(resp)
        if reason := _stop_reason():
            return _fail(reason)

        choices = resp.get("choices") or []
        if not choices:
            return _fail(f"Empty response choices from DeepSeek API: {resp}")

        assistant_msg = choices[0].get("message") or {}
        tool_calls = assistant_msg.get("tool_calls") or []
        content = assistant_msg.get("content") or ""
        if content.strip():
            last_nonempty_content = content
        reasoning_content = assistant_msg.get("reasoning_content")

        stored_assistant: dict[str, Any] = {"role": "assistant", "content": content}
        if reasoning_content is not None:
            stored_assistant["reasoning_content"] = reasoning_content
        if is_final_step and tool_calls:
            # Preserve any text, but leave no unanswered tool calls in the saved session.
            if content.strip():
                messages.append(stored_assistant)
            break
        if not tool_calls:
            messages.append(stored_assistant)
            violations = _validate_worker_report(content)
            if (
                not stopping_tools and format_gate and violations and usage_totals["format_retry"] == 0
                and not cancel_event.is_set()
                and (deadline is None or deadline - time.monotonic() > FORMAT_RETRY_MIN_SECONDS)
            ):
                usage_totals["format_retry"] = 1
                nudge = {
                    "role": "user",
                    "content": (
                        f"Format issues: {', '.join(violations)}. "
                        "Preserve the facts. Start directly with '结论:' and include all seven fields in at most 25 lines. "
                        "Return only the report. Do not call tools."
                    ),
                }
                rewrite_payload = {**payload, "messages": [*messages, nudge], "tool_choice": "none"}
                try:
                    rewrite = _chat_completion(
                        base_url, api_key, rewrite_payload, deadline=deadline,
                        cancel_event=cancel_event, max_retries=0,
                    )
                except Exception:  # A format rewrite is best-effort.
                    pass
                else:
                    _account_usage(rewrite)
                    rewrite_choices = rewrite.get("choices") or []
                    if rewrite_choices:
                        revised_message = rewrite_choices[0].get("message") or {}
                        revised_content = revised_message.get("content")
                        if isinstance(revised_content, str) and revised_content.strip():
                            content = revised_content
                            messages.extend((nudge, {"role": "assistant", "content": content}))
            final_content = content or last_nonempty_content
            if stopping_tools and not final_content.strip():
                final_content = last_nonempty_content
            if stopping_tools and not final_content:
                final_content = f"Stopped repeated tool calls. Files touched: {sorted(touched)}"
            usage_totals["format_valid"] = not _validate_worker_report(final_content)
            store.save_session_messages(resolved_session, messages)
            if on_log:
                suffix = " (soft wrap-up)" if is_final_step else ""
                on_log(f"[deepseek] finished in {step} step(s), touched {len(touched)} file(s){suffix}")
            return WorkerResult(
                ok=True,
                output=final_content,
                session_id=resolved_session,
                usage=usage_totals,
                raw_exit_code=0,
                files_touched=sorted(touched),
            )

        for idx_call, call in enumerate(tool_calls):
            fn = call.get("function") or {}
            fn_name = fn.get("name", "")
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                parsed_args = {}

            if on_log:
                on_log(f"[deepseek] step {step} -> tool {fn_name}({list(parsed_args.keys())})")

            if reason := _stop_reason():
                return _fail(reason)
            repeat_key = None
            previous = None
            if fn_name != "read_file":
                canonical_args = json.dumps(parsed_args, sort_keys=True, separators=(",", ":"))
                repeat_key = (fn_name, hashlib.sha256(canonical_args.encode("utf-8")).digest())
                previous = repeated_calls.get(repeat_key)
            if previous is not None and previous[1] >= (2 if previous[0][1] else 4):
                usage_totals["repeat_blocked"] += 1
                usage_totals["tool_loop_stopped"] = True
                messages.append({
                    "role": "user",
                    "content": (
                        "[NO-PROGRESS] Repeated tool calls were stopped. "
                        "Summarize completed work, results, and remaining blockers without tools."
                    ),
                })
                break
            tool_out = _execute_tool(
                fn_name,
                parsed_args,
                working_dir,
                sandbox_mode,
                touched,
                read_only_dirs=resolved_ref_dirs,
                cancel_event=cancel_event,
                deadline=deadline,
                read_cache=read_cache,
                call_id=str(call.get("id") or f"call_{step}"),
            )
            if repeat_key is not None:
                outcome = _repeat_outcome(fn_name, tool_out)
                if outcome is None:
                    repeated_calls.pop(repeat_key, None)
                else:
                    unchanged = previous is not None and previous[0] == outcome
                    count = previous[1] + 1 if unchanged else 1
                    if fn_name in ("write_file", "edit_file") and not outcome[1] and not unchanged:
                        repeated_calls.clear()
                    repeated_calls[repeat_key] = (outcome, count)
                    if count == (2 if outcome[1] else 3):
                        usage_totals["repeat_nudges"] += 1
                        tool_out += (
                            "\n\n[NO-PROGRESS] This tool call returned the same result repeatedly. "
                            "Change the arguments or approach, or summarize the work so far."
                        )
            # Keep the saved session resumable if a batch stops between calls.
            if idx_call == 0:
                stored_assistant["tool_calls"] = []
                messages.append(stored_assistant)
            stored_assistant["tool_calls"].append(call)
            # Soft wrap-up nudge on the penultimate step so the final turn delivers a complete conclusion
            if step == effective_max_steps - 1 and idx_call == len(tool_calls) - 1:
                tool_out += (
                    f"\n\n[BUDGET NOTICE] Step {step}/{effective_max_steps} completed. "
                    "Only 1 final step remains and tool calls will be disabled next turn. "
                    "Synthesize and output your complete, structured final answer and summary of files touched now."
                )
                if on_log:
                    on_log(f"[deepseek] step {step}/{effective_max_steps} -> injecting soft wrap-up notice")

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(call.get("id") or f"call_{step}"),
                    "content": tool_out,
                }
            )
            if reason := _stop_reason():
                return _fail(reason)

    usage_totals["truncated"] = True
    store.save_session_messages(resolved_session, messages)
    stop_summary = (
        "Stopped repeated tool calls."
        if usage_totals["tool_loop_stopped"] else f"Reached max_steps ({effective_max_steps})."
    )
    return WorkerResult(
        ok=True,
        output=final_content or last_nonempty_content or f"{stop_summary} Files touched: {sorted(touched)}",
        session_id=resolved_session,
        usage=usage_totals,
        raw_exit_code=0,
        files_touched=sorted(touched),
    )
