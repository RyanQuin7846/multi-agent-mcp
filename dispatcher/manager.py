"""Orchestration manager handling async task dispatch, revision, status polling, and health checks."""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .store import TaskStore
from .workers.base import WorkerResult
from .workers.claude_worker import check_claude_health, run_claude_task
from .workers.codex_worker import check_codex_health, run_codex_task
from .workers.deepseek_worker import check_deepseek_health, run_deepseek_task


VALID_WORKERS = {"claude", "codex", "deepseek"}
VALID_SANDBOX_MODES = {"read-only", "workspace-write", "full-access"}
VALID_REASONING_EFFORTS = {"low", "medium", "high", "xhigh", "max"}


def _git_status_files(working_dir: Path) -> list[str]:
    try:
        res = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(working_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        if res.returncode != 0:
            return []
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except Exception:  # noqa: BLE001
        return []


class DispatchManager:
    """Runs Claude, Codex, and DeepSeek tasks asynchronously with persistent state."""

    def __init__(self, state_dir: Path) -> None:
        self.store = TaskStore(state_dir)
        self._lock = threading.RLock()
        self._events: dict[str, threading.Event] = {}
        self._cancel_events: dict[str, threading.Event] = {}

    def doctor(self) -> dict[str, Any]:
        git_bin = shutil.which("git")
        return {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "git": {"available": bool(git_bin), "binary": git_bin},
            "state_dir": str(self.store.state_dir),
            "workers": {
                "claude": check_claude_health(),
                "codex": check_codex_health(),
                "deepseek": check_deepseek_health(),
            },
        }

    def dispatch_task(
        self,
        worker: str,
        prompt: str,
        working_dir: str,
        sandbox_mode: str = "workspace-write",
        model: str | None = None,
        reasoning_effort: str | None = None,
        task_label: str | None = None,
        wait_seconds: int = 25,
        timeout_seconds: int = 900,
    ) -> dict[str, Any]:
        w = worker.strip().lower()
        if w not in VALID_WORKERS:
            raise ValueError(f"Unsupported worker '{worker}'. Must be one of: {sorted(VALID_WORKERS)}")
        if sandbox_mode not in VALID_SANDBOX_MODES:
            raise ValueError(f"Unsupported sandbox_mode '{sandbox_mode}'. Must be one of: {sorted(VALID_SANDBOX_MODES)}")
        norm_effort = reasoning_effort.strip().lower() if isinstance(reasoning_effort, str) and reasoning_effort.strip() else None
        if norm_effort and norm_effort not in VALID_REASONING_EFFORTS:
            raise ValueError(
                f"Unsupported reasoning_effort '{reasoning_effort}'. Must be one of: {sorted(VALID_REASONING_EFFORTS)}"
            )
        if not prompt.strip():
            raise ValueError("prompt cannot be empty.")

        cwd = Path(working_dir).resolve()
        if not cwd.exists() or not cwd.is_dir():
            raise ValueError(f"working_dir does not exist or is not a directory: {cwd}")

        task_id = f"{w}_{uuid.uuid4().hex[:8]}"
        self.store.create_task(
            task_id,
            {
                "worker": w,
                "label": task_label or task_id,
                "working_dir": str(cwd),
                "sandbox_mode": sandbox_mode,
                "model": model,
                "reasoning_effort": norm_effort,
                "status": "running",
                "session_id": None,
                "prompt": prompt,
                "output": "",
                "error": None,
                "usage": {},
                "git_status": [],
                "files_touched": [],
            },
        )
        return self._launch_round(
            task_id=task_id,
            worker=w,
            prompt=prompt,
            cwd=cwd,
            session_id=None,
            model=model,
            reasoning_effort=norm_effort,
            sandbox_mode=sandbox_mode,
            wait_seconds=wait_seconds,
            timeout_seconds=timeout_seconds,
        )

    def revise_task(
        self,
        task_id: str,
        feedback: str,
        wait_seconds: int = 25,
        timeout_seconds: int = 900,
        sandbox_mode: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        """Same-thread revision: resume the original worker session with orchestrator review feedback."""
        task = self.store.get_task(task_id)
        if not task:
            raise KeyError(f"Task not found: {task_id}")
        if task.get("status") == "running":
            raise RuntimeError(f"Task {task_id} is still running. Wait for it or cancel it first.")
        if not feedback.strip():
            raise ValueError("feedback cannot be empty.")

        cwd = Path(task["working_dir"]).resolve()
        if not cwd.exists():
            raise ValueError(f"Task working_dir no longer exists: {cwd}")

        effective_sandbox = sandbox_mode or task.get("sandbox_mode") or "workspace-write"
        effective_model = model if model is not None else task.get("model")
        if reasoning_effort is not None:
            norm_effort = reasoning_effort.strip().lower() if reasoning_effort.strip() else None
            if norm_effort and norm_effort not in VALID_REASONING_EFFORTS:
                raise ValueError(
                    f"Unsupported reasoning_effort '{reasoning_effort}'. Must be one of: {sorted(VALID_REASONING_EFFORTS)}"
                )
            effective_effort = norm_effort
        else:
            effective_effort = task.get("reasoning_effort")
        next_round = int(task.get("rounds") or 1) + 1

        self.store.update_task(
            task_id,
            status="running",
            rounds=next_round,
            last_feedback=feedback,
            sandbox_mode=effective_sandbox,
            model=effective_model,
            reasoning_effort=effective_effort,
            error=None,
        )
        self.store.append_log(task_id, f"[orchestrator] starting revision round {next_round}")

        return self._launch_round(
            task_id=task_id,
            worker=task["worker"],
            prompt=feedback,
            cwd=cwd,
            session_id=task.get("session_id"),
            model=effective_model,
            reasoning_effort=effective_effort,
            sandbox_mode=effective_sandbox,
            wait_seconds=wait_seconds,
            timeout_seconds=timeout_seconds,
        )

    def _launch_round(
        self,
        task_id: str,
        worker: str,
        prompt: str,
        cwd: Path,
        session_id: str | None,
        model: str | None,
        reasoning_effort: str | None,
        sandbox_mode: str,
        wait_seconds: int,
        timeout_seconds: int,
    ) -> dict[str, Any]:
        done_event = threading.Event()
        cancel_event = threading.Event()
        with self._lock:
            self._events[task_id] = done_event
            self._cancel_events[task_id] = cancel_event

        def _on_log(line: str) -> None:
            self.store.append_log(task_id, line)

        def _runner() -> None:
            started = time.monotonic()
            try:
                if worker == "claude":
                    res = run_claude_task(
                        prompt=prompt,
                        working_dir=cwd,
                        cancel_event=cancel_event,
                        session_id=session_id,
                        model=model,
                        reasoning_effort=reasoning_effort,
                        sandbox_mode=sandbox_mode,
                        timeout_seconds=timeout_seconds,
                        on_log=_on_log,
                    )
                elif worker == "codex":
                    res = run_codex_task(
                        prompt=prompt,
                        working_dir=cwd,
                        cancel_event=cancel_event,
                        session_id=session_id,
                        model=model,
                        reasoning_effort=reasoning_effort,
                        sandbox_mode=sandbox_mode,
                        timeout_seconds=timeout_seconds,
                        on_log=_on_log,
                    )
                elif worker == "deepseek":
                    res = run_deepseek_task(
                        prompt=prompt,
                        working_dir=cwd,
                        store=self.store,
                        cancel_event=cancel_event,
                        session_id=session_id,
                        model=model,
                        reasoning_effort=reasoning_effort,
                        sandbox_mode=sandbox_mode,
                        on_log=_on_log,
                    )
                else:
                    res = WorkerResult(ok=False, output="", error=f"Unknown worker: {worker}")

                elapsed = round(time.monotonic() - started, 2)
                git_files = _git_status_files(cwd)
                status = "cancelled" if cancel_event.is_set() else ("completed" if res.ok else "failed")
                self.store.update_task(
                    task_id,
                    status=status,
                    session_id=res.session_id or session_id,
                    output=res.output,
                    error=res.error,
                    usage=res.usage,
                    elapsed_seconds=elapsed,
                    git_status=git_files,
                    files_touched=res.files_touched,
                )
            except Exception as exc:  # noqa: BLE001
                elapsed = round(time.monotonic() - started, 2)
                self.store.update_task(
                    task_id,
                    status="failed",
                    error=f"Unexpected worker exception: {exc}",
                    elapsed_seconds=elapsed,
                )
            finally:
                done_event.set()

        t = threading.Thread(target=_runner, name=f"worker-{task_id}", daemon=True)
        t.start()

        wait_clamped = max(0, min(int(wait_seconds), 120))
        if wait_clamped > 0:
            done_event.wait(timeout=wait_clamped)

        return self._format_task_view(self.store.get_task(task_id) or {})

    def check_task(
        self,
        task_id: str | None = None,
        wait_seconds: int = 0,
        limit: int = 20,
    ) -> dict[str, Any]:
        if task_id:
            if wait_seconds > 0:
                with self._lock:
                    ev = self._events.get(task_id)
                if ev is not None:
                    ev.wait(timeout=max(0, min(int(wait_seconds), 120)))
            task = self.store.get_task(task_id)
            if not task:
                raise KeyError(f"Task not found: {task_id}")
            return self._format_task_view(task)

        tasks = self.store.list_tasks(limit=limit)
        return {
            "count": len(tasks),
            "tasks": [
                {
                    "task_id": t["task_id"],
                    "worker": t.get("worker"),
                    "label": t.get("label"),
                    "status": t.get("status"),
                    "rounds": t.get("rounds"),
                    "session_id": t.get("session_id"),
                    "working_dir": t.get("working_dir"),
                    "elapsed_seconds": t.get("elapsed_seconds"),
                    "error": t.get("error"),
                }
                for t in tasks
            ],
        }

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if not task:
            raise KeyError(f"Task not found: {task_id}")
        with self._lock:
            cancel_ev = self._cancel_events.get(task_id)
            done_ev = self._events.get(task_id)
        if cancel_ev is None or task.get("status") != "running":
            return {"task_id": task_id, "cancelled": False, "status": task.get("status"), "note": "Task is not currently running."}
        cancel_ev.set()
        if done_ev is not None:
            done_ev.wait(timeout=5.0)
        updated = self.store.get_task(task_id) or task
        return {"task_id": task_id, "cancelled": True, "status": updated.get("status")}

    @staticmethod
    def _format_task_view(task: dict[str, Any]) -> dict[str, Any]:
        view = {
            "task_id": task.get("task_id"),
            "worker": task.get("worker"),
            "label": task.get("label"),
            "status": task.get("status"),
            "rounds": task.get("rounds"),
            "session_id": task.get("session_id"),
            "working_dir": task.get("working_dir"),
            "sandbox_mode": task.get("sandbox_mode"),
            "model": task.get("model"),
            "reasoning_effort": task.get("reasoning_effort"),
            "elapsed_seconds": task.get("elapsed_seconds"),
            "output": task.get("output"),
            "error": task.get("error"),
            "usage": task.get("usage"),
            "files_touched": task.get("files_touched"),
            "git_status": task.get("git_status"),
            "recent_logs": (task.get("logs") or [])[-15:],
        }
        if task.get("status") == "running":
            view["hint"] = "Task is still running asynchronously. Call check_task(task_id=..., wait_seconds=30) to poll without blocking."
        return view
