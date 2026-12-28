"""Claude Code CLI worker adapter (subscription login, headless -p & --resume)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any

from .base import (
    LogCallback,
    WorkerResult,
    build_sanitized_subprocess_env,
    child_env_for_worker,
    find_executable,
    run_subprocess_cancellable,
    validate_cli_arg,
    windows_no_window_kwargs,
)
from ..credentials import _redact_credentials
from ..usage import TIMEOUT_MARKER, merge_usage, strip_lists


PERMISSION_MAP = {
    "read-only": "plan",
    "workspace-write": "acceptEdits",
    "full-access": "bypassPermissions",
}


VALID_EFFORTS = {"low", "medium", "high", "xhigh", "max"}


def check_claude_health() -> dict[str, Any]:
    binary = find_executable("claude", "CLAUDE_BIN")
    default_model = os.environ.get("CLAUDE_MODEL", "").strip() or None
    default_effort = os.environ.get("CLAUDE_EFFORT", "").strip().lower() or None
    if not binary:
        return {
            "available": False,
            "binary": None,
            "version": None,
            "default_model": default_model,
            "default_effort": default_effort,
            "hint": "Claude CLI not found. Install Claude Code with `npm i -g @anthropic-ai/claude-code` or the official installer, then run `claude` to sign in with your subscription. For a custom path, set CLAUDE_BIN in mcp_config.json.",
        }
    try:
        cmd = ["cmd.exe", "/c", binary, "--version"] if (os.name == "nt" and binary.lower().endswith((".cmd", ".bat"))) else [binary, "--version"]
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            env=child_env_for_worker("claude", build_sanitized_subprocess_env()),
            **windows_no_window_kwargs(),
        )
        version = (res.stdout or res.stderr).strip().splitlines()[0] if (res.stdout or res.stderr).strip() else "unknown"
        return {
            "available": res.returncode == 0,
            "binary": binary,
            "version": version,
            "default_model": default_model or "(CLI default)",
            "default_effort": default_effort or "(CLI default)",
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "binary": binary, "version": None, "hint": str(exc)}


_STREAM_EVENT_TYPES = frozenset({"system", "assistant", "user", "result", "stream_event", "rate_limit_event"})
_FILE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})


def _stream_events(raw: str) -> list[dict[str, Any]]:
    """Parse the ``stream-json`` events (one object per line) out of CLI stdout."""
    events = (_try_json_dict(line.strip()) for line in (raw or "").removeprefix("\ufeff").splitlines())
    return [ev for ev in events if ev is not None and ev.get("type") in _STREAM_EVENT_TYPES]


def _content_blocks(event: dict[str, Any]) -> list[dict[str, Any]]:
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _extract_claude_files_touched(raw: str) -> list[str]:
    """Paths passed to file-editing tools, in first-use order; calls that returned an error are skipped."""
    calls: list[tuple[str, str]] = []
    failed: set[str] = set()
    for event in _stream_events(raw):
        for block in _content_blocks(event):
            if block.get("type") == "tool_result" and block.get("is_error"):
                failed.add(str(block.get("tool_use_id")))
            elif block.get("type") == "tool_use" and block.get("name") in _FILE_TOOLS:
                args = block.get("input")
                if not isinstance(args, dict):
                    continue
                path = args.get("file_path") or args.get("notebook_path")
                if isinstance(path, str) and path:
                    calls.append((str(block.get("id")), path))
    return list(dict.fromkeys(path for call_id, path in calls if call_id not in failed))


def _partial_claude_output(raw: str) -> str:
    """Readable output of a killed run: the result or assistant text, never the raw event stream."""
    events = _stream_events(raw)
    if not events:
        return raw.strip()
    result = (_extract_claude_payload(raw) or {}).get("result")
    if isinstance(result, str) and result.strip():
        return result
    return "\n\n".join(
        str(block["text"])
        for event in events if event.get("type") == "assistant"
        for block in _content_blocks(event) if block.get("type") == "text" and block.get("text")
    )


def _clip(value: Any) -> str:
    # Redact before truncating so a cut credential can't slip past the filter.
    return " ".join(_redact_credentials(str(value)).split())[:160]


def _describe_stream_event(event: dict[str, Any]) -> list[str]:
    """Short progress lines for one event. Tool results are omitted to keep file contents out of the trace."""
    kind = event.get("type")
    if kind == "system":
        return ["Session started"] if event.get("subtype") == "init" else []
    if kind == "result":
        parts = []
        if isinstance(event.get("duration_api_ms"), (int, float)):
            parts.append(f"API {round(event['duration_api_ms'] / 1000, 1)}s")
        if isinstance(event.get("total_cost_usd"), (int, float)):
            parts.append(f"${event['total_cost_usd']:.2f}")
        head = "Finished with error" if event.get("is_error") else "Completed"
        return [f"{head} ({' · '.join(parts)})" if parts else head]
    if kind != "assistant":
        return []
    lines = []
    for block in _content_blocks(event):
        btype = block.get("type")
        if btype == "text" and block.get("text"):
            lines.append(f"💬 {_clip(block['text'])}")
        elif btype == "thinking":
            lines.append("💭 Reasoning...")
        elif btype == "tool_use":
            args = block.get("input") if isinstance(block.get("input"), dict) else {}
            target = next(
                (args[key] for key in ("command", "file_path", "notebook_path", "pattern", "description") if args.get(key)),
                "",
            )
            lines.append(f"⚙️ {block.get('name')} {_clip(target)}".rstrip())
    return lines


def _stream_logger(on_log: LogCallback) -> LogCallback:
    """Replace raw stdout events with progress lines; long JSON would otherwise be cut off in the task log."""
    def _log(line: str) -> None:
        event = _try_json_dict(line[6:].strip()) if line.startswith("[out] ") else None
        if event is None or event.get("type") not in _STREAM_EVENT_TYPES:
            on_log(line)
            return
        for text in _describe_stream_event(event):
            on_log(f"[claude] {text}")

    return _log


def _extract_claude_payload(raw: str) -> dict[str, Any] | None:
    text = raw.removeprefix("\ufeff").strip()
    if not text:
        return None
    events = _stream_events(text)
    if events:
        for event in reversed(events):
            if event.get("type") == "result":
                return event
        # Killed before the final event: only the session id is trustworthy.
        session = next((ev["session_id"] for ev in events if ev.get("session_id")), None)
        return {"session_id": session} if session else {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass

    # Fallback: scan lines from the bottom in case non-JSON warnings preceded JSON output.
    lines = text.splitlines()
    for line in reversed(lines):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                data = json.loads(stripped)
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                continue
    # Some wrappers print the answer directly. Reject malformed JSON and
    # diagnostic-only output instead of presenting them as a successful result.
    if any(line.lstrip().startswith(("{", "[")) for line in lines):
        return None
    if all(line.strip().lower().startswith(("warning:", "error:", "fatal:")) for line in lines if line.strip()):
        return None
    return {"result": text}


def _extract_partial_claude_usage(raw: str) -> dict[str, Any]:
    """Best-effort usage from stdout of a killed run (timeout/cancel).

    Handles (a) a complete/result-like JSON line that was flushed before the kill and (b) stream-json style
    ``assistant`` events carrying ``message.usage`` (de-duplicated per message id, then summed). Returns ``{}``
    when nothing usable was received.
    """
    text = (raw or "").removeprefix("﻿")
    if not text.strip():
        return {}
    events: list[dict[str, Any]] = []
    whole = _try_json_dict(text.strip())
    if whole is not None:
        events.append(whole)
    else:
        for line in text.splitlines():
            ev = _try_json_dict(line.strip())
            if ev is not None:
                events.append(ev)

    final: dict[str, Any] | None = None
    per_message: dict[str, dict[str, Any]] = {}
    for idx, ev in enumerate(events):
        usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else None
        if usage is not None and ("total_cost_usd" in ev or ev.get("type") == "result" or "result" in ev):
            final = dict(usage)
            for key in ("total_cost_usd", "num_turns"):
                if key in ev:
                    final[key] = ev[key]
            continue
        msg = ev.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
            per_message[str(msg.get("id") or f"idx{idx}")] = msg["usage"]
    if final is not None:
        return final
    if not per_message:
        return {}
    merged: dict[str, Any] = {}
    for u in per_message.values():
        merged = merge_usage(merged, strip_lists(u))
    merged["num_turns"] = len(per_message)
    return merged


def _try_json_dict(text: str) -> dict[str, Any] | None:
    if not text.startswith("{"):
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def run_claude_task(
    prompt: str,
    working_dir: Path,
    cancel_event: threading.Event,
    session_id: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    sandbox_mode: str = "workspace-write",
    timeout_seconds: int = 900,
    on_log: LogCallback | None = None,
) -> WorkerResult:
    effective_model = model if model is not None else os.environ.get("CLAUDE_MODEL") or None
    if effective_model is not None:
        validate_cli_arg(effective_model, "model")
    if session_id is not None:
        validate_cli_arg(session_id, "session_id")

    binary = find_executable("claude", "CLAUDE_BIN")
    if not binary:
        return WorkerResult(
            ok=False,
            output="",
            error="Claude Code CLI (`claude`) is missing or not on PATH. Install it and sign in with your subscription, or set CLAUDE_BIN.",
            raw_exit_code=127,
        )

    effective_effort = (reasoning_effort or os.environ.get("CLAUDE_EFFORT", "")).strip().lower() or None
    if effective_effort and effective_effort not in VALID_EFFORTS:
        return WorkerResult(
            ok=False,
            output="",
            session_id=session_id,
            error=f"Invalid Claude reasoning_effort '{effective_effort}'. Must be one of: {sorted(VALID_EFFORTS)}",
            raw_exit_code=2,
        )

    perm_mode = PERMISSION_MAP.get(sandbox_mode, "acceptEdits")
    # A run killed early may not have printed its session id yet.
    # Choose it up front for new sessions so a timed-out or cancelled task can still be resumed.
    effective_session_id = session_id or str(uuid.uuid4())
    cmd: list[str] = [
        binary,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",  # required by the CLI for stream-json with -p
        "--permission-mode",
        perm_mode,
        "--resume" if session_id else "--session-id",
        effective_session_id,
    ]
    if effective_model:
        cmd.extend(["--model", effective_model])
    if effective_effort:
        cmd.extend(["--effort", effective_effort])

    if on_log:
        mode_note = f"resume={session_id}" if session_id else f"new-session={effective_session_id}"
        on_log(
            f"[claude] launching ({mode_note}, permission={perm_mode}, "
            f"model={effective_model or 'default'}, effort={effective_effort or 'default'})"
        )

    exit_code, stdout_text, stderr_text, cancelled = run_subprocess_cancellable(
        cmd=cmd,
        cwd=working_dir,
        stdin_text=prompt,
        cancel_event=cancel_event,
        on_log=_stream_logger(on_log) if on_log else None,
        timeout_seconds=timeout_seconds,
        env=child_env_for_worker("claude", build_sanitized_subprocess_env()),
    )
    files_touched = _extract_claude_files_touched(stdout_text)

    if cancelled:
        partial = _extract_partial_claude_usage(stdout_text)
        return WorkerResult(
            ok=False,
            output=_partial_claude_output(stdout_text),
            files_touched=files_touched,
            session_id=(_extract_claude_payload(stdout_text) or {}).get("session_id") or effective_session_id,
            error="Task cancelled by user/orchestrator.",
            usage=partial,
            usage_partial=bool(partial),
            raw_exit_code=exit_code,
        )

    timed_out = TIMEOUT_MARKER in stderr_text
    payload = _extract_claude_payload(stdout_text) or {}
    result_text = payload.get("result")
    if not isinstance(result_text, str) or not result_text.strip():
        result_text = ""
    error = None
    if payload.get("is_error") or exit_code != 0:
        error = stderr_text.strip() or result_text or str(payload.get("error") or "Claude reported an error.")
    elif not result_text:
        error = stderr_text.strip() or "Claude returned no valid JSON result or text."
    usage = payload["usage"] if isinstance(payload.get("usage"), dict) else {}
    for key in ("total_cost_usd", "num_turns"):
        if key in payload:
            usage[key] = payload[key]
    usage_partial = False
    if timed_out and not usage:
        usage = _extract_partial_claude_usage(stdout_text)
        usage_partial = bool(usage)
    return WorkerResult(
        ok=error is None,
        output=result_text,
        session_id=payload.get("session_id") or effective_session_id,
        error=error,
        usage=usage,
        usage_partial=usage_partial,
        raw_exit_code=exit_code,
        files_touched=files_touched,
    )
