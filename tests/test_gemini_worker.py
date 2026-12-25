from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import server
from dispatcher import benchmark, manager, presets, quota
from dispatcher.usage import normalize_usage
from dispatcher.workers import base, deepseek_worker, gemini_worker as gem


SWITCH = "MULTI_AGENT_ENABLE_GEMINI_WORKER"
HOST = "MULTI_AGENT_HOST_CLIENT"
DISABLED = "MULTI_AGENT_DISABLED_WORKERS"
POLICY_DEFAULTS = {HOST: "", DISABLED: "", SWITCH: ""}
S1, S2, S3 = "gemini-helium-medium", "gemini-helium-high", "gemini-4-neon-high"
SUCCESS = json.dumps({
    "status": "SUCCESS", "response": "done", "conversation_id": "abc", "num_turns": 2,
    "usage": {"input_tokens": 19501, "output_tokens": 33, "thinking_tokens": 31,
              "cache_read_tokens": 12, "total_tokens": 19534},
})


class WorkerPolicyTests(unittest.TestCase):
    def test_host_aliases_and_enabled_workers(self):
        for raw, host, disabled in (
            (" Antigravity ", "gemini", {"gemini"}),
            ("claude", "claude", {"claude"}),
            ("codex", "codex", {"codex"}),
            ("deepseek", "deepseek", {"deepseek"}),
            ("local", "", set()),
            ("qwen", "", set()),
            ("Strata", "", set()),
            ("none", "", set()),
            ("", "", {"gemini"}),
            ("openai", "codex", {"codex"}),
            ("chatgpt", "codex", {"codex"}),
            ("anthropic", "claude", {"claude"}),
            (" Unknown ", "unknown", set()),
        ):
            with self.subTest(raw=raw), patch.dict(os.environ, {**POLICY_DEFAULTS, HOST: raw}):
                self.assertEqual(base.host_client(), host)
                self.assertEqual(base.disabled_workers(), disabled)
                self.assertEqual(base.enabled_workers(), tuple(w for w in base.ALL_WORKERS if w not in disabled))

    def test_disabled_list_and_legacy_switch(self):
        with patch.dict(os.environ, {HOST: "claude", DISABLED: " Codex,DEEPSEEK,codex,invalid ", SWITCH: "1"}):
            self.assertEqual(base.enabled_workers(), ("gemini",))
            self.assertFalse(base.is_worker_enabled("invalid"))
            os.environ[SWITCH] = "0"
            self.assertEqual(base.enabled_workers(), ())
        with patch.dict(os.environ, {HOST: "antigravity", DISABLED: "", SWITCH: "1"}):
            self.assertFalse(base.is_worker_enabled("gemini"))

    def test_child_environment_blocks_each_worker(self):
        parent = {HOST: "local", DISABLED: " Codex,claude,CODEX ", SWITCH: "1", "PATH": "original"}
        for worker in base.ALL_WORKERS:
            with self.subTest(worker=worker):
                child = base.child_env_for_worker(worker, parent)
                self.assertEqual(child[DISABLED], ",".join(sorted({"claude", "codex", worker})))
                self.assertEqual(child["PATH"], "original")
                self.assertEqual(child[SWITCH], "0" if worker == "gemini" else "1")
                self.assertEqual(parent[DISABLED], " Codex,claude,CODEX ")
                with patch.dict(os.environ, child, clear=True):
                    self.assertFalse(base.is_worker_enabled(worker))
        with patch.dict(os.environ, parent, clear=True):
            self.assertEqual(base.child_env_for_worker("deepseek")[DISABLED], "claude,codex,deepseek")


class BinaryTests(unittest.TestCase):
    def test_reject_wrappers_prefer_native(self):
        with tempfile.TemporaryDirectory() as root, patch.object(gem.shutil, "which", return_value=None):
            native = Path(root) / "agy.exe"
            for suffix in (".cmd", ".bat"):
                wrapper = native.with_suffix(suffix)
                wrapper.touch()
                with patch.dict(os.environ, {"AGY_BIN": str(wrapper)}):
                    self.assertIsNone(gem.find_agy_binary())
                    native.touch()
                    self.assertEqual(gem.find_agy_binary(), str(native))
                    native.unlink()


