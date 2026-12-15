"""OpenAI Codex CLI worker adapter (subscription login, codex exec & codex exec resume)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from .base import (
    LogCallback,
    WorkerResult,
    _build_windows_safe_cmd,
    build_sanitized_subprocess_env,
    find_executable,
    run_subprocess_cancellable,
    validate_cli_arg,
    windows_no_window_kwargs,
)
from ..usage import TIMEOUT_MARKER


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
            env=build_sanitized_subprocess_env(),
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


def _resume_args(binary: str, session_id: str, sandbox: str, on_log: LogCallback | None) -> list[str]:
    """Place the sandbox flag on the subcommand that owns it in this CLI."""
    try:
        help_result = subprocess.run(
            _build_windows_safe_cmd([binary, "exec", "resume", "--help"]),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=3, check=False, env=build_sanitized_subprocess_env(),
            **windows_no_window_kwargs(),
        )
        help_text = (help_result.stdout or help_result.stderr or "").strip() if help_result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        help_text = ""

    if help_text:
        match = re.search(r"(?m)^\s*(-s|--sandbox)(?=[,\s=]|$)", help_text)
        if match:
            return ["exec", "resume", session_id, match.group(1), sandbox]
        # Current Codex accepts -s on exec before resume, not after it.
        return ["exec", "-s", sandbox, "resume", session_id]

    # Wrappers without help must still accept an explicit sandbox flag.
    # Never retry a rejected flag by silently dropping it.
    if sandbox != "workspace-write":
        raise ValueError(f"Cannot verify Codex resume sandbox support for {sandbox}.")
    if on_log:
        on_log("[codex] resume help unavailable, requesting -s workspace-write (support unverified)")
    return ["exec", "resume", session_id, "-s", sandbox]


def _parse_codex_jsonl(raw_stdout: str) -> tuple[str | None, str, dict[str, Any]]:
    """Extract thread_id/session_id, last assistant message, and usage from codex --json JSONL."""
    thread_id: str | None = None
    messages: list[str] = []
    usage: dict[str, Any] = {}
    running_usage: dict[str, Any] = {}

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
        else:
            # Running token_count events (info.total_token_usage) give a partial tally if no turn.completed arrives.
            body = event.get("payload") if isinstance(event.get("payload"), dict) else event
            info = body.get("info") if isinstance(body.get("info"), dict) else {}
            if body.get("type") == "token_count" and isinstance(info.get("total_token_usage"), dict):
                running_usage = info["total_token_usage"]

        # Capture assistant text across common Codex JSONL event shapes
        item = event.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                messages.append(text.strip())
        elif event.get("type") in ("agent_message", "message", "final_answer") and event.get("role") in (
            None, "assistant", "agent"
        ):
            text = event.get("text") or event.get("content") or event.get("message")
            if isinstance(text, str) and text.strip():
                messages.append(text.strip())

    last_msg = messages[-1] if messages else ""
    return thread_id, last_msg, usage or running_usage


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
    effective_model = model if model is not None else os.environ.get("CODEX_MODEL") or None
    if effective_model is not None:
        validate_cli_arg(effective_model, "model")
    if session_id is not None:
        validate_cli_arg(session_id, "session_id")
    if sandbox_mode not in SANDBOX_MAP:
        raise ValueError(f"Invalid Codex sandbox_mode: {sandbox_mode}")

    binary = find_executable("codex", "CODEX_BIN")
    if not binary:
        return WorkerResult(
            ok=False,
            output="",
            error="OpenAI Codex CLI (`codex`) 未安装或不在 PATH 中，请先安装并运行 `codex login` 完成订阅登录，或配置 CODEX_BIN。",
            raw_exit_code=127,
        )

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

    codex_sandbox = SANDBOX_MAP[sandbox_mode]
    args = _resume_args(binary, session_id, codex_sandbox, on_log) if session_id else ["exec", "-s", codex_sandbox]
    fd, tmp_out_name = tempfile.mkstemp(prefix="codex_last_", suffix=".txt")
    os.close(fd)
    tmp_out = Path(tmp_out_name)

    try:
        cmd = [
            binary, *args, "--json", "--skip-git-repo-check",
            "-c", 'approval_policy="never"', "-o", str(tmp_out),
        ]

        if effective_model:
            cmd.extend(["-m", effective_model])
        if effective_effort:
            cmd.extend(["-c", f'model_reasoning_effort="{effective_effort}"'])
        # Read prompt from stdin (`-`) to avoid Windows command-line quoting/length issues.
        cmd.append("-")

        if on_log:
            mode_note = f"resume={session_id}" if session_id else "new-session"
            on_log(
                f"[codex] launching ({mode_note}, requested sandbox={codex_sandbox}, "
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
            _, _, partial_usage = _parse_codex_jsonl(stdout_text)
            return WorkerResult(
                ok=False,
                output="",
                session_id=session_id,
                error="Task cancelled by user/orchestrator.",
                usage=partial_usage,
                usage_partial=bool(partial_usage),
                raw_exit_code=exit_code,
            )

        parsed_thread_id, parsed_msg, usage = _parse_codex_jsonl(stdout_text)
        # A timed-out run only has whatever turn.completed events were flushed before the kill: a lower bound.
        usage_partial = bool(usage) and TIMEOUT_MARKER in stderr_text
        resolved_session = parsed_thread_id or session_id

        file_msg = ""
        if tmp_out.exists():
            try:
                file_msg = tmp_out.read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeDecodeError):
                file_msg = ""

        final_output = file_msg or parsed_msg
        ok = exit_code == 0 and bool(final_output)
        reason = f"codex exited with {exit_code}" if exit_code else "Codex returned no agent message or result file."
        return WorkerResult(
            ok=ok,
            output=final_output,
            session_id=resolved_session,
            error=None if ok else (stderr_text.strip() or reason),
            usage=usage,
            usage_partial=usage_partial,
            raw_exit_code=exit_code,
        )
    finally:
        try:
            tmp_out.unlink(missing_ok=True)
        except OSError:
            pass
