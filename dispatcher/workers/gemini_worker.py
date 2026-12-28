"""Opt-in Gemini adapter for the native Antigravity CLI."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..quota import _default_worker_effort, resolve_worker_default_model
from ..usage import TIMEOUT_MARKER
from .base import (
    LogCallback,
    WorkerResult,
    build_sanitized_subprocess_env,
    child_env_for_worker,
    is_worker_enabled,
    worker_disabled_error,
    find_executable,
    run_no_child_subprocess,
    run_subprocess_cancellable,
    validate_cli_arg,
)

_MODES = {"read-only": "plan", "workspace-write": "accept-edits", "full-access": "accept-edits"}


def gemini_enabled() -> bool:
    return is_worker_enabled("gemini")


def find_agy_binary() -> str | None:
    binary = find_executable("agy", "AGY_BIN")
    if binary and Path(binary).suffix.lower() in (".cmd", ".bat"):
        # The prompt travels on argv. Never route it through cmd.exe.
        native = Path(binary).with_suffix(".exe")
        return str(native) if native.is_file() else shutil.which("agy.exe")
    return binary


def check_gemini() -> dict[str, Any]:
    enabled = gemini_enabled()
    binary = find_agy_binary()
    info = {
        "enabled": enabled,
        "available": bool(binary and enabled),
        "binary": binary,
        "version": None,
        "default_model": resolve_worker_default_model("gemini"),
        "default_effort": _default_worker_effort("gemini"),
    }
    if not enabled:
        info["hint"] = worker_disabled_error("gemini")
    elif binary:
        try:
            version = run_no_child_subprocess(
                [binary, "--version"], timeout=3, env=child_env_for_worker("gemini", build_sanitized_subprocess_env())
            )
            if version.returncode == 0 and version.stdout.strip():
                info["version"] = version.stdout.strip().splitlines()[0]
        except (OSError, subprocess.SubprocessError):
            pass  # Version reporting is optional.
    return info


def _last_object(stdout: str) -> dict[str, Any]:
    # Decode whole records so nested usage objects in pretty JSON aren't mistaken for results.
    decoder = json.JSONDecoder()
    last = {}
    pos = 0
    while pos < len(stdout):
        if stdout[pos].isspace():
            pos += 1
            continue
        if stdout[pos] in "{[":
            try:
                value, pos = decoder.raw_decode(stdout, pos)
            except ValueError:
                pass
            else:
                if isinstance(value, dict):
                    last = value
                continue
        newline = stdout.find("\n", pos)
        if newline < 0:
            break
        pos = newline + 1
    return last


def run_gemini_task(
    prompt: str,
    working_dir: Path,
    cancel_event: threading.Event | None = None,
    session_id: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    sandbox_mode: str = "workspace-write",
    timeout_seconds: int = 900,
    on_log: LogCallback | None = None,
    on_cancel_handle: Callable[[Callable[[], None]], None] | None = None,
    read_only_dirs: list[Path] | None = None,
) -> WorkerResult:
    if not gemini_enabled():
        return WorkerResult(False, "", error=worker_disabled_error("gemini"), raw_exit_code=2)
    if "\x00" in prompt:
        return WorkerResult(False, "", error="Gemini prompt contains NUL", raw_exit_code=2)
    if len(prompt) > 30000:
        return WorkerResult(False, "", error="Gemini prompt exceeds 30000 characters (Windows argv limit)", raw_exit_code=2)
    if sandbox_mode not in _MODES:
        return WorkerResult(False, "", error="Invalid Gemini sandbox_mode", raw_exit_code=2)
    if model is None:
        model = resolve_worker_default_model("gemini", reasoning_effort)
    validate_cli_arg(model, "model")
    if session_id is not None:
        validate_cli_arg(session_id, "session_id")
    binary = find_agy_binary()
    if not binary:
        return WorkerResult(False, "", error="Native agy CLI not found; set AGY_BIN", raw_exit_code=127)

    # manager embeds read_only_dirs in the prompt. --add-dir would grant write access.
    mode = _MODES[sandbox_mode]
    cmd = [
        binary, "-p", prompt, "--model", model, "--mode", mode,
        "--output-format", "json", "--print-timeout", f"{int(timeout_seconds)}s",
    ]
    if sandbox_mode == "full-access":
        cmd.append("--dangerously-skip-permissions")
    # agy 1.6.3 documents --conversation for resume only. Its stream-json
    # option alone does not guarantee an early ID or the same final JSON schema.
    if session_id:
        cmd.extend(["--conversation", session_id])

    cancel_event = cancel_event or threading.Event()
    if on_cancel_handle:
        on_cancel_handle(cancel_event.set)
    if on_log:
        on_log(f"[gemini] launching (model={model}, mode={mode})")
    try:
        code, stdout, stderr, cancelled = run_subprocess_cancellable(
            cmd=cmd, cwd=working_dir, stdin_text="", cancel_event=cancel_event,
            timeout_seconds=timeout_seconds + 15, env=child_env_for_worker("gemini", build_sanitized_subprocess_env()),
        )
    except subprocess.TimeoutExpired:
        code, stdout, stderr, cancelled = -1, "", TIMEOUT_MARKER, False
    payload = _last_object(stdout)
    response = payload.get("response")
    conversation = payload.get("conversation_id")
    raw = payload.get("usage")
    raw = raw if isinstance(raw, dict) else {}
    keys = ("input_tokens", "output_tokens", "cache_read_tokens", "thinking_tokens")
    usage = {k: raw[k] for k in keys if k in raw}
    turns = payload.get("num_turns", raw.get("num_turns"))
    if turns is not None:
        usage["turns_or_steps"] = turns

    error = None
    if cancelled:
        error = "Gemini task cancelled"
    elif TIMEOUT_MARKER in stderr or payload.get("status") in ("TIMEOUT", "TIMED_OUT"):
        error = "Gemini task timed out"
    elif code or payload.get("status") != "SUCCESS" or not isinstance(response, str) or not response.strip():
        error = str(payload.get("error") or stderr.strip() or f"Invalid Gemini JSON result (exit {code})")[:500]
    if on_log:
        on_log(f"[gemini] done (exit={code}, ok={error is None})")
    return WorkerResult(
        ok=error is None, output=response if error is None else "", error=error,
        session_id=conversation if isinstance(conversation, str) and conversation else session_id,
        usage=usage, raw_exit_code=code,
    )
