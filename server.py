#!/usr/bin/env python3
"""Multi-Agent MCP Server: Gemini Orchestrator -> Claude Code CLI + OpenAI Codex CLI + DeepSeek API.

Includes Antigravity MCP App (SEP-1865) sidebar/aux-pane dashboard for real-time 5h/weekly quotas & tasks.
Zero third-party Python dependencies (pure Python 3.10+ stdlib).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

# Ensure package imports work regardless of current working directory
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dispatcher import __version__
from dispatcher.benchmark import BenchmarkManager
from dispatcher.credentials import _redact_credentials, redact_log_lines
from dispatcher.i18n import get_locale, get_report_locale
from dispatcher.manager import MAX_CONTEXT_FILES, DispatchManager, _format_iso_ts, clamp_limit, clamp_max_output_chars
from dispatcher.mcp_protocol import StdioMCPServer, ToolResult
from dispatcher.quota import QuotaService, _default_worker_effort, resolve_worker_default_model
from dispatcher.report_parse import parse_ac_gate, parse_report
from dispatcher.usage import normalize_usage
from dispatcher.workers.base import enabled_workers, is_worker_enabled
from dispatcher.worktree import create_worktree, inspect_worktree_diff


MONITOR_APP_URI = "ui://multi-agent-dispatcher/monitor.html"
DEFAULT_MONITOR_HTML = ROOT_DIR / "ui" / "dist" / "monitor.html"
REVIEW_APP_URI = "ui://multi-agent-dispatcher/review.html"
DEFAULT_REVIEW_HTML = ROOT_DIR / "ui" / "dist" / "review.html"
REVIEW_MAX_TASKS = 20
REVIEW_DECISIONS = {"approve": "Approve", "reject": "Reject", "discuss": "Discuss", "hold": "Hold"}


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


def _load_review_html() -> str:
    if DEFAULT_REVIEW_HTML.is_file():
        return DEFAULT_REVIEW_HTML.read_text(encoding="utf-8")
    return "<!doctype html><html><body><p>Review UI not built yet. Run: npm --prefix ui run build</p></body></html>"


def _one_line(value: Any, max_chars: int) -> str:
    """Redact, collapse whitespace and truncate a free-text value for compact display."""
    text = " ".join(_redact_credentials(str(value or "")).split())
    return text if len(text) <= max_chars else text[: max_chars - 1] + "…"


def _review_item(task: dict[str, Any]) -> dict[str, Any] | None:
    """Describe a task that needs human attention, or return None when it does not."""
    status = str(task.get("status") or "")
    if _ack_fields(task)["acked"]:
        return None
    output = task.get("output")
    safe_output = _redact_credentials(output) if isinstance(output, str) else ""
    report = parse_report(safe_output) or {}
    flagged = bool(report.get("pending")) or any(mark in (report.get("status") or "") for mark in ("⚠", "❌"))
    blocked = status == "running" and _derive_runtime_state(task)["runtime_state"] == "blocked"
    if status == "cancelled":
        if not (flagged or task.get("files_touched")):
            return None
    elif status not in ("completed", "failed", "interrupted") and not blocked:
        return None
    if blocked:
        logs = redact_log_lines(task.get("logs") or [])
        preview = next((line for line in map(_humanize_log_line, reversed(logs[-3:])) if line), "")
    else:
        preview = task.get("error") or report.get("conclusion") or _make_output_preview(safe_output)
    title = _one_line(task.get("label") or task.get("task_id"), 120)
    return {
        "task_id": task.get("task_id"),
        "task_label": title,
        "title": title,
        "worker": task.get("worker"),
        "status": "blocked" if blocked else status,
        "round": task.get("rounds", 1),
        "preview": _one_line(preview, 200),
        "needs_decision": blocked or flagged or status != "completed",
        "acked": False,
    }


def _humanize_log_line(line: str) -> str:
    """Convert raw worker stdout/stderr JSON lines into concise, human-readable status text."""
    s = (line or "").strip()
    if not s:
        return ""

    if s.startswith("[out]"):
        raw = s[5:].strip()
        if raw.startswith("{"):
            parsed: dict[str, Any] | None = None
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    parsed = obj
            except json.JSONDecodeError:
                parsed = None

            if parsed is not None:
                ev_type = parsed.get("type")
                if ev_type == "thread.started":
                    return "Session started"
                if ev_type == "turn.started":
                    return "Thinking & executing"
                if ev_type == "turn.completed":
                    u = parsed.get("usage") or {}
                    in_tok = u.get("input_tokens")
                    out_tok = u.get("output_tokens")
                    parts = []
                    if in_tok is not None:
                        parts.append(f"Input {int(in_tok):,}")
                    if out_tok is not None:
                        parts.append(f"Output {int(out_tok):,}")
                    return f"Turn completed ({' · '.join(parts)} tok)" if parts else "Turn completed"
                if ev_type in ("item.completed", "item.started"):
                    item = parsed.get("item") or {}
                    itype = item.get("type")
                    if itype == "agent_message" and item.get("text"):
                        txt = " ".join(str(item["text"]).split())
                        return f"💬 {txt[:160]}"
                    if itype == "command_execution" and item.get("command"):
                        cmd = " ".join(str(item["command"]).split())
                        return f"⚙️ Running command: {cmd[:140]}"
                    if itype == "reasoning":
                        return "💭 Reasoning..."
                    if itype == "file_change":
                        return "📝 Editing file"
                if "duration_api_ms" in parsed or "total_cost_usd" in parsed:
                    parts = []
                    if parsed.get("duration_api_ms") is not None:
                        parts.append(f"API {round(float(parsed['duration_api_ms']) / 1000, 1)}s")
                    u = parsed.get("usage") or {}
                    if u.get("output_tokens") is not None:
                        parts.append(f"Output {int(u['output_tokens']):,} tok")
                    if parsed.get("total_cost_usd") is not None:
                        parts.append(f"${float(parsed['total_cost_usd']):.2f}")
                    return f"Completed ({' · '.join(parts)})" if parts else "Completed"

            # Fallback regex extraction for truncated JSON log lines
            m_text = re.search(r'"type"\s*:\s*"agent_message".*?"text"\s*:\s*"((?:[^"\\]|\\.)*)', raw)
            if m_text:
                try:
                    txt = json.loads(f'"{m_text.group(1)}"')
                except json.JSONDecodeError:
                    txt = m_text.group(1)
                return f"💬 {' '.join(txt.split())[:160]}"
            m_cmd = re.search(r'"type"\s*:\s*"command_execution".*?"command"\s*:\s*"((?:[^"\\]|\\.)*)', raw)
            if m_cmd:
                try:
                    cmd = json.loads(f'"{m_cmd.group(1)}"')
                except json.JSONDecodeError:
                    cmd = m_cmd.group(1)
                return f"⚙️ Running command: {' '.join(cmd.split())[:140]}"
            if '"duration_api_ms"' in raw or '"total_cost_usd"' in raw:
                parts = []
                m_ms = re.search(r'"duration_api_ms"\s*:\s*(\d+)', raw)
                if m_ms:
                    parts.append(f"API {round(int(m_ms.group(1)) / 1000, 1)}s")
                m_out = re.search(r'"output_tokens"\s*:\s*(\d+)', raw)
                if m_out:
                    parts.append(f"Output {int(m_out.group(1)):,} tok")
                m_cost = re.search(r'"total_cost_usd"\s*:\s*([0-9.]+)', raw)
                if m_cost:
                    parts.append(f"${float(m_cost.group(1)):.2f}")
                return f"Completed ({' · '.join(parts)})" if parts else "Completed"
            if '"turn.completed"' in raw:
                return "Turn completed"

    if s.startswith("[gemini]"):
        summary = s[8:].strip()
        return f"Gemini · {summary[:160]}"
    if s.startswith("[err]"):
        return f"⚠️ {s[5:].strip()[:160]}"
    if s.startswith("[quota]"):
        return f"⚡ Quota protection: {s[7:].strip()[:180]}"
    return s[:180]


# DeepSeek bills cache-hit prompt tokens at a quarter of the cache-miss price.
DEEPSEEK_CACHE_HIT_RATE_RATIO = 0.25


def _summarize_task_cost(t: dict[str, Any]) -> dict[str, Any]:
    """Compute a clean per-task cost & token review summary for the Monitor UI."""
    usage = t.get("usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    worker = str(t.get("worker") or "")
    norm = normalize_usage(usage, worker)
    # total_in: Claude = input + cache read + cache write; Codex/DeepSeek/Gemini already include cached tokens.
    total_in = norm["input_total"]
    out_tok = norm["output"]
    cache_read = norm["input_cached"]
    cache_write = norm["input_cache_write"]
    thinking = norm["reasoning"]
    cache_hit_pct = round((cache_read / total_in) * 100.0, 1) if total_in > 0 and cache_read > 0 else None

    cost_usd = norm["cost_usd"]
    est_cny: float | None = None
    if worker == "deepseek" and (total_in > 0 or out_tok > 0):
        # Approximate DeepSeek official CNY pricing per 1M tokens: chat miss 2 / hit 0.5 / out 8,
        # reasoner miss 4 / hit 1 / out 16. Cache-hit tokens (a subset of prompt_tokens) get the discounted rate;
        # reasoning tokens are already inside completion_tokens, so they are not charged twice.
        model_name = str(t.get("model") or "").lower()
        effort = str(t.get("reasoning_effort") or "").lower()
        is_reasoner = "reasoner" in model_name or (not model_name and effort in ("high", "xhigh", "max"))
        miss_rate = 4.0 if is_reasoner else 2.0
        hit_rate = miss_rate * DEEPSEEK_CACHE_HIT_RATE_RATIO
        out_rate = 16.0 if is_reasoner else 8.0
        cached = min(cache_read, total_in)
        est_cny = round(((total_in - cached) * miss_rate + cached * hit_rate + out_tok * out_rate) / 1_000_000.0, 4)

    q_before = t.get("quota_before") if isinstance(t.get("quota_before"), dict) else None
    q_after = t.get("quota_after") if isinstance(t.get("quota_after"), dict) else None
    five_hour_delta: float | None = None
    if (
        q_before
        and q_after
        and isinstance(q_before.get("five_hour_remaining"), (int, float))
        and isinstance(q_after.get("five_hour_remaining"), (int, float))
    ):
        diff = round(float(q_before["five_hour_remaining"]) - float(q_after["five_hour_remaining"]), 1)
        if diff >= 0:
            five_hour_delta = diff

    return {
        "input_tokens": total_in,
        "output_tokens": out_tok,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "cache_hit_percent": cache_hit_pct,
        "thinking_tokens": thinking,
        "turns_or_steps": norm["steps"],
        "cost_usd": round(cost_usd, 4) if cost_usd is not None else None,
        "estimated_cny": est_cny,
        "est_cny": est_cny,  # explicit "estimate" alias (cache-hit discounted DeepSeek price)
        "usage_partial": bool(t.get("usage_partial")),
        "usage_missing": bool(t.get("usage_missing")),
        "five_hour_delta_percent": five_hour_delta,
    }


def _make_output_preview(output: str | None, max_chars: int = 200) -> str:
    if not output:
        return ""
    for raw_line in output.splitlines():
        cleaned = raw_line.strip().lstrip("#*-•> ").strip()
        if cleaned:
            if len(cleaned) > max_chars:
                return cleaned[: max_chars - 1] + "…"
            return cleaned
    compact = " ".join(output.split())
    return (compact[: max_chars - 1] + "…") if len(compact) > max_chars else compact


def _ack_fields(task: dict[str, Any]) -> dict[str, Any]:
    current = task.get("rounds", 1)
    bound = task.get("acked_round")
    if type(bound) is not int or bound < 1:
        bound = None
    return {
        "acked": type(current) is int and bound == current,
        "acked_round": bound,
        "ack_note": task.get("ack_note") if bound else None,
    }


def _audit_fields(t: dict[str, Any]) -> dict[str, Any]:
    """Acceptance-citation gate (finished rounds only) and read-only audit for the Monitor."""
    gate = None if t.get("status") == "running" else parse_ac_gate(t.get("output"), t.get("acceptance"))
    return {"ac_gate": gate, "read_only_audit": t.get("read_only_audit") or None}


_WAIT_PATTERN = re.compile(
    r"(?:waiting for|awaiting|requires?) (?:user |manual )?(?:input|approval|permission|confirmation)|"
    r"(?:approval|permission|confirmation) (?:required|needed|pending|requested)|"
    r"do you want to (?:allow|proceed|continue)|press enter|\[y/n\]|\(y/n\)|\byes/no\b|"
    r"rate[ _-]?limit(?:ed|\b|_exceeded)|too many requests|"
    r"quota[ _-]?(?:exceeded|exhausted|limit|reset)|retry (?:after|in) \d+",
    re.I,
)


def _derive_runtime_state(task: dict[str, Any], now_ts: float | None = None) -> dict[str, Any]:
    """Infer display hints only. Cumulative usage can overstate current occupancy."""
    state = stall = estimate = None
    if task.get("status") == "running":
        now = time.time() if now_ts is None else now_ts
        updated = task.get("updated_at")
        stall = max(0, int(now - updated)) if isinstance(updated, (int, float)) else 0
        tail = (task.get("logs") or [])[-3:]
        if any(_WAIT_PATTERN.search(str(line)) for line in tail):
            state = "blocked"
        else:
            state = "idle" if stall >= 180 else "working"

    usage = task.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    tokens = usage.get("last_input_tokens", task.get("last_input_tokens"))
    if type(tokens) in (int, float) and tokens > 0:
        window = {"deepseek": 128_000}.get(task.get("worker"), 200_000)
        estimate = {"tokens": int(tokens), "window_tokens": window,
                    "percent": round(100 * tokens / window, 2), "estimated": True}
    return {"runtime_state": state, "stall_seconds": stall, "context_estimate": estimate}


def _build_task_detail(t: dict[str, Any]) -> dict[str, Any]:
    raw_logs = redact_log_lines(t.get("logs") or [])
    worker = str(t.get("worker") or "")
    resolved_model = t.get("model") or resolve_worker_default_model(worker, t.get("reasoning_effort"))
    return {
        "task_id": t.get("task_id"),
        "worker": worker,
        "label": t.get("label"),
        "status": t.get("status"),
        **_ack_fields(t),
        "rounds": t.get("rounds", 1),
        "model": resolved_model,
        "requested_model": t.get("requested_model"),
        "reasoning_effort": t.get("reasoning_effort"),
        "requested_effort": t.get("requested_effort"),
        "sandbox_mode": t.get("sandbox_mode"),
        "working_dir": t.get("working_dir"),
        "base_commit": t.get("base_commit"),
        "acceptance": t.get("acceptance") or [],
        "depends_on": t.get("depends_on") or [],
        **_derive_runtime_state(t),
        **_audit_fields(t),
        "session_id": t.get("session_id"),
        "elapsed_seconds": t.get("elapsed_seconds"),
        "created_at": t.get("created_at"),
        "updated_at": t.get("updated_at"),
        "prompt": _redact_credentials(t.get("prompt") or ""),
        "last_feedback": _redact_credentials(t.get("last_feedback") or ""),
        "output": t.get("output") or "",
        "error": t.get("error"),
        "usage": t.get("usage") or {},
        "usage_by_round": t.get("usage_by_round") or [],
        "elapsed_by_round": t.get("elapsed_by_round") or [],
        "usage_partial": bool(t.get("usage_partial")),
        "usage_missing": bool(t.get("usage_missing")),
        "cost_summary": _summarize_task_cost(t),
        "quota_guard": t.get("quota_guard"),
        "quota_before": t.get("quota_before"),
        "quota_after": t.get("quota_after"),
        "files_touched": t.get("files_touched") or [],
        "git_status": t.get("git_status") or [],
        "formatted_logs": [_humanize_log_line(x) for x in raw_logs],
        "raw_logs": raw_logs,
    }


MONITOR_LOG_LINE_MAX_CHARS = 200
OPEN_MONITOR_TEXT_MAX_CHARS = 1500


def _slim_open_monitor_result(snap: dict[str, Any]) -> ToolResult:
    """Model-visible open_monitor payload: tiny text + an empty snapshot shell.

    The full snapshot (tasks, logs, leaderboard...) is served to the UI by the app-only ``monitor_snapshot`` tool;
    the shell has no ``quotas.updated_at`` so the UI immediately fetches it instead of waiting.
    """
    text = _format_quota_summary(snap)
    if len(text) > OPEN_MONITOR_TEXT_MAX_CHARS:
        text = text[: OPEN_MONITOR_TEXT_MAX_CHARS - 3].rstrip() + "..."
    shell: dict[str, Any] = {"quotas": {}, "tasks": [], "benchmarks": [], "leaderboard": {}, "defaults": {}}
    if snap.get("preferred_view_mode"):
        shell["preferred_view_mode"] = snap["preferred_view_mode"]
    return ToolResult(text=text, structured_content=shell)


def _format_used_percent(window: dict[str, Any] | None) -> str:
    used = (window or {}).get("used_percent")
    return "n/a" if used is None else f"{used}%"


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
        fh = _format_used_percent(codex.get("five_hour"))
        wk = _format_used_percent(codex.get("weekly"))
        lines.append(f"- Codex: 5h used {fh}, weekly used {wk} (plan={codex.get('plan_type')})")
    else:
        lines.append(f"- Codex: {codex.get('status')} ({codex.get('error', '')})")

    claude = q.get("claude") or {}
    if claude.get("status") == "ok":
        fh = _format_used_percent(claude.get("five_hour"))
        wk = _format_used_percent(claude.get("weekly"))
        lines.append(f"- Claude: 5h used {fh}, weekly used {wk} (plan={claude.get('plan_type')})")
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

    colab = q.get("colab") or {}
    if colab.get("status") == "ok":
        warn = " [WARNING: burning CU]" if colab.get("burning") else ""
        lines.append(
            f"- Colab: balance={colab.get('balance'):.2f} CU, rate={colab.get('usage_rate_per_hr'):.2f}/hr, "
            f"active={colab.get('active_assignments')}{warn}"
        )
    elif colab.get("status") == "error":
        lines.append(f"- Colab: error ({str(colab.get('error', ''))[:120]})")

    tasks = snapshot.get("tasks") or []
    running = sum(1 for t in tasks if t.get("status") == "running")
    lines.append(f"- Tasks: {running} running / {len(tasks)} recent")
    return "\n".join(lines)


def _is_compact_mode_enabled(explicit: bool | None = None) -> bool:
    if explicit is not None:
        return bool(explicit)
    raw = os.environ.get("MULTI_AGENT_COMPACT_MODE") or os.environ.get("MCP_COMPACT_MODE") or ""
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _require_args(args: dict[str, Any], tool_name: str, *required_keys: str) -> None:
    missing = [k for k in required_keys if k not in args or args[k] is None or (isinstance(args[k], str) and not args[k].strip())]
    if tool_name == "dispatch_task" and not any(
        isinstance(args.get(key), str) and args[key].strip() for key in ("worker", "role")
    ):
        missing.append("worker or role")
    if missing:
        raise ValueError(
            f"{tool_name} missing required parameter(s): {', '.join(missing)}. "
            f"Required: {', '.join(required_keys)}."
        )


def _strict_bool_arg(args: dict[str, Any], tool_name: str, key: str, default: bool = False) -> bool:
    """Strictly parse a boolean flag: only real JSON ``true`` / ``false`` are accepted.

    ``bool("false")`` is True in Python, so string/number values (e.g. ``"false"``, ``"0"``, ``1``) are
    rejected with an explicit ValueError instead of silently inverting the flag's meaning. A missing or
    ``null`` value yields ``default``.
    """
    value = args.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value is True
    raise ValueError(
        f"{tool_name} parameter '{key}' must be a JSON boolean (true/false), got {type(value).__name__}: {value!r}."
    )


def _compact_schema_node(node: Any) -> Any:
    """Recursively shrink verbose JSON Schema descriptions for small-context local LLMs."""
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for k, v in node.items():
        if k == "description" and isinstance(v, str):
            short = v.split(".")[0].split("(")[0].strip()
            if len(short) > 64:
                short = short[:61].rstrip() + "..."
            if short:
                out[k] = short
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _compact_schema_node(pv) for pk, pv in v.items()}
        elif k == "items" and isinstance(v, dict):
            out[k] = _compact_schema_node(v)
        else:
            out[k] = v
    return out


def build_server(state_dir: Path | None = None, compact_mode: bool | None = None) -> StdioMCPServer:
    resolved_state = state_dir or Path(
        os.environ.get("MULTI_AGENT_STATE_DIR", str(ROOT_DIR / ".state"))
    ).resolve()
    is_compact = _is_compact_mode_enabled(compact_mode)
    worker_names = list(enabled_workers())
    worker_list = ", ".join(map(repr, worker_names)) or "(none enabled)"
    default_dispatch_wait = 0 if is_compact else 25
    max_wait_cap = 85 if is_compact else 180
    default_output_chars = 1200
    default_diff_chars = 3500 if is_compact else 6000

    def _clamp_wait(raw: Any, default: int) -> int:
        val = int(raw) if raw is not None else default
        return max(0, min(val, max_wait_cap))

    quota_service = QuotaService(ttl_seconds=90, min_force_interval=20)
    manager = DispatchManager(state_dir=resolved_state, quota_service=quota_service)
    benchmark_manager = BenchmarkManager(state_dir=resolved_state, dispatch_manager=manager)
    server = StdioMCPServer(name="multi-agent-dispatcher", version=__version__)

    def _register_std_tool(
        name: str,
        description: str,
        input_schema: dict[str, Any],
        handler: Any,
        compact_description: str | None = None,
    ) -> None:
        desc = compact_description if (is_compact and compact_description) else description
        schema = _compact_schema_node(input_schema) if is_compact else input_schema
        server.register_tool(name=name, description=desc, input_schema=schema, handler=handler)

    def _visible_tasks(all_benchmarks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Recent tasks without blind-benchmark children."""
        benchmark_task_ids: set[str] = set()
        for b in all_benchmarks:
            for cand in b.get("candidates") or []:
                tid = cand.get("task_id")
                if isinstance(tid, str) and tid:
                    benchmark_task_ids.add(tid)
            judge = b.get("judge")
            if isinstance(judge, dict):
                jtid = judge.get("task_id")
                if isinstance(jtid, str) and jtid:
                    benchmark_task_ids.add(jtid)

        def _is_benchmark_subtask(t: dict[str, Any]) -> bool:
            if t.get("benchmark_id"):
                return True
            # Older children only have a parent reference or a label marker.
            tid = t.get("task_id")
            if isinstance(tid, str) and tid in benchmark_task_ids:
                return True
            if "benchmark_id" in t:
                return False
            label = str(t.get("label") or "")
            return "[盲测候选" in label or "[盲测评委]" in label

        return [t for t in manager.store.list_tasks(limit=100) if not _is_benchmark_subtask(t)]

    def _build_snapshot(
        force_refresh: bool = False,
        fast_cached: bool = False,
        preferred_view_mode: str | None = None,
    ) -> dict[str, Any]:
        if fast_cached and not force_refresh:
            cached = quota_service.get_cached_quotas()
            if cached is not None:
                if float(cached.get("cache_age_seconds") or 0) >= quota_service.ttl_seconds:
                    quota_service.trigger_background_refresh()
                quotas = cached
            else:
                quota_service.trigger_background_refresh()
                quotas = {"updated_at": None, "cached": True, "cache_age_seconds": 0.0}
        else:
            quotas = quota_service.get_quotas(force_refresh=force_refresh)
        all_benchmarks = benchmark_manager.store.list_recent(limit=1000)
        recent = _visible_tasks(all_benchmarks)[:25]
        tasks_view = []
        for t in recent:
            raw_logs = redact_log_lines(t.get("logs") or [])
            output = t.get("output")
            # Redact before either display path truncates a credential.
            safe_output = _redact_credentials(output) if isinstance(output, str) else ""
            out_preview = _make_output_preview(safe_output)
            report = parse_report(safe_output)
            report_conform = report.pop("conform") if report else False
            formatted_tail = [_humanize_log_line(x) for x in raw_logs[-4:]]
            last_activity = ""
            for item in reversed(formatted_tail):
                if item:
                    last_activity = item
                    break
            tasks_view.append(
                {
                    "task_id": t.get("task_id"),
                    "worker": t.get("worker"),
                    "role": t.get("role"),
                    "created_at": t.get("created_at"),
                    "created_at_iso": _format_iso_ts(t.get("created_at")),
                    "label": t.get("label"),
                    "status": t.get("status"),
                    **_ack_fields(t),
                    "rounds": t.get("rounds", 1),
                    "model": t.get("model") or resolve_worker_default_model(str(t.get("worker") or ""), t.get("reasoning_effort")),
                    "reasoning_effort": t.get("reasoning_effort"),
                    "sandbox_mode": t.get("sandbox_mode"),
                    "elapsed_seconds": t.get("elapsed_seconds"),
                    "updated_at": t.get("updated_at"),
                    "files_touched": t.get("files_touched") or [],
                    **_derive_runtime_state(t),
                    **_audit_fields(t),
                    "error": t.get("error"),
                    "quota_guard": t.get("quota_guard"),
                    "cost_summary": _summarize_task_cost(t),
                    "has_output": bool(safe_output.strip()),
                    "report": report,
                    "report_conform": report_conform,
                    "output_preview": out_preview,
                    "activity_preview": last_activity,
                    "recent_logs": [str(x)[:MONITOR_LOG_LINE_MAX_CHARS] for x in raw_logs[-4:]],
                }
            )
        recent_benchmarks = [
            BenchmarkManager.format_summary(b)
            for b in all_benchmarks[:12]
        ]
        snap: dict[str, Any] = {
            "locale": get_locale(),
            "report_locale": get_report_locale(),
            "quotas": quotas,
            "tasks": tasks_view,
            "benchmarks": recent_benchmarks,
            "leaderboard": benchmark_manager.get_leaderboard(),
            "gemini_worker": {"enabled": is_worker_enabled("gemini")},
            "defaults": {
                "gemini_model": resolve_worker_default_model("gemini"),
                "gemini_high_model": resolve_worker_default_model("gemini", "high"),
                "gemini_effort": _default_worker_effort("gemini"),
                "claude_model": os.environ.get("CLAUDE_MODEL") or "(CLI default)",
                "claude_effort": os.environ.get("CLAUDE_EFFORT") or "(CLI default)",
                "codex_model": os.environ.get("CODEX_MODEL") or "(config.toml default)",
                "codex_effort": os.environ.get("CODEX_EFFORT") or "(config.toml default)",
                "deepseek_model": os.environ.get("DEEPSEEK_MODEL") or "deepseek-chat",
                "deepseek_effort": os.environ.get("DEEPSEEK_EFFORT") or "medium",
            },
        }
        if preferred_view_mode in ("compact", "full", "auto"):
            snap["preferred_view_mode"] = preferred_view_mode
        return snap

    def _monitor_task_id(args: dict[str, Any], *optional: str) -> str:
        task_id = args.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("A non-empty string task_id is required.")
        if args.keys() - {"task_id", *optional}:
            raise ValueError("Unexpected monitor task argument.")
        return task_id

    ack_schema = {
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "round": {"type": "integer", "minimum": 1},
            "acked": {"type": "boolean", "default": True},
            "note": {"type": "string", "default": ""},
        },
        "required": ["task_id", "round"],
        "additionalProperties": False,
    }

    def _handle_ack_task(args: dict[str, Any]) -> ToolResult:
        try:
            task_id = _monitor_task_id(args, "round", "acked", "note")
            task = manager.ack_task(task_id, args.get("round"), args.get("acked", True), args.get("note", ""))
        except ValueError as exc:
            return ToolResult(text=str(exc), is_error=True)
        return ToolResult(text="ok", structured_content={"task_id": task_id, **_ack_fields(task)})

    _register_std_tool(
        name="ack_task",
        description="Call only after the user explicitly approves or accepts the work. Use the current round. Set acked=false to revoke acceptance.",
        input_schema=ack_schema,
        handler=_handle_ack_task,
    )

    if not is_compact:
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
                "Open the Multi-Agent Quota & Task Monitor UI showing live 5h/weekly quotas (Gemini, Codex, Claude), "
                "DeepSeek balance, and real-time dispatched tasks. Pass view_mode='compact' when auto-opening in the side pane; "
                "omitting view_mode defaults to 'auto' (full dashboard on the global Plugins page, compact in a narrow side pane)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "force_refresh": {
                        "type": "boolean",
                        "description": "Bypass cache and refresh quotas synchronously (default false for instant open).",
                    },
                    "view_mode": {
                        "type": "string",
                        "enum": ["compact", "full", "auto"],
                        "description": "Initial UI layout mode (default 'auto': full on global Plugins page, compact in narrow side pane; pass 'compact' to force minimal HUD in side pane).",
                    },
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
                _slim_open_monitor_result
            )(
                _build_snapshot(
                    force_refresh=_strict_bool_arg(args, "open_monitor", "force_refresh"),
                    fast_cached=not _strict_bool_arg(args, "open_monitor", "force_refresh"),
                    preferred_view_mode=str(args.get("view_mode") or "auto").strip().lower(),
                )
            ),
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
            )(
                _build_snapshot(
                    force_refresh=_strict_bool_arg(args, "monitor_snapshot", "force_refresh"),
                    fast_cached=not _strict_bool_arg(args, "monitor_snapshot", "force_refresh"),
                )
            ),
        )

        server.register_tool(
            name="monitor_task_detail",
            title="Inspect Task Detail",
            description="Internal app-only tool to fetch full output, prompt, usage, files, and readable logs for a task.",
            input_schema={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string", "description": "Task ID to inspect."},
                },
                "required": ["task_id"],
            },
            meta={"ui": {"visibility": ["app"]}},
            handler=lambda args: (
                (lambda t: ToolResult(text="ok", structured_content=_build_task_detail(t)) if t else ToolResult(text=f"Task not found: {args['task_id']}", is_error=True))(
                    manager.store.get_task(args["task_id"])
                )
            ),
        )

        def _monitor_task_diff(args: dict[str, Any]) -> ToolResult:
            task_id = _monitor_task_id(args)
            task = manager.store.get_task(task_id)
            if not task:
                return ToolResult(text="Task not found.", is_error=True)
            working_dir = task.get("working_dir")
            if not isinstance(working_dir, str) or not working_dir.strip():
                return ToolResult(text="Task has no working_dir.", is_error=True)
            base_commit = task.get("base_commit")
            base_options = (
                {"base_ref": base_commit, "include_changed_files": True}
                if isinstance(base_commit, str) and base_commit
                else {}
            )
            try:
                summary = inspect_worktree_diff(working_dir, summary_only=True, timeout=5.0, **base_options)
            except (OSError, RuntimeError, ValueError) as exc:
                summary = {"error": str(exc)}

            # Git status can collapse an entire untracked directory into one entry.
            lines = (summary.get("status_short") or "").splitlines()
            tracked = sum(not line.startswith("?? ") for line in lines if line.strip())
            untracked = summary.get("untracked_files") or []
            error = _redact_credentials(summary.get("error") or "") or None
            timed_out = bool(summary.get("timed_out"))
            # With a baseline, committed changes count too; `git status` alone would miss them.
            changed = summary.get("changed_files")
            dirty_before = set(task.get("base_dirty_paths") or [])
            preexisting = [path for path in changed or [] if path in dirty_before]
            result = {
                "task_id": task_id,
                "base_commit": base_options.get("base_ref"),
                "preexisting_dirty_count": len(preexisting),
                "preexisting_dirty_paths": [_redact_credentials(path) for path in preexisting[:20]],
                "changed_file_count": tracked + len(untracked) if changed is None else len(changed),
                "untracked_count": len(untracked),
                "diff_stat": _redact_credentials(summary.get("diff_stat") or ""),
                "error": error,
                "timed_out": timed_out,
            }
            return ToolResult(text=error or "ok", structured_content=result, is_error=bool(error or timed_out))

        server.register_tool(
            name="monitor_task_diff",
            title="Inspect Task Changes",
            description="Summarize changes in the task's stored working directory.",
            input_schema={
                "type": "object",
                "properties": {"task_id": {"type": "string"}},
                "required": ["task_id"],
                "additionalProperties": False,
            },
            meta={"ui": {"visibility": ["app"]}},
            handler=_monitor_task_diff,
        )

        server.register_tool(
            name="monitor_ack_task",
            title="Acknowledge Task",
            description="Set or clear the task acknowledgement without changing status.",
            input_schema=ack_schema,
            meta={"ui": {"visibility": ["app"]}},
            handler=_handle_ack_task,
        )

        server.register_tool(
            name="monitor_benchmark_detail",
            title="Inspect Blind Benchmark Detail",
            description="Internal app-only tool to fetch full blind benchmark scores, judge verdict, and candidate outputs.",
            input_schema={
                "type": "object",
                "properties": {
                    "benchmark_id": {"type": "string", "description": "Benchmark ID to inspect."},
                },
                "required": ["benchmark_id"],
            },
            meta={"ui": {"visibility": ["app"]}},
            handler=lambda args: (
                (
                    lambda b: ToolResult(text="ok", structured_content=BenchmarkManager.format_view(b))
                    if b
                    else ToolResult(text=f"Benchmark not found: {args['benchmark_id']}", is_error=True)
                )(benchmark_manager.store.get(args["benchmark_id"]))
            ),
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

        # --- Inline review mini-app ---
        server.register_resource(
            uri=REVIEW_APP_URI,
            name="Multi-Agent Task Review",
            description="Compact inline review cards for tasks that need a human decision.",
            mime_type="text/html;profile=mcp-app",
            meta={"ui": {"prefersBorder": True}},
            handler=_load_review_html,
        )

        def _handle_review_tasks(_args: dict[str, Any]) -> ToolResult:
            all_benchmarks = benchmark_manager.store.list_recent(limit=1000)
            items = [item for item in map(_review_item, _visible_tasks(all_benchmarks)) if item]
            shown = items[:REVIEW_MAX_TASKS]
            lines = [f"{len(items)} task(s) need human attention." if items else "No tasks need human attention."]
            lines += [
                f"- {i['task_id']} [{i['worker']} · {i['status']} · R{i['round']}] {_one_line(i['title'], 60)}"
                for i in shown
            ]
            if len(items) > len(shown):
                lines.append(f"(+{len(items) - len(shown)} more)")
            return ToolResult(
                text="\n".join(lines),
                structured_content={"tasks": shown, "total": len(items), "locale": get_locale()},
            )

        server.register_tool(
            name="review_tasks",
            title="Review Agent Tasks",
            description=(
                "Show inline review cards for tasks that need a human decision (finished but not signed off, "
                "failed, or blocked). The user's decisions come back as a chat message."
            ),
            input_schema={"type": "object", "properties": {}},
            meta={"ui": {"resourceUri": REVIEW_APP_URI}},
            handler=_handle_review_tasks,
        )

        def _handle_review_submit(args: dict[str, Any]) -> ToolResult:
            decisions = args.get("decisions")
            if not isinstance(decisions, list) or not 0 < len(decisions) <= REVIEW_MAX_TASKS:
                raise ValueError(f"decisions must be a list of 1-{REVIEW_MAX_TASKS} items.")
            # Validate the whole batch before persisting any sign-off.
            for d in decisions:
                if not (
                    isinstance(d, dict)
                    and isinstance(d.get("task_id"), str)
                    and isinstance(d.get("decision"), str)
                    and d["decision"] in REVIEW_DECISIONS
                    and type(d.get("round")) is int
                ):
                    raise ValueError("Each decision needs task_id, integer round, and approve/reject/discuss/hold.")
            results = []
            lines = ["Task review decisions:"]
            for d in decisions:
                task_id, decision, round_no = d["task_id"], d["decision"], d["round"]
                task = manager.store.get_task(task_id)
                reason = _one_line(d.get("reason"), 200) if decision != "approve" else ""
                acked, error = False, None
                if not task:
                    error = "Task not found."
                elif decision == "approve":
                    try:
                        manager.ack_task(task_id, round_no, True, "Approved in task review")
                        acked = True
                    except (OSError, ValueError) as exc:
                        error = _one_line(exc, 200)
                title = _one_line((task or {}).get("label"), 60)
                line = f"- {REVIEW_DECISIONS[decision]}: {_one_line(task_id, 80)} (R{round_no}) {title}".rstrip()
                if reason:
                    line += f" — {reason}"
                if acked:
                    line += " [signed off]"
                elif error:
                    line += f" [not recorded: {error}]"
                lines.append(line)
                results.append({"task_id": task_id, "decision": decision, "acked": acked, "error": error})
            summary = "\n".join(lines)
            return ToolResult(text=summary, structured_content={"summary": summary, "results": results})

        server.register_tool(
            name="monitor_review_submit",
            title="Submit Task Review",
            description="Internal app-only tool: sign off approved tasks and summarize review decisions.",
            input_schema={
                "type": "object",
                "properties": {
                    "decisions": {
                        "type": "array",
                        "maxItems": REVIEW_MAX_TASKS,
                        "items": {
                            "type": "object",
                            "properties": {
                                "task_id": {"type": "string"},
                                "round": {"type": "integer", "minimum": 1},
                                "decision": {"type": "string", "enum": list(REVIEW_DECISIONS)},
                                "reason": {"type": "string"},
                            },
                            "required": ["task_id", "round", "decision"],
                        },
                    },
                },
                "required": ["decisions"],
            },
            meta={"ui": {"visibility": ["app"]}},
            handler=_handle_review_submit,
        )

    # --- Standard Orchestration Tools ---
    _register_std_tool(
        name="agent_doctor",
        description=(
            "Check availability and configuration of Claude Code CLI, OpenAI Codex CLI, "
            "DeepSeek API key, Git, and Python runtime."
        ),
        compact_description="Check Claude/Codex/DeepSeek availability, Git, and Python executable path.",
        input_schema={"type": "object", "properties": {}},
        handler=lambda _args: manager.doctor(),
    )

    _register_std_tool(
        name="get_quotas",
        description=(
            "Fetch current 5h/weekly quota usage for Codex & Claude plus exact DeepSeek API balance "
            "(uses local cache to avoid rate limits)."
        ),
        compact_description="Get Codex/Claude 5h+weekly quotas and DeepSeek balance (cached).",
        input_schema={
            "type": "object",
            "properties": {
                "force_refresh": {"type": "boolean", "description": "Bypass cache if cooldown has elapsed."},
            },
        },
        handler=lambda args: quota_service.get_quotas(force_refresh=_strict_bool_arg(args, "get_quotas", "force_refresh")),
    )

    def _handle_worktree_create(args: dict[str, Any]) -> dict[str, Any]:
        _require_args(args, "worktree_create", "repo_path", "worker", "task_slug")
        return create_worktree(
            repo_path=args["repo_path"],
            worker=args["worker"],
            task_slug=args["task_slug"],
            base_branch=args.get("base_branch"),
        )

    _register_std_tool(
        name="worktree_create",
        description=(
            "Create an isolated git worktree and branch (agent/<worker>/<task_slug>) "
            "so parallel agents never cause merge conflicts in the same directory."
        ),
        compact_description="Create isolated git worktree on branch agent/<worker>/<task_slug>.",
        input_schema={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Absolute path to the git repository."},
                "worker": {"type": "string", "enum": worker_names, "description": "Worker owning this worktree."},
                "task_slug": {"type": "string", "description": "Short ASCII slug for the task (e.g. 'core-auth', 'crud-api')."},
                "base_branch": {"type": "string", "description": "Optional base branch/commit ref (default HEAD)."},
            },
            "required": ["repo_path", "worker", "task_slug"],
        },
        handler=_handle_worktree_create,
    )

    def _handle_worktree_diff(args: dict[str, Any]) -> dict[str, Any]:
        _require_args(args, "worktree_diff", "worktree_path")
        return inspect_worktree_diff(
            worktree_path=args["worktree_path"],
            base_ref=args.get("base_ref"),
            max_diff_chars=int(args.get("max_diff_chars") or default_diff_chars),
            summary_only=_strict_bool_arg(args, "worktree_diff", "summary_only"),
        )

    _register_std_tool(
        name="worktree_diff",
        description="Inspect git status, changed files, and unified diff in a worker's git worktree for orchestrator review.",
        compact_description="Inspect git status, changed files, and truncated diff in a worktree.",
        input_schema={
            "type": "object",
            "properties": {
                "worktree_path": {"type": "string", "description": "Absolute path to the worker worktree."},
                "base_ref": {"type": "string", "description": "Optional base commit/branch to diff against."},
                "max_diff_chars": {"type": "integer", "description": "Max diff characters to return (default 6000 to save orchestrator tokens)."},
                "summary_only": {"type": "boolean", "description": "Return only status, diff stats, and untracked paths."},
            },
            "required": ["worktree_path"],
        },
        handler=_handle_worktree_diff,
    )

    def _handle_worktree_cleanup(args: dict[str, Any]) -> dict[str, Any]:
        _require_args(args, "worktree_cleanup", "repo_path", "worktree_path")
        return manager.worktree_cleanup(
            repo_path=args["repo_path"],
            worktree_path=args["worktree_path"],
            delete_branch=_strict_bool_arg(args, "worktree_cleanup", "delete_branch"),
            force=_strict_bool_arg(args, "worktree_cleanup", "force"),
        )

    _register_std_tool(
        name="worktree_cleanup",
        description="Remove a worker git worktree after review/merge (optionally delete its agent/* branch).",
        compact_description="Remove a worker git worktree (optionally delete branch).",
        input_schema={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Absolute path to the main git repository."},
                "worktree_path": {"type": "string", "description": "Absolute path to the worktree to remove."},
                "delete_branch": {"type": "boolean", "description": "Also delete the agent/* branch (default false)."},
                "force": {"type": "boolean", "description": "Allow removal with active tasks or uncommitted changes (default false)."},
            },
            "required": ["repo_path", "worktree_path"],
        },
        handler=_handle_worktree_cleanup,
    )

    def _handle_dispatch_task(args: dict[str, Any]) -> dict[str, Any]:
        _require_args(args, "dispatch_task", "prompt", "working_dir")
        return manager.dispatch_task(
            worker=args.get("worker"),
            role=args.get("role"),
            acceptance=args.get("acceptance"),
            depends_on=args.get("depends_on"),
            allow_failed_deps=_strict_bool_arg(args, "dispatch_task", "allow_failed_deps", default=False),
            prompt=args["prompt"],
            working_dir=args["working_dir"],
            sandbox_mode=args.get("sandbox_mode") or None,
            model=args.get("model"),
            reasoning_effort=args.get("reasoning_effort"),
            task_label=args.get("task_label"),
            wait_seconds=_clamp_wait(args.get("wait_seconds"), default_dispatch_wait),
            timeout_seconds=int(args.get("timeout_seconds") or 900),
            auto_downgrade=_strict_bool_arg(args, "dispatch_task", "auto_downgrade", default=True),
            requires_shell=_strict_bool_arg(args, "dispatch_task", "requires_shell", default=False),
            max_steps=int(args["max_steps"]) if args.get("max_steps") is not None else None,
            read_only_dirs=args.get("read_only_dirs"),
            stage=args.get("stage"),
            context_files=args.get("context_files"),
        )

    stage_schema = {"type": ["string", "null"], "enum": ["scaffold", "converge", None]}
    context_files_schema = {
        "type": ["array", "null"],
        "items": {"type": "string"},
        "maxItems": MAX_CONTEXT_FILES,
        "description": "Readable files. Relative paths search working_dir first, then read_only_dirs in order.",
    }

    _register_std_tool(
        name="dispatch_task",
        description=(
            f"Dispatch a coding, debugging, testing, or review prompt directly to {worker_list}. "
            "Set wait_seconds=0 to fan out multiple workers in parallel immediately, then poll with check_task."
        ),
        compact_description=f"Dispatch async task to {'/'.join(worker_names)} (defaults wait_seconds=0; poll via check_task).",
        input_schema={
            "type": "object",
            "properties": {
                "stage": {**stage_schema, "description": "Optional stage to record for this task."},
                "depends_on": {
                    "type": "array", "maxItems": 8, "uniqueItems": True,
                    "items": {"type": "string", "minLength": 1},
                    "description": "Check upstream task IDs immediately and include read-only summaries. Never queues.",
                },
                "allow_failed_deps": {
                    "type": "boolean", "default": False,
                    "description": "Accept unsuccessful terminal dependencies. Running tasks still block dispatch.",
                },
                "context_files": context_files_schema,
                "requires_shell": {
                    "type": "boolean",
                    "default": False,
                    "description": "Set true if shell execution is required. DeepSeek dispatch rejects such tasks.",
                },
                "role": {
                    "type": "string",
                    "enum": ["architect", "implementer", "reviewer", "scout"],
                    "description": "Worker preset. Supply worker or role. Reviewer and scout are read-only.",
                },
                "acceptance": {
                    "type": ["array", "null"], "items": {"type": "string"}, "maxItems": 8,
                    "description": "Checks (≤200 chars each) cited as [AC-n] in reports.",
                },
                "worker": {
                    "type": "string",
                    "enum": worker_names,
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
                    "description": "Defaults to role preset or workspace-write. Cannot exceed role ceiling.",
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
                    "description": "Short plain title (up to 60 characters). Defaults to the first non-empty prompt line.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "description": "Seconds to wait before returning asynchronously (0 for immediate parallel dispatch; default 25, max 120).",
                },
                "timeout_seconds": {
                    "type": "integer",
                    "description": "Hard worker timeout in seconds (default 900).",
                },
                "auto_downgrade": {
                    "type": "boolean",
                    "description": (
                        "Auto-downgrade model tier & reasoning_effort when quota is low: "
                        "5h/7d <20%/<=10%; restores model & effort after 5h/7d reset. Default true."
                    ),
                },
                "max_steps": {
                    "type": "integer",
                    "description": (
                        "Optional max tool-loop steps for DeepSeek worker (default 40, range 3-100). "
                        "Final step automatically forces a structured summary so output is never lost."
                    ),
                },
                "read_only_dirs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional read-only directories (relative to working_dir or absolute, e.g., figure libraries, "
                        "literature templates, shared specs). DeepSeek mounts them as @ref1/@ref2 strictly read-only."
                    ),
                },
            },
            "required": ["prompt", "working_dir"],
        },
        handler=_handle_dispatch_task,
    )

    def _handle_revise_task(args: dict[str, Any]) -> dict[str, Any]:
        _require_args(args, "revise_task", "task_id", "feedback")
        return manager.revise_task(
            task_id=args["task_id"],
            feedback=args["feedback"],
            wait_seconds=_clamp_wait(args.get("wait_seconds"), default_dispatch_wait),
            sandbox_mode=args.get("sandbox_mode"),
            model=args.get("model"),
            reasoning_effort=args.get("reasoning_effort"),
            timeout_seconds=int(args.get("timeout_seconds") or 900),
            auto_downgrade=_strict_bool_arg(args, "revise_task", "auto_downgrade", default=True),
            max_steps=int(args["max_steps"]) if args.get("max_steps") is not None else None,
            read_only_dirs=args.get("read_only_dirs"),
            stage=args.get("stage"),
            context_files=args.get("context_files"),
        )

    _register_std_tool(
        name="revise_task",
        description=(
            "Same-thread revision: resume a completed/failed task's original worker session "
            "(Claude --resume / Codex exec resume / DeepSeek saved history) with review feedback. "
            "If the task has no session_id, use dispatch_task to start a new session."
        ),
        compact_description=(
            "Resume an existing worker session with feedback (defaults wait_seconds=0). "
            "Use dispatch_task if the task has no session_id."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "stage": {**stage_schema, "description": "Optional stage override. Omit to retain the current stage."},
                "context_files": {
                    **context_files_schema,
                    "description": "Read-only file pointers inside working_dir or read_only_dirs. Omit to retain or pass [] to clear.",
                },
                "task_id": {"type": "string", "description": "Existing task_id returned by dispatch_task."},
                "feedback": {"type": "string", "description": "Review comments, failing test output, or revision instructions."},
                "wait_seconds": {"type": "integer", "description": "Seconds to wait before returning asynchronously (default 25, max 120)."},
                "timeout_seconds": {"type": "integer", "description": "Hard worker timeout in seconds for this round (default 900)."},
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
                "auto_downgrade": {
                    "type": "boolean",
                    "description": "Auto-downgrade model & reasoning_effort when worker quota is low (5h/7d <20%/<=10%); default true.",
                },
                "max_steps": {
                    "type": "integer",
                    "description": "Optional max tool-loop steps override for DeepSeek revision (range 3-100).",
                },
                "read_only_dirs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional read-only reference directories override for this revision round.",
                },
            },
            "required": ["task_id", "feedback"],
        },
        handler=_handle_revise_task,
    )

    _register_std_tool(
        name="check_task",
        description=(
            "Check status and slimmed output of one task_id, OR wait for multiple parallel task_ids in a SINGLE call "
            "(prefer task_ids=[...] with wait_seconds=120 for parallel batches to save orchestrator tokens). "
            "Omit both task_id and task_ids to list recent tasks."
        ),
        compact_description="Check one task_id or wait on batch task_ids=[...] in one call (use wait_seconds=80). Omit both to list recent tasks.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Single task ID to inspect."},
                "task_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 50,
                    "description": "Batch of parallel task IDs (max 50) to wait on together until all finish or wait_seconds elapses.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "description": "Seconds to wait for completion (default 0, max 180; recommend 120 for parallel waits).",
                },
                "max_output_chars": {
                    "type": "integer",
                    "description": "Max output chars returned per task to prevent orchestrator context bloat (default 1200).",
                    "minimum": 1,
                    "maximum": 20000,
                },
                "full_output": {
                    "type": "boolean",
                    "description": "Return untruncated output when explicitly needed (default false).",
                },
                "limit": {"type": "integer", "description": "Max recent tasks to return when task_id/task_ids omitted (default 20, max 100)."},
            },
        },
        handler=lambda args: manager.check_task(
            task_id=args.get("task_id"),
            task_ids=args.get("task_ids"),
            wait_seconds=_clamp_wait(args.get("wait_seconds"), 0),
            limit=clamp_limit(args.get("limit"), 20),
            max_output_chars=clamp_max_output_chars(args.get("max_output_chars"), default_output_chars),
            full_output=_strict_bool_arg(args, "check_task", "full_output"),
        ),
    )

    def _handle_cancel_task(args: dict[str, Any]) -> dict[str, Any]:
        _require_args(args, "cancel_task", "task_id")
        return manager.cancel_task(task_id=args["task_id"])

    _register_std_tool(
        name="cancel_task",
        description="Cancel a currently running worker task and terminate its subprocess.",
        compact_description="Cancel a running task_id.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Running task_id to cancel."},
            },
            "required": ["task_id"],
        },
        handler=_handle_cancel_task,
    )

    def _handle_blind_benchmark(args: dict[str, Any]) -> dict[str, Any]:
        _require_args(args, "blind_benchmark", "prompt", "working_dir")
        return benchmark_manager.start_benchmark(
            prompt=args["prompt"],
            working_dir=args["working_dir"],
            category=args.get("category") or "general",
            title=args.get("title"),
            candidates=args.get("candidates"),
            rubric=args.get("rubric"),
            judge_worker=args.get("judge_worker") or "deepseek",
            judge_model=args.get("judge_model"),
            judge_effort=args.get("judge_effort") or "high",
            sandbox_mode=args.get("sandbox_mode") or "read-only",
            wait_seconds=_clamp_wait(args.get("wait_seconds"), default_dispatch_wait),
            timeout_seconds=int(args.get("timeout_seconds") or 600),
            confirm_critical_quota=_strict_bool_arg(args, "blind_benchmark", "confirm_critical_quota"),
        )

    _register_std_tool(
        name="blind_benchmark",
        description=(
            "Run an anonymized blind A/B/C benchmark across 2-6 worker/model/effort candidates on the same task, "
            "cryptographically shuffle outputs into Candidate A/B/C, have a blind judge (default deepseek-reasoner) "
            "score every rubric dimension objectively, then unblind and save to the persistent capability leaderboard."
        ),
        compact_description="Run anonymized blind A/B/C benchmark across workers with blind judge scoring.",
        input_schema={
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Identical task prompt sent to all blind candidates."},
                "working_dir": {"type": "string", "description": "Absolute root directory for all candidate workspaces."},
                "category": {
                    "type": "string",
                    "description": (
                        "Task domain category for leaderboard aggregation (e.g. 'academic_writing', 'writing', "
                        "'code', 'review', 'plotting', or a custom domain tag)."
                    ),
                },
                "title": {
                    "type": "string",
                    "description": "Optional short plain benchmark title (up to 60 characters).",
                },
                "candidates": {
                    "type": "array",
                    "description": (
                        "Optional list of 2-6 candidate specs (default: claude medium, codex medium, deepseek medium). "
                        "Each item can override the model, reasoning effort, and working directory."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "worker": {"type": "string", "enum": worker_names},
                            "model": {"type": "string"},
                            "reasoning_effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                            "working_dir": {
                                "type": "string",
                                "description": "Directory within the benchmark root, relative to it or absolute. Defaults to the root.",
                            },
                        },
                        "required": ["worker"],
                    },
                },
                "rubric": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional evaluation dimensions (auto-selected from category if omitted).",
                },
                "judge_worker": {
                    "type": "string",
                    "enum": worker_names,
                    "description": "Blind judge worker (default 'deepseek').",
                },
                "judge_model": {"type": "string", "description": "Optional judge model override."},
                "judge_effort": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh", "max"],
                    "description": "Blind judge reasoning effort (default 'high' -> deepseek-reasoner).",
                },
                "sandbox_mode": {
                    "type": "string",
                    "enum": ["read-only", "workspace-write", "full-access"],
                    "description": "Defaults to read-only. Write modes require non-overlapping candidate directories.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "description": "Seconds to wait before returning asynchronously (0 for immediate return; default 25, max 120).",
                },
                "timeout_seconds": {
                    "type": "integer",
                    "description": "Per-phase timeout in seconds (default 600).",
                },
                "confirm_critical_quota": {
                    "type": "boolean",
                    "description": (
                        "Benchmarks never auto-downgrade (fair comparison). If any candidate/judge worker is at "
                        "CRITICAL quota the run is refused unless this is true (default false)."
                    ),
                },
            },
            "required": ["prompt", "working_dir"],
        },
        handler=_handle_blind_benchmark,
    )

    _register_std_tool(
        name="check_benchmark",
        description=(
            "Check status and unblinded scores of a specific benchmark_id (with optional wait_seconds), "
            "or omit benchmark_id to inspect the aggregated per-category capability leaderboard across all blind rounds."
        ),
        compact_description="Check benchmark_id status/scores or omit to view capability leaderboard.",
        input_schema={
            "type": "object",
            "properties": {
                "benchmark_id": {"type": "string", "description": "Benchmark ID to inspect (omit for leaderboard + recent list)."},
                "category": {"type": "string", "description": "Optional category filter when listing leaderboard."},
                "wait_seconds": {"type": "integer", "description": "Optional seconds to wait for benchmark completion (default 0, max 120)."},
                "limit": {"type": "integer", "description": "Max recent benchmarks to return (default 15, max 100)."},
                "full_output": {
                    "type": "boolean",
                    "description": "Return untruncated candidate outputs (default false: capped at 4000 chars each).",
                },
            },
        },
        handler=lambda args: benchmark_manager.check_benchmark(
            benchmark_id=args.get("benchmark_id"),
            wait_seconds=_clamp_wait(args.get("wait_seconds"), 0),
            category=args.get("category"),
            limit=clamp_limit(args.get("limit"), 15),
            full_output=_strict_bool_arg(args, "check_benchmark", "full_output"),
        ),
    )

    return server


if __name__ == "__main__":
    build_server().run_stdio()
