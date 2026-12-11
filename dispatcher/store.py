"""Thread-safe JSON persistence for dispatched tasks and DeepSeek conversation histories."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any


class TaskStore:
    """Stores task metadata and per-task conversation state on disk."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir = self.state_dir / "sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.tasks_file = self.state_dir / "tasks.json"
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.tasks_file.exists():
                self._tasks = {}
                return
            try:
                data = json.loads(self.tasks_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._tasks = data
            except (json.JSONDecodeError, OSError):
                self._tasks = {}

            # Any task previously marked 'running' from an earlier crashed process is now interrupted.
            changed = False
            for task in self._tasks.values():
                if task.get("status") == "running":
                    task["status"] = "interrupted"
                    task["error"] = "MCP server restarted while task was running."
                    task["updated_at"] = time.time()
                    changed = True
            if changed:
                self._save_locked()

    def _save_locked(self) -> None:
        tmp_file = self.tasks_file.with_suffix(".tmp")
        tmp_file.write_text(
            json.dumps(self._tasks, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_file.replace(self.tasks_file)

    def create_task(self, task_id: str, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            full = {
                "task_id": task_id,
                "created_at": now,
                "updated_at": now,
                "rounds": 1,
                "logs": [],
                **record,
            }
            self._tasks[task_id] = full
            self._save_locked()
            return dict(full)

    def update_task(self, task_id: str, **updates: Any) -> dict[str, Any]:
        with self._lock:
            if task_id not in self._tasks:
                raise KeyError(f"Task not found: {task_id}")
            task = self._tasks[task_id]
            task.update(updates)
            task["updated_at"] = time.time()
            self._save_locked()
            return dict(task)

    def append_log(self, task_id: str, line: str, max_lines: int = 80) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            logs = task.setdefault("logs", [])
            logs.append(line)
            if len(logs) > max_lines:
                del logs[: len(logs) - max_lines]
            task["updated_at"] = time.time()
            self._save_locked()

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            return dict(task) if task else None

    def list_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(
                self._tasks.values(),
                key=lambda item: item.get("updated_at", 0),
                reverse=True,
            )
            return [dict(item) for item in items[:limit]]

    def save_session_messages(self, session_id: str, messages: list[dict[str, Any]]) -> None:
        with self._lock:
            path = self.sessions_dir / f"{session_id}.json"
            path.write_text(json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")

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
