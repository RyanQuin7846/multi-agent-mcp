"""Base types, executable discovery, and cancellable subprocess runner."""

from __future__ import annotations

import ctypes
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
            return _unwrap_windows_npm_shim(name, str(override_path))
        found = shutil.which(override)
        if found:
            return _unwrap_windows_npm_shim(name, found)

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


def _create_windows_single_process_job() -> int | None:
    """Create a Windows Job Object that forbids spawning child processes (ActiveProcessLimit=1).

    On Windows 11, a hidden CLI process (e.g. `agy.EXE usage --json` launched with
    CREATE_NO_WINDOW from `pythonw.exe`) can still flash a visible Windows Terminal window
    if it spawns an internal grandchild process (e.g. `agy.EXE --version` for background
    update checks) without CREATE_NO_WINDOW. Restricting the Job Object to a single active
    process causes Windows to deny grandchild creation at the kernel level (ERROR_NOT_ENOUGH_QUOTA)
    so no console/WindowsTerminal window can ever be spawned, while also ensuring cleanup on close.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes.wintypes as wt

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wt.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wt.DWORD),
                ("SchedulingClass", wt.DWORD),
            ]

        class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job_object_limit_active_process = 0x00000008
        job_object_limit_kill_on_job_close = 0x00002000
        job_object_extended_limit_information = 9

        kernel32.CreateJobObjectW.argtypes = [wt.LPVOID, wt.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wt.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
        kernel32.SetInformationJobObject.restype = wt.BOOL
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        kernel32.CloseHandle.restype = wt.BOOL

        hjob = kernel32.CreateJobObjectW(None, None)
        if not hjob:
            return None

        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = (
            job_object_limit_active_process | job_object_limit_kill_on_job_close
        )
        info.BasicLimitInformation.ActiveProcessLimit = 1
        ok = kernel32.SetInformationJobObject(
            hjob,
            job_object_extended_limit_information,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            kernel32.CloseHandle(hjob)
            return None
        return int(hjob)
    except Exception:  # noqa: BLE001
        return None


def _assign_process_to_job(hjob: int, proc_handle: int) -> bool:
    if os.name != "nt" or not hjob or not proc_handle:
        return False
    try:
        import ctypes.wintypes as wt

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wt.BOOL
        return bool(kernel32.AssignProcessToJobObject(hjob, proc_handle))
    except Exception:  # noqa: BLE001
        return False


def _resume_win_process(proc_handle: int) -> bool:
    if os.name != "nt" or not proc_handle:
        return False
    try:
        import ctypes.wintypes as wt

        ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
        ntdll.NtResumeProcess.argtypes = [wt.HANDLE]
        ntdll.NtResumeProcess.restype = ctypes.c_long
        status = ntdll.NtResumeProcess(proc_handle)
        return status == 0
    except Exception:  # noqa: BLE001
        return False


def _close_win_handle(handle: int | None) -> None:
    if os.name != "nt" or not handle:
        return
    try:
        import ctypes.wintypes as wt

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        kernel32.CloseHandle.restype = wt.BOOL
        kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        pass


def _is_cmd_wrapper(cmd: list[str]) -> bool:
    """Return True if cmd is wrapped via `cmd.exe /c ...` (which must spawn a child process)."""
    return (
        len(cmd) >= 2
        and Path(cmd[0]).name.lower() == "cmd.exe"
        and cmd[1].lower() == "/c"
    )


def run_no_child_subprocess(
    cmd: list[str],
    *,
    timeout: float = 12,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a quiet single-process CLI command, blocking grandchild console popups on Windows.

    On Windows, native executables are created suspended (CREATE_SUSPENDED), attached to an
    ActiveProcessLimit=1 Job Object before any user-mode instruction runs (zero race window,
    fail-closed if attachment fails), and then resumed via NtResumeProcess.
    """
    if os.name != "nt" or _is_cmd_wrapper(cmd):
        return subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=env,
            **windows_no_window_kwargs(),
        )

    hjob = _create_windows_single_process_job()
    if not hjob:
        raise OSError("Failed to create Windows single-process Job Object.")

    win_kwargs = windows_no_window_kwargs()
    create_suspended = 0x00000004
    win_kwargs["creationflags"] = int(win_kwargs.get("creationflags", 0)) | create_suspended

    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            **win_kwargs,
        )
        proc_handle = int(proc._handle)  # noqa: SLF001
        if not _assign_process_to_job(hjob, proc_handle):
            proc.kill()
            try:
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass
            raise OSError("Failed to assign subprocess to Windows single-process Job Object.")
        if not _resume_win_process(proc_handle):
            proc.kill()
            try:
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass
            raise OSError("Failed to resume suspended subprocess after Job Object assignment.")
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.communicate(timeout=2)
            except Exception:  # noqa: BLE001
                pass
            raise
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=stdout,
            stderr=stderr,
        )
    finally:
        if proc is not None:
            if proc.poll() is None:
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
        _close_win_handle(hjob)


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
