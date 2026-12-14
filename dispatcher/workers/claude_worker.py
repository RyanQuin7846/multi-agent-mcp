"""Claude Code CLI worker adapter (subscription login, headless -p & --resume)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from .base import LogCallback, WorkerResult, find_executable, run_subprocess_cancellable, windows_no_window_kwargs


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


def _extract_json_payload(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    # Fallback: scan lines from the bottom in case non-JSON warnings preceded JSON output.
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                data = json.loads(stripped)
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                continue
    return None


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
    binary = find_executable("claude", "CLAUDE_BIN")
    if not binary:
        return WorkerResult(
            ok=False,
            output="",
            error="Claude Code CLI (`claude`) 未安装或不在 PATH 中，请先安装并完成订阅登录，或配置 CLAUDE_BIN。",
            raw_exit_code=127,
        )

    effective_model = (model or os.environ.get("CLAUDE_MODEL", "")).strip() or None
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

    payload = _extract_json_payload(stdout_text)
    if payload is not None:
        resolved_session = payload.get("session_id") or session_id
        result_text = payload.get("result")
        if result_text is None:
            result_text = json.dumps(payload, ensure_ascii=False, indent=2)
        is_error = bool(payload.get("is_error")) or exit_code != 0
        usage: dict[str, Any] = {}
        if isinstance(payload.get("usage"), dict):
            usage = payload["usage"]
        if "total_cost_usd" in payload:
            usage["total_cost_usd"] = payload["total_cost_usd"]
        if "num_turns" in payload:
            usage["num_turns"] = payload["num_turns"]

        return WorkerResult(
            ok=not is_error,
            output=str(result_text),
            session_id=resolved_session,
            error=(stderr_text.strip() or str(result_text)) if is_error else None,
            usage=usage,
            raw_exit_code=exit_code,
        )

    ok = exit_code == 0
    return WorkerResult(
        ok=ok,
        output=stdout_text.strip(),
        session_id=session_id,
        error=None if ok else (stderr_text.strip() or stdout_text.strip() or f"claude exited with {exit_code}"),
        raw_exit_code=exit_code,
    )
