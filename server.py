#!/usr/bin/env python3
"""Multi-Agent MCP Server: Gemini Orchestrator -> Claude Code CLI + OpenAI Codex CLI + DeepSeek API.

Includes Antigravity MCP App (SEP-1865) sidebar/aux-pane dashboard for real-time 5h/weekly quotas & tasks.
Zero third-party Python dependencies (pure Python 3.10+ stdlib).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

# Ensure package imports work regardless of current working directory
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dispatcher import __version__
from dispatcher.manager import DispatchManager
from dispatcher.mcp_protocol import StdioMCPServer, ToolResult
from dispatcher.quota import QuotaService
from dispatcher.worktree import cleanup_worktree, create_worktree, inspect_worktree_diff


MONITOR_APP_URI = "ui://multi-agent-dispatcher/monitor.html"
DEFAULT_MONITOR_HTML = ROOT_DIR / "ui" / "dist" / "monitor.html"


def _load_monitor_html() -> str:
    custom = os.environ.get("MULTI_AGENT_MONITOR_HTML", "").strip()
    path = Path(custom) if custom else DEFAULT_MONITOR_HTML
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return (
        "<!doctype html><html><body style='font-family:sans-serif;padding:16px'>"
        "<h3>Agent Monitor UI not built yet</h3>"
        f"<p>Expected bundle at: <code>{path}</code></p>"
        "</body></html>"
    )


def _format_quota_summary(snapshot: dict[str, Any]) -> str:
    q = snapshot.get("quotas") or {}
    lines = ["Multi-Agent Quota & Task Snapshot:"]

    gemini = q.get("gemini") or {}
    if gemini.get("status") == "ok":
        fh = (gemini.get("five_hour") or {}).get("remaining_percent")
        wk = (gemini.get("weekly") or {}).get("remaining_percent")
        lines.append(f"- Gemini: 5h remaining {fh}%, weekly remaining {wk}%")
    else:
        lines.append(f"- Gemini: {gemini.get('status')} ({gemini.get('error', '')})")

    codex = q.get("codex") or {}
    if codex.get("status") == "ok":
        fh = (codex.get("five_hour") or {}).get("used_percent")
        wk = (codex.get("weekly") or {}).get("used_percent")
        lines.append(f"- Codex: 5h used {fh}%, weekly used {wk}% (plan={codex.get('plan_type')})")
    else:
        lines.append(f"- Codex: {codex.get('status')} ({codex.get('error', '')})")

    claude = q.get("claude") or {}
    if claude.get("status") == "ok":
        fh = (claude.get("five_hour") or {}).get("used_percent")
        wk = (claude.get("weekly") or {}).get("used_percent")
        lines.append(f"- Claude: 5h used {fh}%, weekly used {wk}% (plan={claude.get('plan_type')})")
    else:
        loc = claude.get("local_usage") or {}
        lines.append(
            f"- Claude: {claude.get('status')} (local 5h={loc.get('five_hour_tokens', 0)} tok, "
            f"7d={loc.get('weekly_tokens', 0)} tok; {claude.get('error') or claude.get('note', '')})"
        )

    ds = q.get("deepseek") or {}
    if ds.get("status") == "ok":
        bals = ds.get("balances") or []
        bal_str = ", ".join(f"{b.get('currency')} {b.get('total_balance')}" for b in bals) or "N/A"
        lines.append(f"- DeepSeek: available={ds.get('is_available')}, balance={bal_str}")
    else:
        lines.append(f"- DeepSeek: {ds.get('status')} ({ds.get('error', '')})")

    tasks = snapshot.get("tasks") or []
    running = sum(1 for t in tasks if t.get("status") == "running")
    lines.append(f"- Tasks: {running} running / {len(tasks)} recent")
    return "\n".join(lines)


def build_server(state_dir: Path | None = None) -> StdioMCPServer:
    resolved_state = state_dir or Path(
        os.environ.get("MULTI_AGENT_STATE_DIR", str(ROOT_DIR / ".state"))
    ).resolve()

    manager = DispatchManager(state_dir=resolved_state)
    quota_service = QuotaService(ttl_seconds=90, min_force_interval=20)
    server = StdioMCPServer(name="multi-agent-dispatcher", version=__version__)

    def _build_snapshot(force_refresh: bool = False) -> dict[str, Any]:
        quotas = quota_service.get_quotas(force_refresh=force_refresh)
        recent = manager.store.list_tasks(limit=25)
        tasks_view = [
            {
                "task_id": t.get("task_id"),
                "worker": t.get("worker"),
                "label": t.get("label"),
                "status": t.get("status"),
                "rounds": t.get("rounds"),
                "model": t.get("model"),
                "reasoning_effort": t.get("reasoning_effort"),
                "sandbox_mode": t.get("sandbox_mode"),
                "elapsed_seconds": t.get("elapsed_seconds"),
                "updated_at": t.get("updated_at"),
                "files_touched": t.get("files_touched") or [],
                "error": t.get("error"),
                "recent_logs": (t.get("logs") or [])[-4:],
            }
            for t in recent
        ]
        return {
            "quotas": quotas,
            "tasks": tasks_view,
            "defaults": {
                "claude_model": os.environ.get("CLAUDE_MODEL") or "(CLI default)",
                "claude_effort": os.environ.get("CLAUDE_EFFORT") or "(CLI default)",
                "codex_model": os.environ.get("CODEX_MODEL") or "(config.toml default)",
                "codex_effort": os.environ.get("CODEX_EFFORT") or "(config.toml default)",
                "deepseek_model": os.environ.get("DEEPSEEK_MODEL") or "deepseek-chat",
                "deepseek_effort": os.environ.get("DEEPSEEK_EFFORT") or "medium",
            },
        }

    # --- MCP App UI Resource ---
    server.register_resource(
        uri=MONITOR_APP_URI,
        name="Multi-Agent Quota & Task Monitor",
        description="Real-time 5h/weekly quota and task dashboard for Codex, Claude, and DeepSeek.",
        mime_type="text/html;profile=mcp-app",
        meta={"ui": {"prefersBorder": False}},
        handler=_load_monitor_html,
    )

    # --- MCP App Entrypoint Tool (appears in Antigravity sidebar & aux pane '+' menu) ---
    server.register_tool(
        name="open_monitor",
        title="Agent Monitor",
        description=(
            "Open the Multi-Agent Quota & Task Monitor UI showing live 5h/weekly quotas "
            "(Codex, Claude), DeepSeek API balance, and real-time dispatched tasks."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "force_refresh": {
                    "type": "boolean",
                    "description": "Bypass cache and refresh quotas immediately (default false).",
                }
            },
        },
        meta={
            "ui": {"resourceUri": MONITOR_APP_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Agent Monitor"},
                    {"type": "global", "title": "Agent Monitor"},
                ]
            },
        },
        handler=lambda args: (
            lambda snap: ToolResult(text=_format_quota_summary(snap), structured_content=snap)
        )(_build_snapshot(force_refresh=bool(args.get("force_refresh", False)))),
    )

    # --- App-only Tools (hidden from Gemini model; zero model token consumption!) ---
    server.register_tool(
        name="monitor_snapshot",
        title="Refresh Agent Monitor Snapshot",
        description="Internal app-only tool to fetch live quota and task status without burning model tokens.",
        input_schema={
            "type": "object",
            "properties": {
                "force_refresh": {"type": "boolean", "description": "Bypass cache when allowed."},
            },
        },
        meta={"ui": {"visibility": ["app"]}},
        handler=lambda args: (
            lambda snap: ToolResult(text="ok", structured_content=snap)
        )(_build_snapshot(force_refresh=bool(args.get("force_refresh", False)))),
    )

    server.register_tool(
        name="monitor_cancel_task",
        title="Cancel Task from Monitor UI",
        description="Internal app-only tool allowing the Monitor UI to cancel a running task.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Running task_id to cancel."},
            },
            "required": ["task_id"],
        },
        meta={"ui": {"visibility": ["app"]}},
        handler=lambda args: (
            lambda res: ToolResult(text="cancelled", structured_content=res)
        )(manager.cancel_task(task_id=args["task_id"])),
    )

    # --- Standard Orchestration Tools ---
    server.register_tool(
        name="agent_doctor",
        description=(
            "Check availability and configuration of Claude Code CLI, OpenAI Codex CLI, "
            "DeepSeek API key, Git, and Python runtime."
        ),
        input_schema={"type": "object", "properties": {}},
        handler=lambda _args: manager.doctor(),
    )

    server.register_tool(
        name="get_quotas",
        description=(
            "Fetch current 5h/weekly quota usage for Codex & Claude plus exact DeepSeek API balance "
            "(uses local cache to avoid rate limits)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "force_refresh": {"type": "boolean", "description": "Bypass cache if cooldown has elapsed."},
            },
        },
        handler=lambda args: quota_service.get_quotas(force_refresh=bool(args.get("force_refresh", False))),
    )

    server.register_tool(
        name="worktree_create",
        description=(
            "Create an isolated git worktree and branch (agent/<worker>/<task_slug>) "
            "so parallel agents never cause merge conflicts in the same directory."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Absolute path to the git repository."},
                "worker": {"type": "string", "enum": ["claude", "codex", "deepseek"], "description": "Worker owning this worktree."},
                "task_slug": {"type": "string", "description": "Short ASCII slug for the task (e.g. 'core-auth', 'crud-api')."},
                "base_branch": {"type": "string", "description": "Optional base branch/commit ref (default HEAD)."},
            },
            "required": ["repo_path", "worker", "task_slug"],
        },
        handler=lambda args: create_worktree(
            repo_path=args["repo_path"],
            worker=args["worker"],
            task_slug=args["task_slug"],
            base_branch=args.get("base_branch"),
        ),
    )

    server.register_tool(
        name="worktree_diff",
        description="Inspect git status, changed files, and unified diff in a worker's git worktree for orchestrator review.",
        input_schema={
            "type": "object",
            "properties": {
                "worktree_path": {"type": "string", "description": "Absolute path to the worker worktree."},
                "base_ref": {"type": "string", "description": "Optional base commit/branch to diff against."},
                "max_diff_chars": {"type": "integer", "description": "Max diff characters to return (default 16000)."},
            },
            "required": ["worktree_path"],
        },
        handler=lambda args: inspect_worktree_diff(
            worktree_path=args["worktree_path"],
            base_ref=args.get("base_ref"),
            max_diff_chars=int(args.get("max_diff_chars") or 16000),
        ),
    )

    server.register_tool(
        name="worktree_cleanup",
        description="Remove a worker git worktree after review/merge (optionally delete its agent/* branch).",
        input_schema={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Absolute path to the main git repository."},
                "worktree_path": {"type": "string", "description": "Absolute path to the worktree to remove."},
                "delete_branch": {"type": "boolean", "description": "Also delete the agent/* branch (default false)."},
                "force": {"type": "boolean", "description": "Force removal even with uncommitted changes (default false)."},
            },
            "required": ["repo_path", "worktree_path"],
        },
        handler=lambda args: cleanup_worktree(
            repo_path=args["repo_path"],
            worktree_path=args["worktree_path"],
            delete_branch=bool(args.get("delete_branch", False)),
            force=bool(args.get("force", False)),
        ),
    )

    server.register_tool(
        name="dispatch_task",
        description=(
            "Dispatch a coding, debugging, testing, or review prompt directly to 'claude', 'codex', or 'deepseek'. "
            "Set wait_seconds=0 to fan out multiple workers in parallel immediately, then poll with check_task."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "worker": {
                    "type": "string",
                    "enum": ["claude", "codex", "deepseek"],
                    "description": "Target worker agent.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Complete task prompt (include contract path, directory boundaries, and acceptance checks).",
                },
                "working_dir": {
                    "type": "string",
                    "description": "Absolute path to the directory/worktree where the worker executes.",
                },
                "sandbox_mode": {
                    "type": "string",
                    "enum": ["read-only", "workspace-write", "full-access"],
                    "description": "Execution permission level (default 'workspace-write'). Use 'read-only' for review tasks.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model override (e.g. Claude 'opus'/'sonnet'/'fable', Codex model name, DeepSeek 'deepseek-chat'/'deepseek-reasoner').",
                },
                "reasoning_effort": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh", "max"],
                    "description": (
                        "Optional reasoning effort override. Claude maps to --effort; Codex maps to "
                        "-c model_reasoning_effort (max->xhigh); DeepSeek switches to deepseek-reasoner for high/xhigh/max when model is omitted."
                    ),
                },
                "task_label": {
                    "type": "string",
                    "description": "Optional short human-readable task name.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "description": "Seconds to wait before returning asynchronously (0 for immediate parallel dispatch; default 25, max 120).",
                },
                "timeout_seconds": {
                    "type": "integer",
                    "description": "Hard worker timeout in seconds (default 900).",
                },
            },
            "required": ["worker", "prompt", "working_dir"],
        },
        handler=lambda args: manager.dispatch_task(
            worker=args["worker"],
            prompt=args["prompt"],
            working_dir=args["working_dir"],
            sandbox_mode=args.get("sandbox_mode") or "workspace-write",
            model=args.get("model"),
            reasoning_effort=args.get("reasoning_effort"),
            task_label=args.get("task_label"),
            wait_seconds=int(args["wait_seconds"]) if "wait_seconds" in args else 25,
            timeout_seconds=int(args.get("timeout_seconds") or 900),
        ),
    )

    server.register_tool(
        name="revise_task",
        description=(
            "Same-thread revision: resume a completed/failed task's original worker session "
            "(Claude --resume / Codex exec resume / DeepSeek saved history) with review feedback."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Existing task_id returned by dispatch_task."},
                "feedback": {"type": "string", "description": "Review comments, failing test output, or revision instructions."},
                "wait_seconds": {"type": "integer", "description": "Seconds to wait before returning asynchronously (default 25, max 120)."},
                "sandbox_mode": {
                    "type": "string",
                    "enum": ["read-only", "workspace-write", "full-access"],
                    "description": "Optional sandbox override for this revision round.",
                },
                "model": {"type": "string", "description": "Optional model override for this revision round."},
                "reasoning_effort": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh", "max"],
                    "description": "Optional reasoning effort override for this revision round.",
                },
            },
            "required": ["task_id", "feedback"],
        },
        handler=lambda args: manager.revise_task(
            task_id=args["task_id"],
            feedback=args["feedback"],
            wait_seconds=int(args["wait_seconds"]) if "wait_seconds" in args else 25,
            sandbox_mode=args.get("sandbox_mode"),
            model=args.get("model"),
            reasoning_effort=args.get("reasoning_effort"),
        ),
    )

    server.register_tool(
        name="check_task",
        description=(
            "Check status, recent logs, output, and touched files of a specific task_id "
            "(optionally waiting up to wait_seconds), or list recent tasks when task_id is omitted."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID to inspect (omit to list recent tasks)."},
                "wait_seconds": {"type": "integer", "description": "Optional seconds to wait for task completion (default 0, max 120)."},
                "limit": {"type": "integer", "description": "Max recent tasks to return when task_id is omitted (default 20)."},
            },
        },
        handler=lambda args: manager.check_task(
            task_id=args.get("task_id"),
            wait_seconds=int(args.get("wait_seconds") or 0),
            limit=int(args.get("limit") or 20),
        ),
    )

    server.register_tool(
        name="cancel_task",
        description="Cancel a currently running worker task and terminate its subprocess.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Running task_id to cancel."},
            },
            "required": ["task_id"],
        },
        handler=lambda args: manager.cancel_task(task_id=args["task_id"]),
    )

    return server


if __name__ == "__main__":
    build_server().run_stdio()
