"""Orchestration manager handling async task dispatch, revision, status polling, and health checks."""

from __future__ import annotations

import platform
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .naming import format_task_label
from .quota import (
    QuotaService,
    evaluate_worker_quota,
    extract_worker_quota_point,
    resolve_worker_default_model,
)
from .store import TaskStore
from .workers.base import WorkerResult
from .workers.claude_worker import check_claude_health, run_claude_task
from .workers.codex_worker import check_codex_health, run_codex_task
from .workers.deepseek_worker import check_deepseek_health, run_deepseek_task
from .worktree import _run_git


VALID_WORKERS = {"claude", "codex", "deepseek"}
VALID_SANDBOX_MODES = {"read-only", "workspace-write", "full-access"}
VALID_REASONING_EFFORTS = {"low", "medium", "high", "xhigh", "max"}
MAX_READ_ONLY_DIRS = 16
GIT_STATUS_VIEW_LIMIT = 10
GEMINI_WEEKLY_LOW_PERCENT = 25.0
GEMINI_WEEKLY_HINT = "Gemini weekly <25%: run /compact now, avoid local heavy reads, batch small tasks."
BYPASS_HINT = "auto_downgrade=false bypassed quota downgrade; use only when user-requested or weekly >30%."

# Claude / Codex CLIs only *see* reference dirs through the prompt: nothing at the OS level stops them from writing
# there (especially under full-access). DeepSeek's in-process tools enforce it. Say so explicitly, never imply more.
READ_ONLY_DIRS_CLI_NOTE = (
    "[Read-only reference directories — reference-library convention: you may read these paths but must NOT create, "
    "modify, move or delete anything inside them. NOTE: in CLI mode this is a prompt-level agreement, NOT OS-enforced "
    "sandbox isolation, so honouring it is your responsibility]:"
)


class TaskConflictError(RuntimeError, ValueError):
    """Raised when a task is already running and cannot start another round (catchable as either base class)."""


def _git_status_files(working_dir: Path) -> list[str]:
    try:
        res = _run_git(["status", "--short"], cwd=working_dir, timeout=5)
        if res.returncode != 0:
            return []
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except Exception:  # noqa: BLE001
        return []