class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            **POLICY_DEFAULTS, SWITCH: "1", "GEMINI_MODEL": "", "GEMINI_HIGH_MODEL": "", "GEMINI_EFFORT": "",
        }))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(gem, "find_agy_binary", return_value="agy.exe"))
        self.probe = self.enterContext(patch.object(gem, "run_no_child_subprocess"))
        self.run_cli = self.enterContext(patch.object(
            gem, "run_subprocess_cancellable", return_value=(0, SUCCESS, "", False)
        ))

    def test_switch_and_doctor(self):
        mgr = manager.DispatchManager(self.root)
        for name in ("claude", "codex", "deepseek"):
            self.enterContext(patch.object(manager, f"check_{name}_health", return_value={}))
        for value in ("yes", "true", "01", "0", ""):
            os.environ[SWITCH] = value
            self.assertFalse(gem.gemini_enabled())
        del os.environ[SWITCH]
        self.assertIn(SWITCH, gem.check_gemini()["hint"])
        off = mgr.doctor()
        self.assertEqual(off["gemini_worker"], {"enabled": False})
        self.assertEqual(set(off["workers"]), {"codex", "claude", "deepseek"})
        self.probe.assert_not_called()
        os.environ[SWITCH] = " 1 "
        self.probe.return_value.returncode = 0
        self.probe.return_value.stdout = "agy 1.2\n"
        on = mgr.doctor()
        self.assertEqual(on["gemini_worker"], {"enabled": True})
        self.assertEqual(on["workers"]["gemini"]["version"], "agy 1.2")
        self.assertEqual(on["workers"]["gemini"]["default_model"], S2)

    @patch.object(manager, "_git_status_files", return_value=[])
    @patch.object(manager, "snapshot_read_only", return_value={})
    @patch.object(manager, "diff_read_only", return_value=[])
    def test_manager_boundary_resume_and_disabled_gates(self, *_):
        mgr = manager.DispatchManager(self.root / "state")
        ref = self.root / "ref"
        ref.mkdir()
        work = self.root / "work"
        work.mkdir()
        first = mgr.dispatch_task(worker="gemini", prompt="inspect", working_dir=str(work),
                                  read_only_dirs=[str(ref)], reasoning_effort="high")
        self.assertEqual(first["status"], "completed")
        cmd = self.run_cli.call_args.kwargs["cmd"]
        self.assertIn(str(ref), cmd[2])
        self.assertIn(manager.READ_ONLY_DIRS_CLI_NOTE, cmd[2])
        self.assertIn(S3, cmd)
        self.assertNotIn("--add-dir", cmd)
        second = mgr.revise_task(first["task_id"], "again")
        self.assertEqual(second["status"], "completed")
        self.assertEqual(self.run_cli.call_args.kwargs["cmd"][-2:], ["--conversation", "abc"])
        del os.environ[SWITCH]
        disabled = {"error": base.worker_disabled_error("gemini")}
        self.assertEqual(mgr.dispatch_task(worker="Gemini"), disabled)
        self.assertEqual(mgr.revise_task(first["task_id"], "again"), disabled)
        self.assertEqual(self.run_cli.call_count, 2)

    def test_modes_and_logs(self):
        for sandbox, mode in (("read-only", "plan"), ("workspace-write", "accept-edits"),
                              ("full-access", "accept-edits")):
            logs = []
            result = gem.run_gemini_task("task", self.root, session_id="sid", sandbox_mode=sandbox,
                                         timeout_seconds=42, on_log=logs.append, read_only_dirs=[self.root])
            self.assertTrue(result.ok)
            args = self.run_cli.call_args.kwargs
            expected = ["agy.exe", "-p", "task", "--model", S2, "--mode", mode,
                        "--output-format", "json", "--print-timeout", "42s"]
            if sandbox == "full-access":
                expected.append("--dangerously-skip-permissions")
            self.assertEqual(args["cmd"], expected + ["--conversation", "sid"])
            self.assertEqual(args["env"][SWITCH], "0")
            self.assertEqual(args["env"][DISABLED], "gemini")
            self.assertEqual(args["timeout_seconds"], 57)
            self.assertIsNone(args.get("on_log"))
            self.assertEqual(len(logs), 2)
            self.assertTrue(logs[0].startswith("[gemini] launching ("))
            self.assertTrue(logs[1].startswith("[gemini] done ("))

    def test_last_json_usage(self):
        pretty = json.dumps(json.loads(SUCCESS), indent=2)
        self.run_cli.return_value = (0, '{"status":"ERROR"}\n' + pretty + "\nnoise\n{", "", False)
        result = gem.run_gemini_task("task", self.root, model="explicit")
        self.assertIn("explicit", self.run_cli.call_args.kwargs["cmd"])
        self.assertEqual((result.output, result.session_id), ("done", "abc"))
        self.assertEqual(result.usage["turns_or_steps"], 2)
        usage = normalize_usage(result.usage)
        self.assertEqual(usage["provider"], "gemini")
        self.assertEqual((usage["input_total"], usage["input_cached"], usage["output"],
                          usage["reasoning"], usage["steps"]), (19501, 12, 33, 31, 2))

    def test_invalid_results(self):
        for code, stdout in ((1, SUCCESS), (0, "done"), (0, SUCCESS + '\n{"status":"ERROR"}'),
                             (0, '{"response":"done"}'), (0, '{"status":"SUCCESS","response":" "}'),
                             (0, '{"status":"SUCCESS","response":42}')):
            self.run_cli.return_value = (code, stdout, "", False)
            result = gem.run_gemini_task("task", self.root)
            self.assertFalse(result.ok)
            self.assertTrue(result.error)

    def test_timeout_and_cancel(self):
        self.run_cli.return_value = (-1, SUCCESS, "Process timed out after 57s.", False)
        self.assertIn("timed out", gem.run_gemini_task("task", self.root).error)
        self.run_cli.return_value = (-1, "", "", True)
        result = gem.run_gemini_task("task", self.root, on_cancel_handle=lambda cancel: cancel())
        self.assertIn("cancelled", result.error)
        self.assertTrue(self.run_cli.call_args.kwargs["cancel_event"].is_set())

    def test_invalid_args(self):
        for args in ({"model": "--unsafe"}, {"session_id": "a\x00b"}):
            with self.assertRaises(ValueError):
                gem.run_gemini_task("task", self.root, **args)
        self.assertIn("30000", gem.run_gemini_task("x" * 30001, self.root).error)
        self.assertIn("NUL", gem.run_gemini_task("\x00", self.root).error)
        self.run_cli.assert_not_called()

    def test_models(self):
        for effort, model in ((None, S2), ("low", S1), ("medium", S2), ("high", S3),
                              ("xhigh", S3), ("max", S3)):
            self.assertEqual(quota.resolve_worker_default_model("gemini", effort), model)
        os.environ.update(GEMINI_MODEL="custom", GEMINI_HIGH_MODEL="big", GEMINI_EFFORT="high")
        self.assertEqual(quota.resolve_worker_default_model("gemini"), "big")
        self.assertEqual(quota.resolve_worker_default_model("gemini", "medium"), "custom")

    def test_ladder_and_windows(self):
        for model in (S3, "gemini-4-neon-xhigh", "gemini-4-neon-medium", "gemini-4-carbon-high",
                      "gemini-4-carbon-medium", S2, S1):
            for rem, level, expected in ((15, "warning", S1 if model in (S1, S2) else S2),
                                         (5, "critical", S1)):
                data = {"gemini": {"status": "ok", "five_hour": {"remaining_percent": 90},
                                   "weekly": {"remaining_percent": rem}}}
                guard = quota.evaluate_worker_quota(data, "gemini", requested_model=model,
                                                    warn_percent=20, critical_percent=10)
                self.assertEqual((guard["window"], guard["level"]), ("7d", level))
                self.assertEqual(guard["effective_model"], expected)
                self.assertEqual(guard["auto_downgraded"], model != S1)

    def test_alternatives(self):
        data = {"gemini": {"status": "ok", "five_hour": {"remaining_percent": 90}},
                "codex": {"status": "ok", "five_hour": {"remaining_percent": 1}}}
        for flag in ("0", "1"):
            os.environ[SWITCH] = flag
            guard = quota.evaluate_worker_quota(data, "codex", warn_percent=20, critical_percent=10)
            self.assertEqual(bool(guard["alternative_workers"]), flag == "1")

    def test_single_refresh_wins_over_older_full_fetch(self):
        service = quota.QuotaService()
        newer = {"status": "ok", "five_hour": {"remaining_percent": 70}}

        def fetch(**kwargs):
            if kwargs:
                return newer
            service.refresh_worker_quota("gemini")
            return {"status": "error"}

        for name in ("fetch_claude_quota", "fetch_codex_quota", "fetch_deepseek_balance", "fetch_colab_usage"):
            self.enterContext(patch.object(quota, name, return_value={}))
        with patch.object(quota, "fetch_gemini_quota", side_effect=fetch):
            result = service.get_quotas(force_refresh=True)
        self.assertEqual(result["gemini"], newer)
        self.assertGreater(service._gemini_last_fetch, 0)
        self.assertEqual(service._gemini_last_fetch, service._worker_last_fetch["gemini"])


class GeminiIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, POLICY_DEFAULTS))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_worker_schema(self):
        for compact in (False, True):
            for enabled in ("0", "1"):
                with self.subTest(compact=compact, enabled=enabled), patch.dict(os.environ, {SWITCH: enabled}):
                    tools = server.build_server(self.root, compact_mode=compact)._tools
                    workers = ["claude", "codex", "deepseek"]
                    if enabled == "1":
                        workers.append("gemini")
                    for name in ("dispatch_task", "worktree_create"):
                        self.assertEqual(tools[name].input_schema["properties"]["worker"]["enum"], workers)
                    props = tools["blind_benchmark"].input_schema["properties"]
                    self.assertEqual(props["judge_worker"]["enum"], workers)
                    self.assertEqual(props["candidates"]["items"]["properties"]["worker"]["enum"], workers)

    def test_deepseek_command_inherits_worker_guard(self):
        mgr = manager.DispatchManager(self.root)

        def run_worker(**kwargs):
            # Wait for post-completion Git work before restoring mocks and removing cwd.
            workers.callback(threading.current_thread().join, 5)
            deepseek_worker._run_command("echo mock", self.root, 10, kwargs["cancel_event"], None)
            return base.WorkerResult(ok=True, output="done")

        with patch.dict(os.environ, {HOST: "local", DISABLED: "codex"}), \
                patch.object(manager, "run_deepseek_task", side_effect=run_worker), \
                patch.object(deepseek_worker.subprocess, "Popen") as popen, \
                ExitStack() as workers:
            proc = popen.return_value.__enter__.return_value
            proc.communicate.return_value = ("done", "")
            proc.returncode = 0
            result = mgr.dispatch_task(worker="deepseek", prompt="review", working_dir=str(self.root))
            self.assertEqual(result["status"], "completed")
            children = [call for call in popen.call_args_list if call.kwargs.get("shell")]
            self.assertEqual(len(children), 1)
            self.assertEqual(children[0].kwargs["env"][DISABLED], "codex,deepseek")
            self.assertEqual(base.build_sanitized_subprocess_env()[DISABLED], "codex")

    def test_host_schema_and_doctor(self):
        for worker in base.ALL_WORKERS:
            with self.subTest(worker=worker), patch.dict(os.environ, {HOST: worker}):
                expected = [name for name in base.ALL_WORKERS if name != worker]
                tools = server.build_server(self.root)._tools
                for name in ("dispatch_task", "worktree_create"):
                    self.assertEqual(tools[name].input_schema["properties"]["worker"]["enum"], expected)
                props = tools["blind_benchmark"].input_schema["properties"]
                self.assertEqual(props["judge_worker"]["enum"], expected)
                self.assertEqual(props["candidates"]["items"]["properties"]["worker"]["enum"], expected)
                checks = {name: Mock(return_value={}) for name in
                          ("check_claude_health", "check_codex_health", "check_deepseek_health", "check_gemini")}
                with patch.multiple(manager, **checks):
                    doctor = manager.DispatchManager(self.root).doctor()
                self.assertEqual(doctor["host_client"], worker)
                self.assertEqual(doctor["enabled_workers"], expected)
                self.assertEqual(doctor["disabled_workers"], [worker])
                self.assertEqual(list(doctor["workers"]), expected)
                check_name = "check_gemini" if worker == "gemini" else f"check_{worker}_health"
                checks[check_name].assert_not_called()
        with patch.dict(os.environ, {HOST: "local", DISABLED: ",".join(base.ALL_WORKERS)}):
            tools = server.build_server(self.root)._tools
            self.assertEqual(tools["dispatch_task"].input_schema["properties"]["worker"]["enum"], [])

    @patch("dispatcher.benchmark.threading.Thread.start")
    def test_host_dispatch_revise_and_benchmark(self, start):
        mgr = manager.DispatchManager(self.root)
        args = dict(prompt="review", working_dir=str(self.root), wait_seconds=0)
        for worker in base.ALL_WORKERS:
            with self.subTest(worker=worker), patch.dict(os.environ, {HOST: worker}):
                error = base.worker_disabled_error(worker)
                self.assertIn("host client", error)
                self.assertEqual(mgr.dispatch_task(worker=worker, **args), {"error": error})
                with patch.object(mgr.store, "get_task", return_value={"worker": worker}):
                    self.assertEqual(mgr.revise_task("existing", "again"), {"error": error})
                other = next(name for name in base.ALL_WORKERS if name != worker)
                run = server.build_server(self.root)._tools["blind_benchmark"].handler
                with self.assertRaisesRegex(ValueError, "host client"):
                    run(dict(args, judge_worker=worker))
                with self.assertRaisesRegex(ValueError, "host client"):
                    run(dict(args, judge_worker=other, candidates=[{"worker": worker}, {"worker": other}]))
        with patch.dict(os.environ, {HOST: "codex"}):
            self.assertEqual(mgr.dispatch_task(role="implementer", **args),
                             {"error": base.worker_disabled_error("codex")})
        start.assert_not_called()

    @patch("dispatcher.benchmark.threading.Thread.start")
    def test_benchmark_gate(self, start):
        tools = server.build_server(self.root)._tools
        run = tools["blind_benchmark"].handler
        args = dict(prompt="review", working_dir=str(self.root), wait_seconds=0, confirm_critical_quota=True)
        candidates = [{"worker": "codex"}, {"worker": "Gemini"}]
        with patch.dict(os.environ, {SWITCH: "0"}):
            for option in (dict(candidates=candidates), dict(judge_worker="Gemini")):
                with self.assertRaisesRegex(ValueError, "gemini worker disabled"):
                    run({**args, **option})
            start.assert_not_called()
        with patch.dict(os.environ, {SWITCH: "1"}):
            view = run(dict(args, candidates=candidates, judge_worker="Gemini"))
            start.assert_called_once()
            self.assertEqual(view["judge"]["worker"], "gemini")
            self.assertEqual(view["candidates"][1]["worker"], "gemini")

    def test_blind_identity(self):
        for name in ("helium-high", "Neon", "carbon", "hydrogen", "agy"):
            clean = benchmark._sanitize_candidate_output(f"Generated by {name}.\n答案")
            self.assertNotIn(name, clean)
            self.assertIn("答案", clean)

    def test_preset_tiers(self):
        for tier, expected in enumerate(((S1, "low"), (S2, "medium"), (S3, "high")), 1):
            self.assertEqual(presets.resolve_tier("gemini", f"S{tier}"), expected)
        self.assertEqual({k: v["worker"] for k, v in presets.BUILTIN_PRESETS.items()},
                         dict(architect="claude", implementer="codex", reviewer="claude", scout="deepseek"))

    def test_monitor_snapshot(self):
        with patch.dict(os.environ, {SWITCH: "1", "GEMINI_MODEL": "custom", "GEMINI_EFFORT": "medium"}), \
                patch.object(quota.QuotaService, "get_cached_quotas", return_value={}):
            tools = server.build_server(self.root, compact_mode=False)._tools
            snap = tools["monitor_snapshot"].handler({}).structured_content
            self.assertTrue(snap["gemini_worker"]["enabled"])
            self.assertEqual(snap["defaults"]["gemini_model"], "custom")
            self.assertEqual(snap["defaults"]["gemini_effort"], "medium")

    def test_monitor_cost_and_logs(self):
        cost = server._summarize_task_cost({
            "worker": "gemini", "usage": json.loads(SUCCESS)["usage"],
            "quota_before": {"five_hour_remaining": 71.5},
            "quota_after": {"five_hour_remaining": 69},
        })
        self.assertEqual((cost["input_tokens"], cost["output_tokens"]), (19501, 33))
        self.assertEqual(cost["five_hour_delta_percent"], 2.5)
        self.assertIsNone(cost["estimated_cny"])
        self.assertIsNone(cost["est_cny"])
        self.assertEqual(server._humanize_log_line("[gemini] done (exit=0, ok=True)"),
                         "Gemini · done (exit=0, ok=True)")
