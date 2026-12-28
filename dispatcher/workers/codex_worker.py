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
    child_env_for_worker,
    find_executable,
    run_subprocess_cancellable,
    validate_cli_arg,
    windows_no_window_kwargs,
)
from ..usage import TIMEOUT_MARKER, merge_usage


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

_RESUME_ARGS_CACHE: dict[tuple[str, int, int], str] = {}
_RESUME_ARGS_CACHE_LOCK = threading.Lock()


def _binary_cache_key(binary: str) -> tuple[str, int, int] | None:
    try:
        st = os.stat(binary)
    except OSError:
        return None
    return (os.path.normcase(os.path.abspath(binary)), st.st_mtime_ns, st.st_size)


def _format_resume_args(mode: str, session_id: str, sandbox: str) -> list[str]:
    if mode in ("-s", "--sandbox"):
        return ["exec", "resume", session_id, mode, sandbox]
    return ["exec", "-s", sandbox, "resume", session_id]


def _headless_isolation_enabled() -> bool:
    return os.environ.get("CODEX_HEADLESS_ISOLATE", "1").strip().lower() not in ("0", "false", "no", "off")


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
            "hint": "Codex CLI not found. Run `npm i -g @openai/codex`, then `codex login` to sign in with your subscription. For a custom path, set CODEX_BIN in mcp_config.json.",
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
            env=child_env_for_worker("codex", build_sanitized_subprocess_env()),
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
    cache_key = _binary_cache_key(binary)
    if cache_key is not None:
        with _RESUME_ARGS_CACHE_LOCK:
            cached_mode = _RESUME_ARGS_CACHE.get(cache_key)
        if cached_mode is not None:
            return _format_resume_args(cached_mode, session_id, sandbox)

    try:
        help_result = subprocess.run(
            _build_windows_safe_cmd([binary, "exec", "resume", "--help"]),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=3, check=False, env=child_env_for_worker("codex", build_sanitized_subprocess_env()),
            **windows_no_window_kwargs(),
        )
        help_text = (help_result.stdout or help_result.stderr or "").strip() if help_result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        help_text = ""

    if help_text:
        match = re.search(r"(?m)^\s*(-s|--sandbox)(?=[,\s=]|$)", help_text)
        # Current Codex accepts -s on exec before resume, not after it.
        mode = match.group(1) if match else "exec_before_resume"
        if cache_key is not None:
            with _RESUME_ARGS_CACHE_LOCK:
                _RESUME_ARGS_CACHE[cache_key] = mode
        return _format_resume_args(mode, session_id, sandbox)

    # Wrappers without help must still accept an explicit sandbox flag.
    # Never retry a rejected flag by silently dropping it, and never cache transient probe failures.
    if sandbox != "workspace-write":
        raise ValueError(f"Cannot verify Codex resume sandbox support for {sandbox}.")
    if on_log:
        on_log("[codex] resume help unavailable, requesting -s workspace-write (support unverified)")
    return ["exec", "resume", session_id, "-s", sandbox]


def _token_usage_delta(current: dict[str, Any], previous: dict[str, Any]) -> dict[str, int]:
    delta = {}
    for key, value in current.items():
        if type(value) is int and value >= 0:
            old = previous.get(key, 0)
            delta[key] = max(0, value - old) if type(old) is int else value
    return delta


def _update_cumulative_baseline(previous: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, int]:
    """Merge cumulative counters without zeroing keys omitted from a partial snapshot."""
    merged = {
        key: value for key, value in (previous or {}).items()
        if type(value) is int and value >= 0
    }
    for key, value in current.items():
        if type(value) is int and value >= 0:
            merged[key] = max(merged.get(key, 0), value)
    return merged


