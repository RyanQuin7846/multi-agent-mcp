"""Base types, executable discovery, and cancellable subprocess runner."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


LogCallback = Callable[[str], None]


@dataclass
class WorkerResult:
    ok: bool
    output: str
    session_id: str | None = None
    error: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    raw_exit_code: int = 0
    files_touched: list[str] = field(default_factory=list)


def _unwrap_windows_npm_shim(name: str, resolved_path: str) -> str:
    """Resolve npm .cmd shims for codex/claude directly to their native .exe on Windows.

    Launching cmd.exe -> node.exe -> native.exe causes Windows to pop up a visible console
    window for the grandchild .exe even when cmd.exe has CREATE_NO_WINDOW. Invoking the
    native .exe directly eliminates the console flash and speeds up startup.
    """
    if os.name != "nt":
        return resolved_path
    p = Path(resolved_path)
    if p.suffix.lower() not in (".cmd", ".bat"):
        return resolved_path

    npm_dir = p.parent
    nm = npm_dir / "node_modules"
    lower_name = name.strip().lower()
    native_candidates: list[Path] = []
    if lower_name == "codex":
        native_candidates = [
            nm / "@openai" / "codex" / "node_modules" / "@openai" / "codex-win32-x64" / "vendor" / "x86_64-pc-windows-msvc" / "bin" / "codex.exe",
            nm / "@openai" / "codex-win32-x64" / "vendor" / "x86_64-pc-windows-msvc" / "bin" / "codex.exe",
            nm / "@openai" / "codex" / "node_modules" / "@openai" / "codex-win32-arm64" / "vendor" / "aarch64-pc-windows-msvc" / "bin" / "codex.exe",
            nm / "@openai" / "codex-win32-arm64" / "vendor" / "aarch64-pc-windows-msvc" / "bin" / "codex.exe",
            nm / "@openai" / "codex" / "vendor" / "x86_64-pc-windows-msvc" / "bin" / "codex.exe",
        ]
    elif lower_name == "claude":
        native_candidates = [
            nm / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe",
        ]

    for cand in native_candidates:
        if cand.is_file():
            return str(cand)
    return resolved_path


def find_executable(name: str, env_var: str) -> str | None:
    """Resolve an executable on PATH, env override, or common Windows user locations."""
    override = os.environ.get(env_var, "").strip()
    if override:
        override_path = Path(override)
        if override_path.exists():
            return str(override_path)
        found = shutil.which(override)
        if found:
            return found

    found = shutil.which(name)
    if found:
        return _unwrap_windows_npm_shim(name, found)

    home = Path.home()
    appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    local_appdata = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))

    candidates = [
        appdata / "npm" / f"{name}.cmd",
        appdata / "npm" / f"{name}.exe",
        appdata / "npm" / name,
        appdata / "Antigravity" / "bin" / f"{name}.exe",
        appdata / "Antigravity" / "bin" / f"{name}.cmd",
        appdata / "Antigravity" / "bin" / name,
        local_appdata / name / "bin" / f"{name}.exe",
        local_appdata / name / "bin" / name,
        home / ".gemini" / "antigravity" / "bin" / f"{name}.exe",
        home / ".gemini" / "antigravity" / "bin" / f"{name}.cmd",
        home / ".local" / "bin" / f"{name}.exe",
        home / ".local" / "bin" / name,
        home / ".cargo" / "bin" / f"{name}.exe",
        local_appdata / "Programs" / name / f"{name}.exe",
    ]
    for path in candidates:
        if path.exists():
            return _unwrap_windows_npm_shim(name, str(path))
    return None


def _build_windows_safe_cmd(cmd: list[str]) -> list[str]:
    """Wrap .cmd/.bat scripts via cmd.exe /c on Windows for reliable execution."""
    if os.name == "nt" and cmd:
        lower = cmd[0].lower()
        if lower.endswith(".cmd") or lower.endswith(".bat"):
            return ["cmd.exe", "/c", *cmd]
    return cmd


def windows_no_window_kwargs() -> dict[str, Any]:
    """Return subprocess kwargs that suppress flashing console windows on Windows."""
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


def run_subprocess_cancellable(
    cmd: list[str],
    cwd: Path,
    stdin_text: str,
    cancel_event: threading.Event,
    on_log: LogCallback | None = None,
    timeout_seconds: int = 900,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str, bool]:
    """Run a subprocess with UTF-8 stdin/stdout/stderr and cooperative cancellation."""
    real_cmd = _build_windows_safe_cmd(cmd)
    proc_env = os.environ.copy()
    proc_env.setdefault("PYTHONIOENCODING", "utf-8")
    if env:
        proc_env.update(env)

    proc = subprocess.Popen(
        real_cmd,
        cwd=str(cwd),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=proc_env,
        **windows_no_window_kwargs(),
    )

    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def _reader(stream: Any, bucket: list[str], label: str) -> None:
        if stream is None:
            return
        try:
            for line in stream:
                bucket.append(line)
                if on_log and line.strip():
                    on_log(f"[{label}] {line.rstrip()[:300]}")
        finally:
            try:
                stream.close()
            except OSError:
                pass

    t_out = threading.Thread(target=_reader, args=(proc.stdout, stdout_chunks, "out"), daemon=True)
    t_err = threading.Thread(target=_reader, args=(proc.stderr, stderr_chunks, "err"), daemon=True)
    t_out.start()
    t_err.start()

    if proc.stdin is not None:
        try:
            proc.stdin.write(stdin_text)
            proc.stdin.close()
        except OSError:
            pass

    start = time.monotonic()
    cancelled = False
    timed_out = False

    while proc.poll() is None:
        if cancel_event.is_set():
            cancelled = True
            _terminate_process_tree(proc)
            break
        if time.monotonic() - start > timeout_seconds:
            timed_out = True
            _terminate_process_tree(proc)
            break
        time.sleep(0.15)

    t_out.join(timeout=3.0)
    t_err.join(timeout=3.0)

    exit_code = proc.returncode if proc.returncode is not None else -1
    stderr_text = "".join(stderr_chunks)
    if timed_out:
        stderr_text = (stderr_text + f"\nProcess timed out after {timeout_seconds}s.").strip()
    return exit_code, "".join(stdout_chunks), stderr_text, cancelled


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate process (and child processes on Windows)."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
            **windows_no_window_kwargs(),
        )
    else:
        try:
            proc.terminate()
            proc.wait(timeout=3.0)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
