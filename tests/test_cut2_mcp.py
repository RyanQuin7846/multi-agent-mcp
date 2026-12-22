import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dispatcher import manager as manager_mod  # noqa: E402
from dispatcher import worktree  # noqa: E402
from dispatcher.manager import DispatchManager  # noqa: E402
from dispatcher.store import TaskStore  # noqa: E402
from dispatcher.workers.base import WorkerResult  # noqa: E402
from server import build_server  # noqa: E402


def call(server, name, **arguments):
    response = server.handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })
    return response["result"]


class TestCut2MCP(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_path = Path(tmp.name)

    def result(self, server, name, **arguments):
        reply = call(server, name, **arguments)
        self.assertFalse(reply.get("isError"), reply)
        return reply["structuredContent"]

    def test_stage_and_context_files_across_task_rounds(self):
        for worker in ("claude", "codex", "deepseek"):
            with self.subTest(worker=worker), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                cwd = tmp_path / "workspace"
                refs = tmp_path / "references"
                cwd.mkdir()
                refs.mkdir()
                local = cwd / "local.txt"
                external = refs / "board.md"
                for path in (local, external):
                    path.write_text("Contents must stay out of the prompt.", encoding="utf-8")
                state_dir = tmp_path / "state"
                server = build_server(state_dir, compact_mode=True)

                def run_worker(**kwargs):
                    # Wait for post-completion Git work before restoring mocks and removing cwd.
                    workers.callback(threading.current_thread().join, 5)
                    return WorkerResult(True, "done", "session")

                with (
                    mock.patch.object(DispatchManager, "_apply_quota_guard", return_value=(None,) * 5),
                    mock.patch.object(manager_mod, "_git_status_files", return_value=[]),
                    mock.patch.object(manager_mod.QuotaService, "trigger_background_refresh"),
                    mock.patch.object(
                        manager_mod, f"run_{worker}_task", side_effect=run_worker
                    ) as run,
                    ExitStack() as workers,
                ):
                    first = self.result(
                        server, "dispatch_task", worker=worker, prompt="start", working_dir=str(cwd),
                        stage="scaffold", context_files=[local.name, str(external), str(local)],
                        read_only_dirs=[str(refs)], wait_seconds=5,
                    )
                    task_id = first["task_id"]
                    self.assertEqual(first["status"], "completed")
                    self.assertEqual(first["stage"], "scaffold")
                    self.assertIsNone(run.call_args.kwargs["session_id"])
                    prompt = run.call_args.kwargs["prompt"]
                    self.assertIn("Read-only context files", prompt)
                    self.assertEqual(prompt.count(str(local.resolve())), 1)
                    self.assertIn(str(external.resolve()), prompt)
                    self.assertNotIn("Contents must stay out", prompt)

                    revised = self.result(
                        server, "revise_task", task_id=task_id, feedback="finish", stage="converge", wait_seconds=5
                    )
                    self.assertEqual(revised["task_id"], task_id)
                    self.assertEqual(revised["status"], "completed")
                    self.assertEqual(revised["rounds"], 2)
                    self.assertEqual(revised["stage"], "converge")
                    self.assertEqual(run.call_count, 2)
                    self.assertEqual(run.call_args.kwargs["session_id"], "session")
                    self.assertIn(str(external.resolve()), run.call_args.kwargs["prompt"])
                    self.assertEqual(self.result(server, "check_task", task_id=task_id)["stage"], "converge")
                    self.assertEqual(self.result(server, "check_task", task_ids=[task_id])["tasks"][0]["stage"], "converge")
                    self.assertEqual(self.result(server, "check_task")["tasks"][0]["stage"], "converge")
                    saved = TaskStore(state_dir).get_task(task_id)
                    self.assertEqual(saved["stage"], "converge")
                    self.assertEqual(saved["context_files"], [str(local.resolve()), str(external.resolve())])
                    self.assertEqual(saved["prompt"], "start")

                    cleared = self.result(
                        server, "revise_task", task_id=task_id, feedback="wrap up", context_files=[], wait_seconds=5
                    )
                    self.assertEqual(cleared["stage"], "converge")
                    self.assertNotIn("Read-only context files", run.call_args.kwargs["prompt"])

    def test_revise_without_session_leaves_tasks_unchanged(self):
        state_dir = self.tmp_path / "state"
        server = build_server(state_dir)
        store = TaskStore(state_dir)
        cases = {
            "missing": {},
            "null": {"session_id": None},
            "empty": {"session_id": ""},
            "blank": {"session_id": " \t\n"},
        }
        with (
            mock.patch.object(DispatchManager, "_launch_round") as launch,
            mock.patch.object(DispatchManager, "_apply_quota_guard") as quota,
        ):
            for task_id, session_fields in cases.items():
                with self.subTest(task_id=task_id):
                    store.create_task(task_id, {
                        "worker": "codex",
                        "working_dir": str(self.tmp_path),
                        "status": "completed",
                        "rounds": 1,
                        "stage": "scaffold",
                        **session_fields,
                    })
                    before = store.list_tasks()
                    rejected = call(server, "revise_task", task_id=task_id, feedback="finish", stage="converge")
                    self.assertTrue(rejected["isError"])
                    error = json.loads(rejected["content"][0]["text"])
                    self.assertEqual(error["type"], "TaskConflictError")
                    self.assertIn(task_id, error["error"])
                    self.assertIn("session_id", error["error"])
                    self.assertIn("Call dispatch_task explicitly", error["error"])
                    self.assertEqual(store.list_tasks(), before)
                    launch.assert_not_called()
                    quota.assert_not_called()

    def test_invalid_stage_and_context_leave_tasks_unchanged(self):
        tmp_path = self.tmp_path
        manager = DispatchManager(tmp_path / "state")
        cwd = tmp_path / "workspace"
        cwd.mkdir()
        outside = tmp_path / "outside.txt"
        outside.touch()
        manager.store.create_task("old", {
            "worker": "codex", "working_dir": str(cwd), "status": "completed", "session_id": "session",
        })
        self.assertIsNone(manager.check_task(task_id="old")["stage"])

        bad_options = [
            {"stage": "build"},
            {"context_files": ["same.txt"] * 17},
            {"context_files": "missing.txt"},
            {"context_files": ["missing.txt"]},
            {"context_files": ["."]},
            {"context_files": ["../outside.txt"]},
            {"context_files": [str(outside)]},
        ]
        for options in bad_options:
            with self.assertRaisesRegex(ValueError, next(iter(options))):
                manager.dispatch_task("codex", "start", str(cwd), **options)
            with self.assertRaisesRegex(ValueError, next(iter(options))):
                manager.revise_task("old", "finish", **options)
        self.assertEqual([t["task_id"] for t in manager.store.list_tasks()], ["old"])
        self.assertEqual(manager.store.get_task("old")["status"], "completed")

    def test_cleanup_protects_active_worktree_and_honors_force(self):
        for status, binding in (("running", "working_dir"), ("queued", "worktree_path")):
            with self.subTest(status=status, binding=binding), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                state_dir = tmp_path / "state"
                server = build_server(state_dir)
                store = TaskStore(state_dir)
                target = tmp_path / "worktree"
                (target / "subdir").mkdir(parents=True)
                store.create_task("busy", {"status": status, binding: str(target / "subdir")})
                for i in range(101):
                    store.create_task(f"recent-{i}", {"status": "completed", "working_dir": str(target)})
                args = {"repo_path": str(tmp_path), "worktree_path": str(target)}
                with mock.patch.object(manager_mod, "cleanup_worktree", return_value={"removed": True}) as cleanup:
                    rejected = call(server, "worktree_cleanup", **args)
                    self.assertTrue(rejected["isError"])
                    self.assertIn(f"{status} task busy", rejected["content"][0]["text"])
                    cleanup.assert_not_called()
                    self.assertTrue(self.result(server, "worktree_cleanup", **args, force=True)["removed"])
                    cleanup.assert_called_once_with(**args, delete_branch=False, force=True)
                    store.update_task("busy", status="completed")
                    store.create_task("elsewhere", {"status": "queued", "working_dir": str(target.with_name("worktree-other"))})
                    self.assertTrue(self.result(server, "worktree_cleanup", **args)["removed"])
                    self.assertFalse(cleanup.call_args.kwargs["force"])

    def test_cleanup_checks_both_bindings_without_claiming_other_worktrees(self):
        cases = (
            ("other", "repo.worktrees/task", "repo.worktrees/task", True),
            ("other", "repo.worktrees/task/src", "repo.worktrees/task", True),
            ("repo.worktrees/task", "repo", "repo.worktrees/task", True),
            ("repo.worktrees/task/src", "repo.worktrees", "repo.worktrees/task", True),
            ("repo.worktrees", "repo", "repo.worktrees/task", False),
            ("other", "repo", "repo/.worktrees/task", False),
            (".", ".", "repo.worktrees/task", False),
        )
        for worktree_binding, working_dir, target, blocked in cases:
            with (
                self.subTest(worktree_binding=worktree_binding, working_dir=working_dir, target=target, blocked=blocked),
                tempfile.TemporaryDirectory() as tmp,
            ):
                tmp_path = Path(tmp)
                manager = DispatchManager(tmp_path / "state")
                repo = tmp_path / "repo"
                target_path = tmp_path / target
                worktree_binding = tmp_path / worktree_binding
                working_dir = tmp_path / working_dir
                for path in (repo, target_path, worktree_binding, working_dir):
                    path.mkdir(parents=True, exist_ok=True)
                manager.store.create_task("active", {
                    "status": "running", "worktree_path": str(worktree_binding), "working_dir": str(working_dir),
                })
                with mock.patch.object(manager_mod, "cleanup_worktree", return_value={"removed": True}) as cleanup:
                    if blocked:
                        with self.assertRaisesRegex(manager_mod.TaskConflictError, "running task active"):
                            manager.worktree_cleanup(str(repo), str(target_path))
                        cleanup.assert_not_called()
                    else:
                        self.assertTrue(manager.worktree_cleanup(str(repo), str(target_path))["removed"])
                        cleanup.assert_called_once()

    def test_worktree_diff_summary_skips_patch_commands(self):
        tmp_path = self.tmp_path
        server = build_server(tmp_path / "state", compact_mode=True)
        commands = {
            ("status", "--short"): " M tracked.txt\n?? new.txt\n",
            ("diff", "--no-ext-diff", "--no-textconv", "--stat", "HEAD~1", "--"): " tracked.txt | 1 +\n",
            ("ls-files", "--others", "--exclude-standard", "-z"): "new.txt\0",
        }

        def git(args, cwd):
            self.assertEqual(cwd, tmp_path.resolve())
            return subprocess.CompletedProcess(args, 0, commands[tuple(args)], "")

        with mock.patch.object(worktree, "_run_git", side_effect=git) as run:
            summary = self.result(
                server, "worktree_diff", worktree_path=str(tmp_path), base_ref="HEAD~1", summary_only=True
            )
            self.assertEqual(summary, {
                "status_short": "M tracked.txt\n?? new.txt",
                "diff_stat": "tracked.txt | 1 +",
                "untracked_files": ["new.txt"],
            })
            self.assertEqual(run.call_count, len(commands))
            invalid = call(server, "worktree_diff", worktree_path=str(tmp_path), summary_only="false")
            self.assertTrue(invalid["isError"])
            self.assertEqual(run.call_count, len(commands))

    def test_cleanup_and_dispatch_coordinate_between_managers(self):
        tmp_path = self.tmp_path
        state_dir = tmp_path / "state"
        cleanup_manager = DispatchManager(state_dir)
        dispatch_manager = DispatchManager(state_dir)
        target = tmp_path / "worktree"
        target.mkdir()
        cleanup_started = threading.Event()
        finish_cleanup = threading.Event()
        dispatch_started = threading.Event()

        def remove(**kwargs):
            cleanup_started.set()
            self.assertTrue(finish_cleanup.wait(5))
            target.rmdir()
            return {"removed": True}

        def quota(**kwargs):
            dispatch_started.set()
            return (None,) * 5

        with (
            mock.patch.object(manager_mod, "cleanup_worktree", side_effect=remove),
            mock.patch.object(dispatch_manager, "_apply_quota_guard", side_effect=quota),
            mock.patch.object(dispatch_manager, "_launch_round") as launch,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            removal = pool.submit(cleanup_manager.worktree_cleanup, str(tmp_path), str(target))
            try:
                self.assertTrue(cleanup_started.wait(5))
                dispatch = pool.submit(dispatch_manager.dispatch_task, "codex", "start", str(target))
                self.assertTrue(dispatch_started.wait(5))
                with self.assertRaises(FutureTimeoutError):
                    dispatch.result(timeout=0.1)
            finally:
                finish_cleanup.set()
            self.assertTrue(removal.result(timeout=5)["removed"])
            with self.assertRaisesRegex(ValueError, "working_dir does not exist"):
                dispatch.result(timeout=5)
            launch.assert_not_called()

    def test_check_task_cache_read_ratio(self):
        cases = (
            ("claude", {"input_tokens": 7, "cache_read_input_tokens": 5, "cache_creation_input_tokens": 1}, 0.3846),
            ("codex", {"input_tokens": 9, "cached_input_tokens": 2}, 0.2222),
            ("deepseek", {"prompt_tokens": 6, "prompt_cache_hit_tokens": 1}, 0.1667),
            ("codex", {"input_tokens": 9}, None),
            ("codex", {"input_tokens": 0, "cached_input_tokens": 0}, None),
        )
        for worker, usage, expected in cases:
            with self.subTest(worker=worker, usage=usage, expected=expected), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                manager = DispatchManager(tmp_path / "state")
                manager.store.create_task("t", {"worker": worker, "status": "completed", "usage": usage})
                compact = manager.check_task(task_id="t")["usage"]
                if expected is None:
                    self.assertNotIn("cache_read_ratio", compact)
                else:
                    self.assertEqual(compact["cache_read_ratio"], expected)