def _resolve_cli_python() -> str:
    """Return a real runnable python.exe path (preferring python.exe over pythonw.exe on Windows)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        sibling = exe.with_name("python.exe")
        if sibling.exists():
            return str(sibling)
    return str(exe)


def _format_iso_ts(ts: Any) -> str | None:
    if not isinstance(ts, (int, float)) or ts <= 0:
        return None
    try:
        return datetime.fromtimestamp(float(ts)).astimezone().isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None


class DispatchManager:
    """Runs Claude, Codex, and DeepSeek tasks asynchronously with persistent state."""

    def __init__(self, state_dir: Path, quota_service: QuotaService | None = None) -> None:
        self.store = TaskStore(state_dir)
        self.quota_service = quota_service
        self._lock = threading.RLock()
        self._events: dict[str, threading.Event] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        # task_id -> round number currently allowed to write results back (guards against stale/overlapping rounds)
        self._active_rounds: dict[str, int] = {}
        self._degraded_workers: set[str] = set()

    def doctor(self) -> dict[str, Any]:
        git_bin = shutil.which("git")
        return {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "python_executable": _resolve_cli_python(),
            "git": {"available": bool(git_bin), "binary": git_bin},
            "state_dir": str(self.store.state_dir),
            "workers": {
                "claude": check_claude_health(),
                "codex": check_codex_health(),
                "deepseek": check_deepseek_health(),
            },
        }

    def _orchestrator_budget(self) -> tuple[str | None, float | None]:
        """Read-only view of the cached Gemini (orchestrator) quota: ("Gemini 5h:27% 7d:19%", weekly_remaining).

        Never triggers a network request; returns (None, None) when there is no usable cache.
        """
        if self.quota_service is None:
            return None, None
        try:
            cached = self.quota_service.get_cached_quotas()
        except Exception:  # noqa: BLE001
            return None, None
        gem = (cached or {}).get("gemini") if isinstance(cached, dict) else None
        if not isinstance(gem, dict) or gem.get("status") != "ok":
            return None, None
        fh = (gem.get("five_hour") or {}).get("remaining_percent")
        wk = (gem.get("weekly") or {}).get("remaining_percent")
        parts = []
        if isinstance(fh, (int, float)):
            parts.append(f"5h:{fh:.0f}%")
        if isinstance(wk, (int, float)):
            parts.append(f"7d:{wk:.0f}%")
        if not parts:
            return None, None
        return "Gemini " + " ".join(parts), (float(wk) if isinstance(wk, (int, float)) else None)

    def _view(self, task: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        budget, weekly = self._orchestrator_budget()
        return self._format_task_view(task, orchestrator_budget=budget, gemini_weekly=weekly, **kwargs)

    def _apply_quota_guard(
        self,
        worker: str,
        requested_model: str | None,
        requested_effort: str | None,
        auto_downgrade: bool,
        previously_downgraded: bool = False,
    ) -> tuple[str | None, str | None, dict[str, Any] | None, dict[str, Any] | None, str | None]:
        """Inspect worker quota (0ms if healthy cache; fast single-worker refresh on reset/stale-low).

        Returns (effective_model, effective_effort, quota_guard, quota_before_point, quota_recovered_message).
        An ``unknown`` quota (failed probe / missing windows) keeps the requested config but is never reported as a
        recovery and never clears a worker's degraded flag.
        """
        baseline_model = (requested_model.strip() if isinstance(requested_model, str) and requested_model.strip() else None) or resolve_worker_default_model(worker, requested_effort)
        if self.quota_service is None:
            return baseline_model, requested_effort, None, None, None
        quotas = self.quota_service.get_quotas_for_worker(worker, timeout_seconds=5)
        if quotas is None:
            return baseline_model, requested_effort, None, None, None

        guard = evaluate_worker_quota(
            quotas=quotas,
            worker=worker,
            requested_effort=requested_effort,
            requested_model=baseline_model,
            auto_downgrade=auto_downgrade,
        )
        point = extract_worker_quota_point(quotas, worker)

        if guard.get("level") == "unknown":
            return baseline_model, requested_effort, None, point, None

        if guard.get("level") == "ok":
            was_degraded = previously_downgraded
            with self._lock:
                if worker in self._degraded_workers:
                    self._degraded_workers.discard(worker)
                    was_degraded = True
            recovered_msg: str | None = None
            if was_degraded and point is not None:
                target_parts = [p for p in (baseline_model, requested_effort) if p]
                target_label = " / ".join(target_parts) if target_parts else "默认配置"
                if isinstance(point.get("five_hour_remaining"), (int, float)):
                    recovered_msg = (
                        f"{worker} 5h 额度已恢复（剩 {point['five_hour_remaining']:.1f}%），"
                        f"已自动切回期望配置（{target_label}）。"
                    )
                elif point.get("balance") is not None:
                    recovered_msg = f"{worker} 余额已恢复充足，已自动切回期望配置（{target_label}）。"
            return baseline_model, requested_effort, None, point, recovered_msg

        if not auto_downgrade and guard.get("level") in ("warning", "critical"):
            guard["bypass"] = True
        if guard.get("auto_downgraded"):
            with self._lock:
                self._degraded_workers.add(worker)
        eff_model = guard.get("effective_model") or baseline_model
        return eff_model, guard.get("effective_effort"), guard, point, None

    @staticmethod
    def _validate_read_only_dirs(
        read_only_dirs: Any,
        working_dir: Path | None = None,
        *,
        drop_missing: bool = False,
    ) -> list[Path]:
        """Normalize reference dirs: absolute, existing directories, de-duplicated, never the working_dir itself."""
        if read_only_dirs is None:
            return []
        if isinstance(read_only_dirs, (str, Path)):
            read_only_dirs = [read_only_dirs]
        if not isinstance(read_only_dirs, (list, tuple)):
            raise ValueError(
                f"read_only_dirs must be a list of directory paths, got {type(read_only_dirs).__name__}."
            )
        cwd_resolved = working_dir.resolve() if working_dir is not None else None
        validated: list[Path] = []
        for raw in read_only_dirs:
            if isinstance(raw, Path):
                raw = str(raw)
            if not isinstance(raw, str):
                raise ValueError(f"read_only_dirs entries must be path strings, got {type(raw).__name__}: {raw!r}.")
            if not raw.strip():
                continue
            if "\x00" in raw:
                raise ValueError("read_only_dirs entry contains a NUL byte.")
            p = Path(raw.strip()).expanduser()
            if not p.is_absolute():
                raise ValueError(f"read_only_dir must be an absolute path: {raw!r}")
            p = p.resolve()
            if not p.exists() or not p.is_dir():
                if drop_missing:
                    continue
                raise ValueError(f"read_only_dir does not exist or is not a directory: {p}")
            if cwd_resolved is not None and p == cwd_resolved:
                # The working_dir is the writable workspace; listing it as read-only is contradictory -> drop it.
                continue
            if p not in validated:
                validated.append(p)
        if len(validated) > MAX_READ_ONLY_DIRS:
            raise ValueError(f"At most {MAX_READ_ONLY_DIRS} read_only_dirs are supported (got {len(validated)}).")
        return validated

    @staticmethod
    def _read_only_enforcement(worker: str, refs: list[Path], sandbox_mode: str = "workspace-write") -> str | None:
        if not refs:
            return None
        if worker == "deepseek":
            if sandbox_mode == "full-access":
                return "prompt-convention (full-access run_command not sandboxed)"
            return "tool-enforced"
        return "prompt-convention (CLI mode, not OS-enforced)"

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
        auto_downgrade: bool = True,
        max_steps: int | None = None,
        read_only_dirs: list[str] | None = None,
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

        validated_refs = self._validate_read_only_dirs(read_only_dirs, working_dir=cwd)
        effective_max_steps = max(3, min(100, int(max_steps))) if max_steps is not None else None
        norm_model = model.strip() if isinstance(model, str) and model.strip() else None

        effective_model, effective_effort, quota_guard, quota_before, quota_recovered = self._apply_quota_guard(
            worker=w,
            requested_model=norm_model,
            requested_effort=norm_effort,
            auto_downgrade=auto_downgrade,
        )

        task_id = f"{w}_{uuid.uuid4().hex[:8]}"
        dispatched_at = time.time()
        formatted_label = format_task_label(
            task_label,
            prompt=prompt,
            created_at=dispatched_at,
            sandbox_mode=sandbox_mode,
            project_name=cwd.name,
            worker=w,
        )
        self.store.create_task(
            task_id,
            {
                "created_at": dispatched_at,
                "updated_at": dispatched_at,
                "worker": w,
                "label": formatted_label,
                "working_dir": str(cwd),
                "read_only_dirs": [str(p) for p in validated_refs],
                "read_only_enforcement": self._read_only_enforcement(w, validated_refs, sandbox_mode),
                "max_steps": effective_max_steps,
                "sandbox_mode": sandbox_mode,
                "model": effective_model,
                "requested_model": norm_model,
                "reasoning_effort": effective_effort,
                "requested_effort": norm_effort,
                "quota_guard": quota_guard,
                "quota_recovered": quota_recovered,
                "quota_before": quota_before,
                "quota_after": None,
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
        if quota_guard and quota_guard.get("message"):
            self.store.append_log(task_id, f"[quota] {quota_guard['message']}")
        elif quota_recovered:
            self.store.append_log(task_id, f"[quota] {quota_recovered}")
        with self._lock:
            self._active_rounds[task_id] = 1
        return self._launch_round(
            task_id=task_id,
            round_no=1,
            worker=w,
            prompt=prompt,
            cwd=cwd,
            session_id=None,
            model=effective_model,
            reasoning_effort=effective_effort,
            sandbox_mode=sandbox_mode,
            wait_seconds=wait_seconds,
            timeout_seconds=timeout_seconds,
            max_steps=effective_max_steps,
            read_only_dirs=validated_refs,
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
        auto_downgrade: bool = True,
        max_steps: int | None = None,
        read_only_dirs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Same-thread revision: resume the original worker session with orchestrator review feedback.

        Concurrency: the "not running" check, the round increment and the switch to ``running`` happen atomically
        under one lock, so two concurrent revise_task calls can never both start a round on the same session.
        """
        task = self.store.get_task(task_id)
        if not task:
            raise KeyError(f"Task not found: {task_id}")
        if not isinstance(feedback, str) or not feedback.strip():
            raise ValueError("feedback cannot be empty.")
        if sandbox_mode is not None and sandbox_mode not in VALID_SANDBOX_MODES:
            raise ValueError(f"Unsupported sandbox_mode '{sandbox_mode}'. Must be one of: {sorted(VALID_SANDBOX_MODES)}")
        if self._task_is_running(task_id, task):
            raise TaskConflictError(f"Task {task_id} is still running. Wait for it or cancel it first.")

        cwd = Path(task["working_dir"]).resolve()
        if not cwd.exists():
            raise ValueError(f"Task working_dir no longer exists: {cwd}")

        effective_sandbox = sandbox_mode or task.get("sandbox_mode") or "workspace-write"
        if effective_sandbox not in VALID_SANDBOX_MODES:
            effective_sandbox = "workspace-write"
        if model is not None:
            requested_model = model.strip() if isinstance(model, str) and model.strip() else None
        elif "requested_model" in task:
            requested_model = task.get("requested_model")
        else:
            requested_model = task.get("model")

        if reasoning_effort is not None:
            norm_effort = reasoning_effort.strip().lower() if reasoning_effort.strip() else None
            if norm_effort and norm_effort not in VALID_REASONING_EFFORTS:
                raise ValueError(
                    f"Unsupported reasoning_effort '{reasoning_effort}'. Must be one of: {sorted(VALID_REASONING_EFFORTS)}"
                )
            requested_effort = norm_effort
        elif "requested_effort" in task:
            # Always restore the original intended effort (not a previously downgraded one) before re-evaluating quota
            requested_effort = task.get("requested_effort")
        else:
            requested_effort = task.get("reasoning_effort")

        effective_max_steps = (
            max(3, min(100, int(max_steps)))
            if max_steps is not None
            else task.get("max_steps")
        )
        if read_only_dirs is not None:
            validated_refs = self._validate_read_only_dirs(read_only_dirs, working_dir=cwd, drop_missing=False)
        else:
            validated_refs = self._validate_read_only_dirs(
                task.get("read_only_dirs") or [], working_dir=cwd, drop_missing=True
            )

        # --- atomic compare-and-set: (not running) -> running with a fresh round number ---
        with self._lock:
            current = self.store.get_task(task_id)
            if not current:
                raise KeyError(f"Task not found: {task_id}")
            if self._task_is_running(task_id, current):
                raise TaskConflictError(
                    f"Task {task_id} is already running (concurrent revise_task rejected). Wait for it or cancel it first."
                )
            next_round = int(current.get("rounds") or 1) + 1
            self.store.update_task(
                task_id,
                status="running",
                rounds=next_round,
                last_feedback=feedback,
                error=None,
            )
            self._active_rounds[task_id] = next_round
            done_event = threading.Event()
            cancel_event = threading.Event()
            self._events[task_id] = done_event
            self._cancel_events[task_id] = cancel_event

        prev_downgraded = bool((current.get("quota_guard") or {}).get("auto_downgraded"))
        try:
            effective_model, effective_effort, quota_guard, quota_before, quota_recovered = self._apply_quota_guard(
                worker=current["worker"],
                requested_model=requested_model,
                requested_effort=requested_effort,
                auto_downgrade=auto_downgrade,
                previously_downgraded=prev_downgraded,
            )
        except Exception as exc:
            self._finish_round_if_current(
                task_id, next_round, done_event, status="failed", error=f"Quota check failed before revision: {exc}"
            )
            raise

        self.store.update_task(
            task_id,
            sandbox_mode=effective_sandbox,
            model=effective_model,
            requested_model=requested_model,
            reasoning_effort=effective_effort,
            requested_effort=requested_effort,
            max_steps=effective_max_steps,
            read_only_dirs=[str(p) for p in validated_refs],
            read_only_enforcement=self._read_only_enforcement(current["worker"], validated_refs, effective_sandbox),
            quota_guard=quota_guard,
            quota_recovered=quota_recovered,
            quota_before=quota_before or current.get("quota_before"),
        )
        self.store.append_log(task_id, f"[orchestrator] starting revision round {next_round}")
        if quota_guard and quota_guard.get("message"):
            self.store.append_log(task_id, f"[quota] {quota_guard['message']}")
        elif quota_recovered:
            self.store.append_log(task_id, f"[quota] {quota_recovered}")

        return self._launch_round(
            task_id=task_id,
            round_no=next_round,
            worker=current["worker"],
            prompt=feedback,
            cwd=cwd,
            session_id=current.get("session_id"),
            model=effective_model,
            reasoning_effort=effective_effort,
            sandbox_mode=effective_sandbox,
            wait_seconds=wait_seconds,
            timeout_seconds=timeout_seconds,
            max_steps=effective_max_steps,
            read_only_dirs=validated_refs,
            done_event=done_event,
            cancel_event=cancel_event,
        )

    def _task_is_running(self, task_id: str, task: dict[str, Any] | None) -> bool:
        """True if the persisted status is running or a local round for this task has not finished yet."""
        if task and task.get("status") == "running":
            return True
        with self._lock:
            ev = self._events.get(task_id)
            return ev is not None and not ev.is_set() and task_id in self._active_rounds

    def _is_current_round(self, task_id: str, round_no: int) -> bool:
        with self._lock:
            return self._active_rounds.get(task_id) == round_no

    def _finish_round_if_current(
        self, task_id: str, round_no: int, done_event: threading.Event, **updates: Any
    ) -> bool:
        """Write a round's final state only if it is still the active round (never clobber a newer round)."""
        with self._lock:
            is_current = self._active_rounds.get(task_id) == round_no
            if is_current:
                try:
                    self.store.update_task(task_id, **updates)
                finally:
                    done_event.set()
                return True
        done_event.set()
        return False

    def _launch_round(
        self,
        task_id: str,
        round_no: int,
        worker: str,
        prompt: str,
        cwd: Path,
        session_id: str | None,
        model: str | None,
        reasoning_effort: str | None,
        sandbox_mode: str,
        wait_seconds: int,
        timeout_seconds: int,
        max_steps: int | None = None,
        read_only_dirs: list[Path] | None = None,
        done_event: threading.Event | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if done_event is None:
                done_event = threading.Event()
                if self._active_rounds.get(task_id) == round_no:
                    self._events[task_id] = done_event
            if cancel_event is None:
                cancel_event = threading.Event()
                if self._active_rounds.get(task_id) == round_no:
                    self._cancel_events[task_id] = cancel_event

        def _on_log(line: str) -> None:
            # A failing log sink must never break the worker's stdout/stderr pump.
            try:
                if self._is_current_round(task_id, round_no):
                    self.store.append_log(task_id, line)
            except Exception:  # noqa: BLE001
                pass

        ref_dirs = list(read_only_dirs or [])
        cli_prompt = prompt
        if ref_dirs and worker in ("claude", "codex"):
            ref_list = "\n".join(f"- {p}" for p in ref_dirs)
            cli_prompt = f"{prompt}\n\n{READ_ONLY_DIRS_CLI_NOTE}\n{ref_list}"

        def _runner() -> None:
            started = time.monotonic()
            try:
                if worker == "claude":
                    res = run_claude_task(
                        prompt=cli_prompt,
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
                        prompt=cli_prompt,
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
                        max_steps=max_steps,
                        read_only_dirs=ref_dirs,
                        timeout_seconds=timeout_seconds,
                        on_log=_on_log,
                    )
                else:
                    res = WorkerResult(ok=False, output="", error=f"Unknown worker: {worker}")

                elapsed = round(time.monotonic() - started, 2)
                git_files = _git_status_files(cwd)
                status = "cancelled" if cancel_event.is_set() else ("completed" if res.ok else "failed")
                quota_after = (
                    extract_worker_quota_point(self.quota_service.get_cached_quotas(), worker)
                    if self.quota_service is not None
                    else None
                )
                self._finish_round_if_current(
                    task_id,
                    round_no,
                    done_event,
                    status=status,
                    session_id=res.session_id or session_id,
                    output=res.output,
                    error=res.error,
                    usage=res.usage,
                    quota_after=quota_after,
                    elapsed_seconds=elapsed,
                    git_status=git_files,
                    files_touched=res.files_touched,
                )
                if self.quota_service is not None:
                    self.quota_service.trigger_background_refresh()
            except Exception as exc:  # noqa: BLE001
                elapsed = round(time.monotonic() - started, 2)
                try:
                    self._finish_round_if_current(
                        task_id,
                        round_no,
                        done_event,
                        status="failed",
                        error=f"Unexpected worker exception: {exc}",
                        elapsed_seconds=elapsed,
                    )
                except Exception:  # noqa: BLE001
                    pass
            finally:
                done_event.set()

        t = threading.Thread(target=_runner, name=f"worker-{task_id}", daemon=True)
        t.start()

        wait_clamped = max(0, min(int(wait_seconds), 120))
        if wait_clamped > 0:
            done_event.wait(timeout=wait_clamped)

        return self._view(self.store.get_task(task_id) or {})

    def check_task(
        self,
        task_id: str | None = None,
        task_ids: list[str] | None = None,
        wait_seconds: int = 0,
        limit: int = 20,
        max_output_chars: int = 1200,
        full_output: bool = False,
    ) -> dict[str, Any]:
        # Batch wait mode: wait until ALL listed parallel tasks finish (or shared deadline elapses) in 1 MCP call.
        clean_ids = [str(tid).strip() for tid in (task_ids or []) if str(tid).strip()]
        if clean_ids:
            wait_clamped = max(0, min(int(wait_seconds), 180))
            if wait_clamped > 0:
                deadline = time.monotonic() + wait_clamped
                for tid in clean_ids:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    with self._lock:
                        ev = self._events.get(tid)
                    if ev is not None:
                        ev.wait(timeout=rem)

            views: list[dict[str, Any]] = []
            running_count = 0
            completed_count = 0
            failed_count = 0
            for tid in clean_ids:
                task = self.store.get_task(tid)
                if not task:
                    views.append({"task_id": tid, "status": "not_found", "error": f"Task not found: {tid}"})
                    failed_count += 1
                    continue
                st = task.get("status")
                if st == "running":
                    running_count += 1
                elif st == "completed":
                    completed_count += 1
                else:
                    failed_count += 1
                views.append(
                    self._format_task_view(
                        task,
                        max_output_chars=max_output_chars,
                        full_output=full_output,
                    )
                )
            res: dict[str, Any] = {
                "all_done": running_count == 0,
                "running_count": running_count,
                "completed_count": completed_count,
                "failed_count": failed_count,
                "tasks": views,
            }
            hints: list[str] = []
            if running_count > 0:
                hints.append(
                    f"{running_count} task(s) still running. Call check_task(task_ids=..., wait_seconds=120) "
                    "once instead of frequent short polls to save orchestrator tokens."
                )
            budget, weekly = self._orchestrator_budget()
            if budget:
                res["orchestrator_budget"] = budget
            if weekly is not None and weekly < GEMINI_WEEKLY_LOW_PERCENT:
                hints.append(GEMINI_WEEKLY_HINT)
            if any((v.get("quota_guard") or {}).get("bypass") for v in views):
                hints.append(BYPASS_HINT)
            if hints:
                res["hint"] = " ".join(hints)
            return res

        if task_id:
            if wait_seconds > 0:
                with self._lock:
                    ev = self._events.get(task_id)
                if ev is not None:
                    ev.wait(timeout=max(0, min(int(wait_seconds), 180)))
            task = self.store.get_task(task_id)
            if not task:
                raise KeyError(f"Task not found: {task_id}")
            return self._view(
                task,
                max_output_chars=max_output_chars,
                full_output=full_output,
            )

        tasks = self.store.list_tasks(limit=limit)
        return {
            "count": len(tasks),
            "tasks": [
                {
                    "task_id": t["task_id"],
                    "worker": t.get("worker"),
                    "label": t.get("label"),
                    "model": t.get("model"),
                    "reasoning_effort": t.get("reasoning_effort"),
                    "status": t.get("status"),
                    "rounds": t.get("rounds"),
                    "elapsed_seconds": t.get("elapsed_seconds"),
                    "created_at_iso": _format_iso_ts(t.get("created_at")),
                    "updated_at_iso": _format_iso_ts(t.get("updated_at")),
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
            note = "No local worker for this task." if task.get("status") == "running" else "Task is not currently running."
            return {
                "task_id": task_id,
                "cancelled": False,
                "cancel_state": "none",
                "status": task.get("status"),
                "note": note,
            }
        cancel_ev.set()
        if done_ev is not None:
            done_ev.wait(timeout=5.0)
        updated = self.store.get_task(task_id) or task
        if updated.get("status") == "running":
            return {
                "task_id": task_id,
                "cancelled": False,
                "cancel_state": "requested",
                "status": "running",
                "note": "Cancellation requested; worker is still winding down.",
            }
        return {"task_id": task_id, "cancelled": True, "cancel_state": "done", "status": updated.get("status")}

    @staticmethod
    def _compact_usage(usage: Any) -> dict[str, Any]:
        """Strip verbose nested blobs (e.g. Claude iterations[]) to save orchestrator context tokens."""
        if not isinstance(usage, dict) or not usage:
            return {}
        compact: dict[str, Any] = {}
        in_tok = usage.get("input_tokens") or usage.get("prompt_tokens")
        out_tok = usage.get("output_tokens") or usage.get("completion_tokens")
        cache_read = usage.get("cached_input_tokens") or usage.get("cache_read_input_tokens")
        out_details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
        thinking = usage.get("reasoning_output_tokens") or out_details.get("thinking_tokens")
        steps = usage.get("num_turns") or usage.get("steps")
        cost_usd = usage.get("total_cost_usd")
        if in_tok is not None:
            compact["input_tokens"] = int(in_tok)
        if out_tok is not None:
            compact["output_tokens"] = int(out_tok)
        if cache_read:
            compact["cache_read_tokens"] = int(cache_read)
        if thinking:
            compact["thinking_tokens"] = int(thinking)
        if steps:
            compact["turns_or_steps"] = int(steps)
        if isinstance(cost_usd, (int, float)):
            compact["cost_usd"] = round(float(cost_usd), 4)
        return compact

    @staticmethod
    def _format_task_view(
        task: dict[str, Any],
        max_output_chars: int = 1200,
        full_output: bool = False,
        orchestrator_budget: str | None = None,
        gemini_weekly: float | None = None,
    ) -> dict[str, Any]:
        status = task.get("status")
        extra_hints: list[str] = []
        view: dict[str, Any] = {
            "task_id": task.get("task_id"),
            "worker": task.get("worker"),
            "label": task.get("label"),
            "status": status,
            "rounds": task.get("rounds"),
            "model": task.get("model"),
            "reasoning_effort": task.get("reasoning_effort"),
            "elapsed_seconds": task.get("elapsed_seconds"),
        }
        created_iso = _format_iso_ts(task.get("created_at"))
        updated_iso = _format_iso_ts(task.get("updated_at"))
        if created_iso:
            view["created_at_iso"] = created_iso
        if updated_iso:
            view["updated_at_iso"] = updated_iso
        if task.get("session_id"):
            view["session_id"] = task.get("session_id")
        if task.get("quota_guard"):
            guard = task["quota_guard"]
            view["quota_warning"] = guard.get("message")
            slim: dict[str, Any] = {
                "level": guard.get("level"),
                "window": guard.get("window"),
                "remaining_percent": guard.get("remaining_percent"),
                "downgraded": bool(guard.get("auto_downgraded")),
                "bypass": bool(guard.get("bypass")),
                "message": guard.get("message"),
            }
            view["quota_guard"] = slim
            if slim["bypass"]:
                extra_hints.append(BYPASS_HINT)
        if task.get("quota_recovered"):
            view["quota_recovered"] = task["quota_recovered"]

        if orchestrator_budget:
            view["orchestrator_budget"] = orchestrator_budget
        if gemini_weekly is not None and gemini_weekly < GEMINI_WEEKLY_LOW_PERCENT:
            extra_hints.append(GEMINI_WEEKLY_HINT)

        if status == "running":
            # Keep running poll responses ultra-tiny so orchestrator context doesn't bloat on polls.
            tail = [str(line)[:160] for line in (task.get("logs") or [])[-2:]]
            if tail:
                view["recent_logs"] = tail
            view["hint"] = " ".join(
                [
                    "Task is still running asynchronously. Call check_task(task_id=..., wait_seconds=120) "
                    "or batch check_task(task_ids=[...], wait_seconds=120) to minimize poll turns.",
                    *extra_hints,
                ]
            )
            return view

        raw_out = str(task.get("output") or "")
        if not full_output and max_output_chars > 0 and len(raw_out) > max_output_chars:
            omitted = len(raw_out) - max_output_chars
            view["output"] = (
                raw_out[:max_output_chars]
                + f"\n...[truncated {omitted} chars to save orchestrator tokens; full output is visible in Agent Monitor or pass full_output=true]"
            )
            view["output_truncated"] = True
        else:
            view["output"] = raw_out

        if task.get("error"):
            view["error"] = task.get("error")
        compact_u = DispatchManager._compact_usage(task.get("usage"))
        if compact_u:
            view["usage"] = compact_u
        if task.get("files_touched"):
            view["files_touched"] = task.get("files_touched")
        if task.get("git_status"):
            view["git_status"] = (task.get("git_status") or [])[:GIT_STATUS_VIEW_LIMIT]
        if extra_hints:
            view["hint"] = " ".join(extra_hints)
        if status != "completed":
            tail = [str(line)[:200] for line in (task.get("logs") or [])[-4:]]
            if tail:
                view["recent_logs"] = tail
        return view
