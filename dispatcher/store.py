"""Thread- and process-safe JSON persistence for dispatched tasks and DeepSeek conversation histories.

Multiple MCP server instances on the same machine may share one ``.state`` directory. To keep them from
clobbering each other, every write performs a *read-merge-write* cycle under a cross-process file lock
(``msvcrt.locking`` on Windows, ``fcntl.flock`` on POSIX) and lands atomically via a uniquely named temp
file + ``os.replace``. Running tasks carry a PID lease (``owner_pid`` / ``owner_instance_id`` /
``heartbeat_at``) so a freshly started instance never marks a live sibling's tasks as ``interrupted``.
Unparseable state files are renamed to ``<name>.corrupt.<timestamp>`` instead of being silently wiped.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

# Process-level unique identity for this interpreter (survives PID reuse ambiguity).
INSTANCE_ID = f"{os.getpid()}-{uuid.uuid4().hex[:12]}"

# Running tasks without an owner_pid (legacy records) are considered abandoned after this many seconds.
DEFAULT_LEASE_SECONDS = 600.0

_LOCK_TIMEOUT_SECONDS = 30.0
_REPLACE_RETRIES = 40

# Log lines are buffered in memory and flushed to tasks.json at most once per interval (or as soon as this many
# lines are pending), so a chatty worker no longer rewrites the whole prompt-heavy tasks.json for every output
# line. Status / result changes (create_task, update_task) always flush immediately.
DEFAULT_LOG_FLUSH_INTERVAL = 1.0
DEFAULT_LOG_FLUSH_MAX_PENDING = 50


def _warn(message: str) -> None:
    # sys.stderr may be None under pythonw.exe; stdout is reserved for the MCP protocol.
    stream = sys.stderr
    if stream is None:
        return
    with contextlib.suppress(Exception):
        print(message, file=stream)


# ---------------------------------------------------------------------------
# Shared cross-process helpers (also used by dispatcher.benchmark)
# ---------------------------------------------------------------------------


def is_pid_alive(pid: Any) -> bool:
    """Return True if a process with ``pid`` currently exists. Never sends a signal on Windows."""
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    if pid_int == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_int)
        if not handle:
            # Access denied means the process exists but belongs to another security context.
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_int, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


@contextlib.contextmanager
def interprocess_lock(lock_path: Path, timeout: float = _LOCK_TIMEOUT_SECONDS) -> Iterator[bool]:
    """Hold an exclusive OS-level lock on ``lock_path``; yields True if acquired.

    OS locks are released automatically when the holder dies, so they can never go stale. If the lock
    cannot be acquired within ``timeout`` we proceed unlocked (yield False) rather than deadlocking the
    MCP server; the merge step still prevents most data loss in that degenerate case.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+b")
    acquired = False
    try:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.01)
        if not acquired:
            _warn(f"[store] WARNING: could not lock {lock_path} within {timeout}s; proceeding unlocked.")
        yield acquired
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` to a unique temp file next to ``path`` and atomically replace ``path``."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(_REPLACE_RETRIES):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                # Windows: a concurrent reader may briefly hold the target open without FILE_SHARE_DELETE.
                if attempt == _REPLACE_RETRIES - 1:
                    raise
                time.sleep(0.025)
    finally:
        with contextlib.suppress(OSError):
            if tmp.exists():
                tmp.unlink()


def backup_corrupt_file(path: Path) -> Path | None:
    """Atomically rename an unparseable state file to ``<name>.corrupt.<timestamp>``; return the backup path."""
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int((time.time() % 1) * 1000):03d}"
    target = path.with_name(f"{path.name}.corrupt.{stamp}")
    if target.exists():
        target = path.with_name(f"{path.name}.corrupt.{stamp}-{uuid.uuid4().hex[:6]}")
    try:
        os.rename(path, target)
    except OSError as exc:
        _warn(f"[store] WARNING: failed to back up corrupt {path}: {exc}")
        return None
    _warn(f"[store] WARNING: {path.name} was unparseable; backed up to {target.name}")
    return target


def file_signature(path: Path) -> tuple[int, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, getattr(st, "st_ino", 0))


def read_json_map(path: Path) -> tuple[dict[str, dict[str, Any]], bool]:
    """Read a ``{id: record}`` JSON map. Returns (data, corrupt). Missing file -> ({}, False).

    A corrupt file is backed up via :func:`backup_corrupt_file`; the caller must hold the file lock.
    Transient OS read errors raise ``OSError`` so callers never mistake them for an empty store.
    """
    if not path.exists():
        return {}, False
    raw = path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        backup_corrupt_file(path)
        return {}, True
    if not isinstance(data, dict):
        backup_corrupt_file(path)
        return {}, True
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}, False


def merge_records(mem: dict[str, dict[str, Any]], disk: dict[str, dict[str, Any]], dirty: set[str]) -> None:
    """Merge ``disk`` into ``mem`` in place.

    Records this instance modified since its last successful write (``dirty``) keep the in-memory version
    (we are the latest writer under the file lock); every other record takes the on-disk version, which is
    authoritative for changes made by sibling instances. Records only present in memory are kept.
    A newer round supersedes buffered logs or heartbeats from an older round.
    Timestamps are deliberately not compared: ``time.time()`` can tick at ~15ms on Windows, so two
    revisions of one record may share the same ``updated_at``.
    """
    for rid, disk_rec in disk.items():
        disk_round = disk_rec.get("rounds", 1)
        local_round = mem.get(rid, {}).get("rounds", 1)
        newer_round = isinstance(disk_round, int) and isinstance(local_round, int) and disk_round > local_round
        if rid not in dirty or newer_round:
            mem[rid] = disk_rec
            dirty.discard(rid)


def lease_expired(record: dict[str, Any], lease_seconds: float, now: float | None = None) -> bool:
    """True if a 'running' record's owner is gone (dead PID / reused PID) or a legacy record is stale."""
    now = time.time() if now is None else now
    owner_pid = record.get("owner_pid")
    if owner_pid is None:
        try:
            last = float(record.get("heartbeat_at") or record.get("updated_at") or 0)
        except (TypeError, ValueError):
            last = 0.0
        return (now - last) > lease_seconds
    try:
        pid_int = int(owner_pid)
    except (TypeError, ValueError):
        return True
    if pid_int == os.getpid():
        # Same PID but a different instance id => a previous process whose PID was recycled to us.
        owner_inst = record.get("owner_instance_id")
        return bool(owner_inst) and owner_inst != INSTANCE_ID
    return not is_pid_alive(pid_int)


# ---------------------------------------------------------------------------
# TaskStore
# ---------------------------------------------------------------------------


class TaskStore:
    """Stores task metadata and per-task conversation state on disk."""

    def __init__(
        self,
        state_dir: Path,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        log_flush_interval: float = DEFAULT_LOG_FLUSH_INTERVAL,
        log_flush_max_pending: int = DEFAULT_LOG_FLUSH_MAX_PENDING,
    ) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir = self.state_dir / "sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.tasks_file = self.state_dir / "tasks.json"
        self.lock_file = self.state_dir / "tasks.json.lock"
        self.lease_seconds = float(lease_seconds)
        self.instance_id = INSTANCE_ID
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._disk_sig: tuple[int, int, int] | None = None
        self._dirty: set[str] = set()
        self.log_flush_interval = max(0.0, float(log_flush_interval))
        self.log_flush_max_pending = max(1, int(log_flush_max_pending))
        self._pending_log_lines = 0
        self._last_flush = time.monotonic()
        self._flush_timer: threading.Timer | None = None
        self.write_count = 0  # number of full tasks.json writes (diagnostics / tests)
        self._load()

    # -- persistence -------------------------------------------------------

    def _load(self) -> None:
        with self._lock, interprocess_lock(self.lock_file) as acquired:
            if not acquired:
                raise TimeoutError("Could not lock the task store during recovery")
            corrupt = False
            read_failed = False
            try:
                data, corrupt = read_json_map(self.tasks_file)
            except OSError:
                data = {}
                read_failed = True
            self._tasks = data
            # Never remember the signature of a file we failed to read, so the next merge retries the disk.
            self._disk_sig = None if read_failed else file_signature(self.tasks_file)

            # Only tasks whose owning process is gone are interrupted; live sibling instances are untouched.
            changed = False
            now = time.time()
            for tid, task in self._tasks.items():
                if task.get("status") == "running" and lease_expired(task, self.lease_seconds, now):
                    task["status"] = "interrupted"
                    task["error"] = "MCP server restarted while task was running (owner process is gone)."
                    self._record_interrupted_round(task, now)
                    task["updated_at"] = now
                    self._dirty.add(tid)
                    changed = True
            if changed or corrupt:
                self._write_locked()

    @staticmethod
    def _record_interrupted_round(task: dict[str, Any], now: float) -> None:
        """Persist the elapsed time of a round cut short by a crash/restart and flag its usage as unknown.

        The round's end is approximated by the last heartbeat (the owner died after it), clamped to ``now``.
        Needs ``started_at``; legacy records without it are left untouched.
        """
        started = task.get("started_at")
        if isinstance(started, bool) or not isinstance(started, (int, float)) or started <= 0:
            return
        last = task.get("heartbeat_at") or task.get("updated_at")
        end = float(last) if isinstance(last, (int, float)) and not isinstance(last, bool) else now
        end = min(max(end, float(started)), now)
        round_elapsed = round(end - float(started), 2)
        prev = task.get("elapsed_seconds")
        prev = float(prev) if isinstance(prev, (int, float)) and not isinstance(prev, bool) else 0.0
        task["elapsed_seconds"] = round(prev + round_elapsed, 2)
        by_round = [e for e in (task.get("elapsed_by_round") or []) if isinstance(e, dict)]
        by_round.append(
            {"round": int(task.get("rounds") or 1), "elapsed_seconds": round_elapsed, "interrupted": True}
        )
        task["elapsed_by_round"] = by_round
        task["usage_missing"] = True

    def _merge_from_disk_locked(self) -> None:
        """Adopt other instances' newer records. Caller holds both the thread lock and the file lock."""
        sig = file_signature(self.tasks_file)
        if sig is None or sig == self._disk_sig:
            return
        disk, _corrupt = read_json_map(self.tasks_file)
        merge_records(self._tasks, disk, self._dirty)
        self._disk_sig = file_signature(self.tasks_file)

    def _write_locked(self) -> None:
        atomic_write_text(self.tasks_file, json.dumps(self._tasks, ensure_ascii=False, indent=2))
        self._disk_sig = file_signature(self.tasks_file)
        self._dirty.clear()
        self.write_count += 1
        self._pending_log_lines = 0
        self._last_flush = time.monotonic()
        timer, self._flush_timer = self._flush_timer, None
        if timer is not None:
            timer.cancel()

    def _save_locked(self) -> None:
        """Cross-process read-merge-write: never drops tasks another instance persisted meanwhile."""
        with interprocess_lock(self.lock_file) as acquired:
            if not acquired:
                raise TimeoutError("Could not lock the task store for a state transition")
            self._merge_from_disk_locked()
            self._write_locked()

    def _refresh_locked(self, *, require_current: bool = False) -> None:
        """Cheap read-side sync so readers (e.g. Agent Monitor) see sibling instances' tasks."""
        if file_signature(self.tasks_file) == self._disk_sig:
            return
        with interprocess_lock(self.lock_file, timeout=2.0) as acquired:
            try:
                if not acquired:
                    raise TimeoutError("Could not refresh the task store for admission")
                self._merge_from_disk_locked()
            except OSError:
                if require_current:
                    raise

    def _stamp_heartbeat(self, task: dict[str, Any], now: float) -> None:
        task["updated_at"] = now
        if task.get("owner_instance_id") == self.instance_id:
            task["heartbeat_at"] = now

    # -- public API (backward compatible) ------------------------------------

    def _commit_task_locked(self, task_id: str, record: dict[str, Any]) -> None:
        previous = self._tasks.get(task_id)
        was_dirty = task_id in self._dirty
        self._tasks[task_id] = record
        self._dirty.add(task_id)
        try:
            self._save_locked()
        except Exception:
            if previous is None:
                self._tasks.pop(task_id, None)
            else:
                self._tasks[task_id] = previous
            if not was_dirty:
                self._dirty.discard(task_id)
            self._disk_sig = None
            raise

    def create_task(self, task_id: str, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            full = {
                "task_id": task_id,
                "created_at": now,
                "updated_at": now,
                "rounds": 1,
                "logs": [],
                "owner_pid": os.getpid(),
                "owner_instance_id": self.instance_id,
                "heartbeat_at": now,
                **record,
            }
            self._commit_task_locked(task_id, full)
            return dict(full)

    def update_task(self, task_id: str, **updates: Any) -> dict[str, Any]:
        with self._lock:
            if task_id not in self._tasks:
                self._refresh_locked()
            if task_id not in self._tasks:
                raise KeyError(f"Task not found: {task_id}")
            task = dict(self._tasks[task_id])
            task.update(updates)
            if updates.get("status") == "running":
                # (Re)starting work in this process (e.g. revise_task) => this instance now holds the lease.
                task["owner_pid"] = os.getpid()
                task["owner_instance_id"] = self.instance_id
            self._stamp_heartbeat(task, time.time())
            self._commit_task_locked(task_id, task)
            return dict(self._tasks[task_id])

    def append_log(
        self, task_id: str, line: str, max_lines: int = 80, *, expected_round: int | None = None,
    ) -> None:
        """Append a log line in memory and persist it throttled. Never raises into the worker output pipe."""
        try:
            with self._lock:
                task = self._tasks.get(task_id)
                if not task or (expected_round is not None and task.get("rounds", 1) != expected_round):
                    return
                logs = task.setdefault("logs", [])
                logs.append(str(line))
                if len(logs) > max_lines:
                    del logs[: len(logs) - max_lines]
                self._stamp_heartbeat(task, time.time())
                self._dirty.add(task_id)
                self._pending_log_lines += 1
                due = (time.monotonic() - self._last_flush) >= self.log_flush_interval
                if due or self._pending_log_lines >= self.log_flush_max_pending:
                    self._save_locked()
                else:
                    self._schedule_flush_locked()
        except Exception as exc:  # noqa: BLE001 - a log persistence hiccup must never kill the worker
            _warn(f"[store] WARNING: failed to persist log line for {task_id}: {exc}")

    def _schedule_flush_locked(self) -> None:
        """Arm a one-shot timer so buffered log lines still reach disk if the worker goes quiet."""
        if self._flush_timer is not None:
            return
        delay = max(0.05, self.log_flush_interval - (time.monotonic() - self._last_flush))
        timer = threading.Timer(delay, self.flush)
        timer.daemon = True
        self._flush_timer = timer
        timer.start()

    def flush(self) -> None:
        """Write any buffered (throttled) log lines to disk now."""
        try:
            with self._lock:
                self._flush_timer = None
                if self._pending_log_lines <= 0 and not self._dirty:
                    return
                self._save_locked()
        except Exception as exc:  # noqa: BLE001
            _warn(f"[store] WARNING: deferred log flush failed: {exc}")

    def touch_heartbeat(self, task_id: str) -> None:
        """Refresh the PID lease of a task owned by this instance (no-op otherwise)."""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task.get("owner_instance_id") != self.instance_id:
                return
            now = time.time()
            task["heartbeat_at"] = now
            task["updated_at"] = now
            self._dirty.add(task_id)
            self._save_locked()

    def get_task(self, task_id: str, *, require_current: bool = False) -> dict[str, Any] | None:
        with self._lock:
            self._refresh_locked(require_current=require_current)
            task = self._tasks.get(task_id)
            return dict(task) if task else None

    def list_tasks(self, limit: int = 20, *, require_current: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            self._refresh_locked(require_current=require_current)
            items = sorted(
                self._tasks.values(),
                key=lambda item: item.get("updated_at", 0),
                reverse=True,
            )
            return [dict(item) for item in items[:limit]]

    def save_session_messages(self, session_id: str, messages: list[dict[str, Any]]) -> None:
        with self._lock:
            path = self.sessions_dir / f"{session_id}.json"
            atomic_write_text(path, json.dumps(messages, ensure_ascii=False, indent=2))

    def load_session_messages(self, session_id: str) -> list[dict[str, Any]] | None:
        with self._lock:
            path = self.sessions_dir / f"{session_id}.json"
            if not path.exists():
                return None
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return data if isinstance(data, list) else None
            except (json.JSONDecodeError, OSError):
                return None