def _parse_codex_jsonl(
    raw_stdout: str, *, resumed: bool = False
) -> tuple[str | None, str, dict[str, Any], bool]:
    """Extract session, last assistant message, and usage for this invocation."""
    thread_id: str | None = None
    messages: list[str] = []
    usage: dict[str, Any] = {}
    reported_usage: dict[str, Any] = {}
    running_usage: dict[str, Any] = {}
    previous_total: dict[str, Any] | None = None if resumed else {}
    turn_open = True  # Older wrappers omit turn.started.
    turn_started = False
    missing_final_usage = False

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

        body = event.get("payload") if isinstance(event.get("payload"), dict) else event
        event_type = body.get("type")
        event_usage = body.get("usage")
        if event_type in ("turn.started", "turn_started", "task_started"):
            turn_open = turn_started = True
            reported_usage = {}
            running_usage = {}
        elif event_type == "turn.completed":
            # Exec reports per-turn totals. They supersede any snapshots of that same turn.
            if isinstance(event_usage, dict) and event_usage:
                usage = merge_usage(usage, event_usage)
                if previous_total is not None:
                    # A wrapper may emit completion without a final token_count snapshot.
                    previous_total = merge_usage(previous_total, _token_usage_delta(event_usage, running_usage))
            else:
                usage = merge_usage(usage, reported_usage or running_usage)
                missing_final_usage = True
            turn_open = turn_started = False
            reported_usage = {}
            running_usage = {}
        elif event_type == "token_count":
            info = body.get("info")
            total = info.get("total_token_usage") if isinstance(info, dict) else None
            if isinstance(total, dict) and total:
                if previous_total is not None:
                    delta = _token_usage_delta(total, previous_total)
                else:
                    # The first resume snapshot can include prior turns. With no
                    # baseline, only a latest-request count observed in a started turn is attributable.
                    last = info.get("last_token_usage")
                    delta = _token_usage_delta(last, {}) if turn_started and isinstance(last, dict) else {}
                previous_total = _update_cumulative_baseline(previous_total, total)
                if turn_open and any(delta.values()):
                    running_usage = merge_usage(running_usage, delta)
                    reported_usage = {}
        elif turn_open and isinstance(event_usage, dict) and event_usage:
            reported_usage = event_usage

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
    usage = merge_usage(usage, reported_usage or running_usage)
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    if "total_tokens" in usage and type(input_tokens) is type(output_tokens) is int:
        # Some events omit this field. Derive it from both inclusive counts when available.
        usage["total_tokens"] = input_tokens + output_tokens
    usage_partial = bool(usage) and (missing_final_usage or (bool(running_usage) and not reported_usage))
    return thread_id, last_msg, usage, usage_partial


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
            error="OpenAI Codex CLI (`codex`) is missing or not on PATH. Install it and run `codex login` to sign in with your subscription, or set CODEX_BIN.",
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
            "-c", 'approval_policy="never"',
        ]
        if _headless_isolation_enabled():
            # Disable Codex Desktop notify hooks, MCP servers, and bundled plugins in headless dispatch.
            cmd.extend(["-c", "notify=[]", "-c", "mcp_servers={}", "-c", "plugins={}"])
        cmd.extend(["-o", str(tmp_out)])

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
            env=child_env_for_worker("codex", build_sanitized_subprocess_env()),
        )

        parsed_thread_id, parsed_msg, usage, usage_partial = _parse_codex_jsonl(
            stdout_text, resumed=session_id is not None
        )
        # On interruption, keep any flushed usage as a lower bound. Empty usage
        # remains missing, in line with the other workers.
        usage_partial |= bool(usage) and (cancelled or TIMEOUT_MARKER in stderr_text)
        # Codex 0.177.1 assigns the ID itself. exec --json emits thread.started
        # before turn.started, potentially before any rollout exists. If killed
        # earlier, only an existing resume ID is safe; --last can cross tasks.
        resolved_session = parsed_thread_id or session_id
        if cancelled:
            return WorkerResult(
                ok=False,
                output="",
                session_id=resolved_session,
                error="Task cancelled by user/orchestrator.",
                usage=usage,
                usage_partial=usage_partial,
                raw_exit_code=exit_code,
            )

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
