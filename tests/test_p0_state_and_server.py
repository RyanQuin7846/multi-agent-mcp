"""P0-B / P0-C (blind-benchmark side) / server.py destructive-boolean regression tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dispatcher import benchmark as benchmark_mod  # noqa: E402
from dispatcher import store as store_mod  # noqa: E402
from dispatcher.benchmark import BenchmarkManager, BenchmarkStore  # noqa: E402
from dispatcher.manager import DispatchManager  # noqa: E402
from dispatcher.store import TaskStore  # noqa: E402


def _no_window_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _dead_pid() -> int:
    """Return the PID of a process that has already exited."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"], **_no_window_kwargs())
    proc.wait(timeout=30)
    return proc.pid


def _read_tasks(state_dir: Path) -> dict[str, Any]:
    return json.loads((state_dir / "tasks.json").read_text(encoding="utf-8"))


class TestTaskStoreCrossInstance(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name) / "state"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_interleaved_create_update_loses_nothing(self) -> None:
        a = TaskStore(self.state_dir)
        b = TaskStore(self.state_dir)
        for i in range(5):
            a.create_task(f"a_{i}", {"status": "running", "worker": "codex"})
            b.create_task(f"b_{i}", {"status": "running", "worker": "claude"})
            a.update_task(f"a_{i}", status="completed", output=f"A{i}")
            b.append_log(f"b_{i}", f"log {i}")
            b.update_task(f"b_{i}", status="completed", output=f"B{i}")

        on_disk = _read_tasks(self.state_dir)
        expected = {f"a_{i}" for i in range(5)} | {f"b_{i}" for i in range(5)}
        self.assertEqual(set(on_disk), expected)
        for i in range(5):
            self.assertEqual(on_disk[f"a_{i}"]["output"], f"A{i}")
            self.assertEqual(on_disk[f"b_{i}"]["output"], f"B{i}")
            self.assertEqual(on_disk[f"b_{i}"]["logs"], [f"log {i}"])

        # Both live instances see the union (Agent Monitor visibility) and a fresh instance does too.
        self.assertEqual({t["task_id"] for t in a.list_tasks(limit=100)}, expected)
        self.assertEqual(b.get_task("a_3")["output"], "A3")
        self.assertEqual({t["task_id"] for t in TaskStore(self.state_dir).list_tasks(limit=100)}, expected)

        # Ownership / lease metadata is recorded.
        rec = on_disk["a_0"]
        self.assertEqual(rec["owner_pid"], os.getpid())
        self.assertEqual(rec["owner_instance_id"], store_mod.INSTANCE_ID)
        self.assertIsInstance(rec["heartbeat_at"], float)

        # No stray temp files left behind.
        self.assertEqual(list(self.state_dir.glob("*.tmp")), [])

    def test_concurrent_threads_two_instances(self) -> None:
        a = TaskStore(self.state_dir)
        b = TaskStore(self.state_dir)

        def _work(store: TaskStore, prefix: str) -> None:
            for i in range(25):
                store.create_task(f"{prefix}_{i}", {"status": "running"})
                store.update_task(f"{prefix}_{i}", status="completed")

        threads = [threading.Thread(target=_work, args=(a, "ta")), threading.Thread(target=_work, args=(b, "tb"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        on_disk = _read_tasks(self.state_dir)
        self.assertEqual(len(on_disk), 50)
        self.assertTrue(all(v["status"] == "completed" for v in on_disk.values()))

    def test_real_multi_process_writers_lose_nothing(self) -> None:
        script = textwrap.dedent(
            f"""
            import sys
            sys.path.insert(0, {str(ROOT)!r})
            from pathlib import Path
            from dispatcher.store import TaskStore
            s = TaskStore(Path(sys.argv[1]))
            for i in range(20):
                s.create_task(f"{{sys.argv[2]}}_{{i}}", {{"status": "running"}})
                s.update_task(f"{{sys.argv[2]}}_{{i}}", status="completed")
            """
        )
        self.state_dir.mkdir(parents=True, exist_ok=True)
        procs = [
            subprocess.Popen([sys.executable, "-c", script, str(self.state_dir), f"p{n}"], **_no_window_kwargs())
            for n in range(3)
        ]
        local = TaskStore(self.state_dir)
        for i in range(20):
            local.create_task(f"main_{i}", {"status": "completed"})
        for p in procs:
            self.assertEqual(p.wait(timeout=120), 0)

        on_disk = _read_tasks(self.state_dir)
        self.assertEqual(len(on_disk), 80)
        for n in range(3):
            self.assertTrue(all(on_disk[f"p{n}_{i}"]["status"] == "completed" for i in range(20)))


class TestTaskStoreLease(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name) / "state"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_live_instance_running_task_not_interrupted(self) -> None:
        a = TaskStore(self.state_dir)
        a.create_task("live_own", {"status": "running"})

        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **_no_window_kwargs())
        try:
            a.create_task(
                "live_other",
                {"status": "running", "owner_pid": sleeper.pid, "owner_instance_id": f"{sleeper.pid}-other"},
            )
            b = TaskStore(self.state_dir)  # instance B starts while A / sleeper are alive
            self.assertEqual(b.get_task("live_own")["status"], "running")
            self.assertEqual(b.get_task("live_other")["status"], "running")
            self.assertEqual(_read_tasks(self.state_dir)["live_other"]["status"], "running")
            # A keeps updating its task without being clobbered by B.
            a.update_task("live_own", status="completed", output="done")
            self.assertEqual(b.get_task("live_own")["status"], "completed")
        finally:
            sleeper.kill()
            sleeper.wait(timeout=30)

    def test_dead_pid_running_task_marked_interrupted(self) -> None:
        a = TaskStore(self.state_dir)
        dead = _dead_pid()
        a.create_task("dead_task", {"status": "running", "owner_pid": dead, "owner_instance_id": f"{dead}-x"})
        a.create_task("done_task", {"status": "completed", "owner_pid": dead})

        b = TaskStore(self.state_dir)
        self.assertEqual(b.get_task("dead_task")["status"], "interrupted")
        self.assertIn("restarted", b.get_task("dead_task")["error"])
        self.assertEqual(b.get_task("done_task")["status"], "completed")
        self.assertEqual(_read_tasks(self.state_dir)["dead_task"]["status"], "interrupted")

    def test_recycled_own_pid_with_foreign_instance_is_interrupted(self) -> None:
        a = TaskStore(self.state_dir)
        a.create_task("recycled", {"status": "running", "owner_pid": os.getpid(), "owner_instance_id": "old-process"})
        self.assertEqual(TaskStore(self.state_dir).get_task("recycled")["status"], "interrupted")

    def test_legacy_task_without_owner_uses_lease_threshold(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        legacy = {
            "stale": {"task_id": "stale", "status": "running", "updated_at": now - 3600},
            "fresh": {"task_id": "fresh", "status": "running", "updated_at": now - 5},
        }
        (self.state_dir / "tasks.json").write_text(json.dumps(legacy), encoding="utf-8")
        s = TaskStore(self.state_dir)
        self.assertEqual(s.get_task("stale")["status"], "interrupted")
        self.assertEqual(s.get_task("fresh")["status"], "running")

    def test_heartbeat_refresh_and_revise_claims_ownership(self) -> None:
        s = TaskStore(self.state_dir)
        s.create_task("hb", {"status": "running"})
        before = s.get_task("hb")["heartbeat_at"]
        time.sleep(0.02)
        s.touch_heartbeat("hb")
        mid = s.get_task("hb")["heartbeat_at"]
        self.assertGreater(mid, before)
        time.sleep(0.02)
        s.append_log("hb", "x")
        self.assertGreater(s.get_task("hb")["heartbeat_at"], mid)

        dead = _dead_pid()
        s.create_task("rev", {"status": "interrupted", "owner_pid": dead, "owner_instance_id": "gone"})
        s.update_task("rev", status="running")  # e.g. revise_task restarting it here
        rec = s.get_task("rev")
        self.assertEqual(rec["owner_pid"], os.getpid())
        self.assertEqual(rec["owner_instance_id"], store_mod.INSTANCE_ID)
        self.assertEqual(TaskStore(self.state_dir).get_task("rev")["status"], "running")


class TestRoundFaultInjection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "state"
        self.work = Path(temp.name) / "work"
        self.work.mkdir()

    def test_late_completion_cannot_overwrite_new_round_from_sibling(self):
        old = DispatchManager(self.state)
        old.store.create_task("task", {
            "status": "running", "worker": "codex", "working_dir": str(self.work), "session_id": "same-session",
        })
        old._active_rounds["task"] = 1
        self.assertTrue(old._finish_round_if_current("task", 1, threading.Event(), status="completed"))
        new = DispatchManager(self.state)
        with mock.patch.object(new, "_launch_round", return_value={}):
            new.revise_task("task", "next")
        done = threading.Event()
        self.assertFalse(old._finish_round_if_current("task", 1, done, status="failed", error="late result"))
        self.assertTrue(done.is_set())
        current = new.store.get_task("task")
        self.assertEqual((current["rounds"], current["status"], current["error"]), (2, "running", None))

    def test_alive_lease_survives_restart_with_old_heartbeat(self):
        with mock.patch.object(store_mod.time, "time", return_value=1_000):
            store = TaskStore(self.state, lease_seconds=1)
            store.create_task("alive", {"status": "running", "owner_pid": 12345})
        with (
            mock.patch.object(store_mod.time, "time", return_value=2_000),
            mock.patch.object(store_mod, "is_pid_alive", return_value=True),
        ):
            self.assertEqual(TaskStore(self.state, lease_seconds=1).get_task("alive")["status"], "running")

    def test_restart_marks_dead_round_interrupted_and_preserves_accounting(self):
        with mock.patch.object(store_mod.time, "time", return_value=1_000):
            store = TaskStore(self.state)
            store.create_task("dead", {
                "status": "running", "owner_pid": 12345, "started_at": 998, "rounds": 2, "elapsed_seconds": 3,
            })
        with (
            mock.patch.object(store_mod.time, "time", return_value=2_000),
            mock.patch.object(store_mod, "is_pid_alive", return_value=False),
        ):
            interrupted = TaskStore(self.state).get_task("dead")
        self.assertEqual((interrupted["status"], interrupted["elapsed_seconds"]), ("interrupted", 5))
        self.assertTrue(interrupted["usage_missing"])
        self.assertEqual(interrupted["elapsed_by_round"], [{"round": 2, "elapsed_seconds": 2, "interrupted": True}])
        self.assertEqual(TaskStore(self.state).get_task("dead"), interrupted)

    def test_interrupted_write_before_replace_preserves_old_snapshot(self):
        store = TaskStore(self.state)
        before = store.create_task("task", {"status": "completed", "output": "committed"})

        def interrupt(tmp, target):
            snapshot = json.loads(Path(tmp).read_text(encoding="utf-8"))
            self.assertEqual(snapshot["task"]["output"], "uncommitted")
            self.assertEqual(target, store.tasks_file)
            raise OSError("injected interruption before atomic replace")

        with mock.patch.object(store_mod.os, "replace", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "injected interruption"):
                store.update_task("task", output="uncommitted")
        self.assertEqual(TaskStore(self.state).get_task("task"), before)
        self.assertEqual(store.get_task("task"), before)
        self.assertEqual(list(self.state.glob("*.tmp")), [])


class TestCorruptStateBackup(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name) / "state"
        self.state_dir.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_corrupt_tasks_json_is_backed_up(self) -> None:
        garbage = '{"t1": {"status": "completed", "output": "precious"'  # truncated JSON
        (self.state_dir / "tasks.json").write_text(garbage, encoding="utf-8")
        s = TaskStore(self.state_dir)
        backups = list(self.state_dir.glob("tasks.json.corrupt.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), garbage)
        self.assertEqual(s.list_tasks(), [])
        s.create_task("new", {"status": "completed"})
        self.assertIn("new", _read_tasks(self.state_dir))
        self.assertEqual(backups[0].read_text(encoding="utf-8"), garbage)

    def test_corrupt_benchmarks_json_is_backed_up(self) -> None:
        garbage = "[not, valid json"
        (self.state_dir / "benchmarks.json").write_text(garbage, encoding="utf-8")
        bs = BenchmarkStore(self.state_dir)
        backups = list(self.state_dir.glob("benchmarks.json.corrupt.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), garbage)
        self.assertEqual(bs.list_recent(), [])


class TestBenchmarkStoreCrossInstance(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name) / "state"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_two_instances_merge_and_live_benchmark_kept(self) -> None:
        a = BenchmarkStore(self.state_dir)
        b = BenchmarkStore(self.state_dir)
        a.create("bench_a", {"status": "running"})
        b.create("bench_b", {"status": "completed"})
        a.update("bench_a", phase="judging")
        on_disk = json.loads((self.state_dir / "benchmarks.json").read_text(encoding="utf-8"))
        self.assertEqual(set(on_disk), {"bench_a", "bench_b"})

        dead = _dead_pid()
        b.create("bench_dead", {"status": "judging", "owner_pid": dead, "owner_instance_id": "gone"})
        c = BenchmarkStore(self.state_dir)
        self.assertEqual(c.get("bench_a")["status"], "running")  # live owner untouched
        self.assertEqual(c.get("bench_dead")["status"], "interrupted")
        self.assertEqual(c.get("bench_b")["status"], "completed")


class TestLoadOSErrorRetry(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name) / "state"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_task_store_transient_oserror_does_not_clobber_disk(self) -> None:
        seed = TaskStore(self.state_dir)
        seed.create_task("existing", {"status": "completed", "output": "keep me"})

        with mock.patch.object(store_mod, "read_json_map", side_effect=OSError("transient")):
            s = TaskStore(self.state_dir)
        self.assertIsNone(s._disk_sig)

        s.create_task("new", {"status": "completed"})
        on_disk = _read_tasks(self.state_dir)
        self.assertEqual(set(on_disk), {"existing", "new"})
        self.assertEqual(on_disk["existing"]["output"], "keep me")

    def test_benchmark_store_transient_oserror_does_not_clobber_disk(self) -> None:
        seed = BenchmarkStore(self.state_dir)
        seed.create("bench_existing", {"status": "completed"})

        with mock.patch.object(benchmark_mod, "read_json_map", side_effect=OSError("transient")):
            bs = BenchmarkStore(self.state_dir)
        self.assertIsNone(bs._disk_sig)

        bs.create("bench_new", {"status": "completed"})
        on_disk = json.loads((self.state_dir / "benchmarks.json").read_text(encoding="utf-8"))
        self.assertEqual(set(on_disk), {"bench_existing", "bench_new"})


class _FakeClock:
    def __init__(self) -> None:
        self._now = 1000.0
        self._lock = threading.Lock()

    def monotonic(self) -> float:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += seconds

    @staticmethod
    def time() -> float:
        return time.time()


class _FakeDispatcher:
    """Minimal DispatchManager stand-in whose candidate tasks never finish on their own."""

    def __init__(self, clock: _FakeClock, judge_completes_candidates: bool = False) -> None:
        self.clock = clock
        self.lock = threading.Lock()
        self.dispatched: list[dict[str, Any]] = []
        self.cancelled: list[str] = []
        self.status: dict[str, str] = {}
        self.candidates_complete = judge_completes_candidates

    def dispatch_task(self, **kwargs: Any) -> dict[str, Any]:
        with self.lock:
            tid = f"task_{len(self.dispatched)}"
            self.dispatched.append({"task_id": tid, **kwargs})
            is_judge = str(kwargs.get("task_label") or "").startswith("[盲测评委]")
            self.status[tid] = "completed" if (self.candidates_complete and not is_judge) else "running"
        return {"task_id": tid, "status": "running"}

    def check_task(self, task_id: str, wait_seconds: int = 0, full_output: bool = False) -> dict[str, Any]:
        self.clock.advance(max(1, wait_seconds) + 1)
        with self.lock:
            st = self.status[task_id]
        return {"task_id": task_id, "status": st, "output": f"answer from {task_id}" if st == "completed" else ""}

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        with self.lock:
            self.cancelled.append(task_id)
            # First cancellation finishes within the window, later ones are still winding down.
            if len(self.cancelled) == 1:
                self.status[task_id] = "cancelled"
                return {"task_id": task_id, "cancelled": True, "cancel_state": "done", "status": "cancelled"}
            return {
                "task_id": task_id,
                "cancelled": False,
                "cancel_state": "requested",
                "status": "running",
                "note": "Cancellation requested; worker is still winding down.",
            }


class TestBenchmarkDeadlineCancel(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.state_dir = self.base / "state"
        self.workspace = self.base / "ws"
        self.workspace.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, fake: _FakeDispatcher, clock: _FakeClock) -> dict[str, Any]:
        with mock.patch.object(benchmark_mod, "time", clock):
            mgr = BenchmarkManager(self.state_dir, dispatch_manager=fake)  # type: ignore[arg-type]
            view = mgr.start_benchmark(
                prompt="do it",
                working_dir=str(self.workspace),
                candidates=[{"worker": "claude"}, {"worker": "codex"}, {"worker": "deepseek"}],
                wait_seconds=0,
                timeout_seconds=60,
            )
            bid = view["benchmark_id"]
            deadline = time.time() + 30
            rec: dict[str, Any] = {}
            while time.time() < deadline:
                rec = mgr.store.get(bid) or {}
                if rec.get("status") not in ("running", "judging"):
                    break
                time.sleep(0.02)
        return rec

    def test_candidate_deadline_cancels_all_running_candidates(self) -> None:
        clock = _FakeClock()
        fake = _FakeDispatcher(clock)
        rec = self._run(fake, clock)

        self.assertEqual(rec["status"], "failed")
        self.assertEqual(sorted(fake.cancelled), ["task_0", "task_1", "task_2"])
        # Judge must never be dispatched once candidates timed out.
        self.assertEqual(len(fake.dispatched), 3)
        statuses = {c["task_id"]: c["status"] for c in rec["candidates"]}
        self.assertEqual(statuses[fake.cancelled[0]], "cancelled")
        for tid in fake.cancelled[1:]:
            self.assertEqual(statuses[tid], "timeout")  # never reported as cancelled while still winding down
        self.assertTrue(all("deadline" in (c.get("error") or "") for c in rec["candidates"]))

    def test_judge_deadline_cancels_judge(self) -> None:
        clock = _FakeClock()
        fake = _FakeDispatcher(clock, judge_completes_candidates=True)
        rec = self._run(fake, clock)

        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["phase"], "judging")
        self.assertEqual(len(fake.dispatched), 4)
        self.assertEqual(fake.cancelled, ["task_3"])


class TestWorktreeCleanupStrictBool(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.state_dir = self.base / "state"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _call(self, srv: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "worktree_cleanup", "arguments": arguments},
            }
        )
        assert resp is not None
        return resp["result"]

    def test_non_bool_flags_rejected_before_any_git_call(self) -> None:
        import server as server_mod
        from dispatcher import manager as manager_mod

        srv = server_mod.build_server(state_dir=self.state_dir)
        base_args = {"repo_path": str(self.base), "worktree_path": str(self.base / "wt")}
        bad_values: list[Any] = ["false", "true", "0", "", 1, 0, "False"]
        with mock.patch.object(manager_mod, "cleanup_worktree") as cleanup:
            for key in ("force", "delete_branch"):
                for bad in bad_values:
                    result = self._call(srv, {**base_args, key: bad})
                    self.assertTrue(result["isError"], f"{key}={bad!r} must be rejected")
                    self.assertIn("must be a JSON boolean", result["content"][0]["text"])
            cleanup.assert_not_called()

            cleanup.return_value = {"removed": True}
            self._call(srv, {**base_args, "force": False, "delete_branch": None})
            cleanup.assert_called_once_with(
                repo_path=base_args["repo_path"], worktree_path=base_args["worktree_path"], delete_branch=False, force=False
            )
            cleanup.reset_mock()
            self._call(srv, {**base_args, "force": True, "delete_branch": True})
            self.assertIs(cleanup.call_args.kwargs["force"], True)
            self.assertIs(cleanup.call_args.kwargs["delete_branch"], True)

    def test_string_false_never_force_removes_dirty_worktree(self) -> None:
        import server as server_mod
        from dispatcher.worktree import create_worktree

        repo = self.base / "repo"
        repo.mkdir()

        def git(*args: str) -> None:
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, **_no_window_kwargs())

        git("init", "-q")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        git("config", "commit.gpgsign", "false")
        (repo / "a.txt").write_text("base\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-q", "-m", "init")

        wt_info = create_worktree(repo_path=str(repo), worker="codex", task_slug="strict-bool")
        wt_path = Path(wt_info["worktree_path"])
        (wt_path / "a.txt").write_text("uncommitted work\n", encoding="utf-8")

        srv = server_mod.build_server(state_dir=self.state_dir)
        result = self._call(srv, {"repo_path": str(repo), "worktree_path": str(wt_path), "force": "false", "delete_branch": "false"})
        self.assertTrue(result["isError"])
        self.assertTrue(wt_path.exists())
        self.assertEqual((wt_path / "a.txt").read_text(encoding="utf-8"), "uncommitted work\n")

        # A real boolean false also refuses to drop uncommitted changes.
        result = self._call(srv, {"repo_path": str(repo), "worktree_path": str(wt_path), "force": False})
        self.assertTrue(result["isError"])
        self.assertEqual((wt_path / "a.txt").read_text(encoding="utf-8"), "uncommitted work\n")


if __name__ == "__main__":
    unittest.main()
