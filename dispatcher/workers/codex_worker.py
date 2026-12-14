"""OpenAI Codex CLI worker adapter (subscription login, codex exec & codex exec resume)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from .base import LogCallback, WorkerResult, find_executable, run_subprocess_cancellable, windows_no_window_kwargs


SANDBOX_MAP = {
    "read-only": "read-only",
    "workspace-write": "workspace-write",
    "full-access": "danger-full-access",
}


EFFORT_MAP = {
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "xhigh",
    "max": "xhigh",
}


def check_codex_health() -> dict[str, Any]:
    binary = find_executable("codex", "CODEX_BIN")
    default_model = os.environ.get("CODEX_MODEL", "").strip() or None
    default_effort = os.environ.get("CODEX_EFFORT", "").strip().lower() or None
    if not binary:
        return {
            "available": False,
            "binary": None,
            "version": None,
            "default_model": default_model,
            "default_effort": default_effort,
            "hint": "未找到 codex CLI。请先运行 `npm i -g @openai/codex` 安装，并执行 `codex login` 完成订阅登录；如已在自定义路径，请在 mcp_config.json 设置 CODEX_BIN。",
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
            "default_model": default_model or "(config.toml default)",
            "default_effort": default_effort or "(config.toml default)",
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "binary": binary, "version": None, "hint": str(exc)}


def _parse_codex_jsonl(raw_stdout: str) -> tuple[str | None, str, dict[str, Any]]:
    """Extract thread_id/session_id, last assistant message, and usage from codex --json JSONL."""
    thread_id: str | None = None
    messages: list[str] = []
    usage: dict[str, Any] = {}

    for line in raw_stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue

        if not thread_id:
            for key in ("thread_id", "session_id"):
                if isinstance(event.get(key), str) and event[key]:
                    thread_id = event[key]
                    break

        if isinstance(event.get("usage"), dict):
            usage = event["usage"]

        # Capture assistant text across common Codex JSONL event shapes
        item = event.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                messages.append(text.strip())
        elif event.get("type") in ("agent_message", "message", "final_answer"):
            text = event.get("text") or event.get("content") or event.get("message")
            if isinstance(text, str) and text.strip():
                messages.append(text.strip())

    last_msg = messages[-1] if messages else ""
    return thread_id, last_msg, usage


def run_codex_task(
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
    binary = find_executable("codex", "CODEX_BIN")
    if not binary:
        return WorkerResult(
            ok=False,
            output="",
            error="OpenAI Codex CLI (`codex`) 未安装或不在 PATH 中，请先安装并运行 `codex login` 完成订阅登录，或配置 CODEX_BIN。",
            raw_exit_code=127,
        )

    effective_model = (model or os.environ.get("CODEX_MODEL", "")).strip() or None
    raw_effort = (reasoning_effort or os.environ.get("CODEX_EFFORT", "")).strip().lower() or None
    effective_effort = None
    if raw_effort:
        if raw_effort not in EFFORT_MAP:
            return WorkerResult(
                ok=False,
                output="",
                session_id=session_id,
                error=f"Invalid Codex reasoning_effort '{raw_effort}'. Must be one of: {sorted(EFFORT_MAP)}",
                raw_exit_code=2,
            )
        effective_effort = EFFORT_MAP[raw_effort]

    codex_sandbox = SANDBOX_MAP.get(sandbox_mode, "workspace-write")
    fd, tmp_out_name = tempfile.mkstemp(prefix="codex_last_", suffix=".txt")
    os.close(fd)
    tmp_out = Path(tmp_out_name)

    try:
        if session_id:
            cmd = [
                binary,
                "exec",
                "resume",
                session_id,
                "--json",
                "--skip-git-repo-check",
                "-c",
                'approval_policy="never"',
                "-o",
                str(tmp_out),
            ]
        else:
            cmd = [
                binary,
                "exec",
                "--json",
                "--skip-git-repo-check",
                "-s",
                codex_sandbox,
                "-c",
                'approval_policy="never"',
                "-o",
                str(tmp_out),
            ]

        if effective_model:
            cmd.extend(["-m", effective_model])
        if effective_effort:
            cmd.extend(["-c", f'model_reasoning_effort="{effective_effort}"'])
        # Read prompt from stdin (`-`) to avoid Windows command-line quoting/length issues.
        cmd.append("-")

        if on_log:
            mode_note = f"resume={session_id}" if session_id else f"new-session, sandbox={codex_sandbox}"
            on_log(
                f"[codex] launching ({mode_note}, "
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
                output="",
                session_id=session_id,
                error="Task cancelled by user/orchestrator.",
                raw_exit_code=exit_code,
            )

        parsed_thread_id, parsed_msg, usage = _parse_codex_jsonl(stdout_text)
        resolved_session = parsed_thread_id or session_id

        file_msg = ""
        if tmp_out.exists():
            try:
                file_msg = tmp_out.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                file_msg = ""

        final_output = file_msg or parsed_msg or stdout_text.strip()
        ok = exit_code == 0
        return WorkerResult(
            ok=ok,
            output=final_output,
            session_id=resolved_session,
            error=None if ok else (stderr_text.strip() or final_output or f"codex exited with {exit_code}"),
            usage=usage,
            raw_exit_code=exit_code,
        )
    finally:
        try:
            tmp_out.unlink(missing_ok=True)
        except OSError:
            pass
