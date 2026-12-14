"""Claude Code CLI worker adapter (subscription login, headless -p & --resume)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from .base import (
    LogCallback,
    WorkerResult,
    build_sanitized_subprocess_env,
    find_executable,
    run_subprocess_cancellable,
    validate_cli_arg,
    windows_no_window_kwargs,
)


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
            "hint": "未找到 claude CLI。请先安装 Claude Code CLI（如 npm i -g @anthropic-ai/claude-code 或官方安装器）并运行 `claude` 完成订阅登录；如已在自定义路径，请在 mcp_config.json 设置 CLAUDE_BIN。",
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
            env=build_sanitized_subprocess_env(),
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


def _extract_claude_payload(raw: str) -> dict[str, Any] | None:
    text = raw.removeprefix("\ufeff").strip()
    if not text:
        return None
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
            error="Claude Code CLI (`claude`) 未安装或不在 PATH 中，请先安装并完成订阅登录，或配置 CLAUDE_BIN。",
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
    cmd: list[str] = [
        binary,
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        perm_mode,
    ]
    if session_id:
        cmd.extend(["--resume", session_id])
    if effective_model:
        cmd.extend(["--model", effective_model])
    if effective_effort:
        cmd.extend(["--effort", effective_effort])

    if on_log:
        mode_note = f"resume={session_id}" if session_id else "new-session"
        on_log(
            f"[claude] launching ({mode_note}, permission={perm_mode}, "
            f"model={effective_model or 'default'}, effort={effective_effort or 'default'})"
        )

    exit_code, stdout_text, stderr_text, cancelled = run_subprocess_cancellable(
        cmd=cmd,
        cwd=working_dir,
        stdin_text=prompt,
        cancel_event=cancel_event,
        on_log=on_log,
        timeout_seconds=timeout_seconds,
    )

    if cancelled:
        return WorkerResult(
            ok=False,
            output=stdout_text.strip(),
            session_id=session_id,
            error="Task cancelled by user/orchestrator.",
            raw_exit_code=exit_code,
        )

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
    return WorkerResult(
        ok=error is None,
        output=result_text,
        session_id=payload.get("session_id") or session_id,
        error=error,
        usage=usage,
        raw_exit_code=exit_code,
    )
