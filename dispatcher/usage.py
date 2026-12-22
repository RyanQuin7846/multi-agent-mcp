"""Unified token-usage normalization and multi-round accumulation.

Provider semantics differ, which is the root cause of mis-reported totals:

* Claude  : ``input_tokens`` EXCLUDES cache; total input = input + cache_read_input_tokens + cache_creation_input_tokens.
* Codex   : ``input_tokens`` ALREADY INCLUDES ``cached_input_tokens`` (never add them again).
* DeepSeek: ``prompt_tokens`` ALREADY INCLUDES ``cached_input_tokens`` (== prompt_cache_hit_tokens).

``normalize_usage`` maps all providers onto one schema so every consumer (manager views, Agent Monitor, quota scan)
sees the same meaning. Values are read with ``is not None`` checks (never ``or`` chains) so a real ``0`` is kept.
"""

from __future__ import annotations

from typing import Any

# Substring in the stderr appended by run_subprocess_cancellable when a worker process was killed on timeout.
TIMEOUT_MARKER = "Process timed out after"


def _num(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _first(usage: dict[str, Any], *keys: str) -> int | float | None:
    """First key whose value is numeric (``0`` counts; ``None``/missing/non-numeric are skipped)."""
    for key in keys:
        val = _num(usage.get(key))
        if val is not None:
            return val
    return None


def detect_provider(usage: dict[str, Any], worker: str | None = None) -> str:
    w = (worker or "").strip().lower()
    if w in ("claude", "codex", "deepseek", "gemini"):
        return w
    if "prompt_tokens" in usage or "prompt_cache_hit_tokens" in usage:
        return "deepseek"
    if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:
        return "claude"
    if "cache_read_tokens" in usage or "thinking_tokens" in usage:
        return "gemini"
    return "codex"  # input_tokens (+ optional cached_input_tokens) which is inclusive


def normalize_usage(usage: Any, worker: str | None = None) -> dict[str, Any]:
    """Return ``input_total / input_cached / input_cache_write / output / reasoning / steps / cost_usd``.

    Token fields are ints (0 when the provider did not report them); ``steps`` and ``cost_usd`` are ``None`` when
    unreported. An empty/invalid usage yields all-zero tokens and ``present=False``.
    """
    if not isinstance(usage, dict) or not usage:
        return {
            "present": False,
            "provider": (worker or "").strip().lower() or None,
            "input_total": 0,
            "input_cached": 0,
            "input_cache_write": 0,
            "output": 0,
            "reasoning": 0,
            "steps": None,
            "cost_usd": None,
        }
    provider = detect_provider(usage, worker)

    cached = _first(usage, "cached_input_tokens", "cache_read_input_tokens", "prompt_cache_hit_tokens", "cache_read_tokens")
    cache_write = _first(usage, "cache_creation_input_tokens")
    if provider == "claude":
        base_in = _first(usage, "input_tokens") or 0
        input_total = base_in + (cached or 0) + (cache_write or 0)
    else:
        # Codex / DeepSeek / Gemini: the base figure already contains the cached portion.
        base = _first(usage, "input_tokens", "prompt_tokens")
        input_total = base if base is not None else 0
        if cached is not None and cached > input_total:
            input_total = cached  # defensive: never report fewer total than cached
    out_details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
    comp_details = (
        usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    )
    reasoning = _first(usage, "reasoning_tokens", "reasoning_output_tokens", "thinking_tokens")
    if reasoning is None:
        reasoning = _first(out_details, "thinking_tokens", "reasoning_tokens")
    if reasoning is None:
        reasoning = _first(comp_details, "reasoning_tokens")
    output = _first(usage, "output_tokens", "completion_tokens")
    cost = _first(usage, "total_cost_usd", "cost_usd")
    return {
        "present": True,
        "provider": provider,
        "input_total": int(input_total),
        "input_cached": int(cached or 0),
        "input_cache_write": int(cache_write or 0),
        "output": int(output or 0),
        "reasoning": int(reasoning or 0),
        "steps": _first(usage, "num_turns", "steps", "turns_or_steps"),
        "cost_usd": float(cost) if cost is not None else None,
    }


def usage_is_empty(usage: Any) -> bool:
    """True when ``usage`` carries no positive numeric signal (``{}``, all zeros, or non-dict)."""
    if not isinstance(usage, dict) or not usage:
        return True

    def _positive(value: Any) -> bool:
        if isinstance(value, dict):
            return any(_positive(v) for v in value.values())
        n = _num(value)
        return n is not None and n > 0

    return not any(_positive(v) for v in usage.values())


def merge_usage(base: Any, add: Any) -> dict[str, Any]:
    """Accumulate ``add`` into a copy of ``base``: numbers are summed (recursively through nested dicts); lists
    and other non-numeric values take the newest value. Neither input is mutated."""
    out: dict[str, Any] = dict(base) if isinstance(base, dict) else {}
    if not isinstance(add, dict):
        return out
    for key, val in add.items():
        if isinstance(val, dict):
            prev = out.get(key)
            out[key] = merge_usage(prev if isinstance(prev, dict) else {}, val)
        elif _num(val) is not None and _num(out.get(key)) is not None:
            out[key] = out[key] + val
        else:
            out[key] = val
    return out


def _round_opt(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


PERCENTILE_LOW_SAMPLE_THRESHOLD = 20
_ARM_FIELDS = (
    "completed", "pass_rate", "p50_elapsed_seconds", "p90_elapsed_seconds", "elapsed_sample_count",
    "timeout_count", "cache_read_ratio", "api_cost_usd_total", "revise_rounds_total",
)


def percentile(values: list[float], pct: float) -> float | None:
    """Linear-interpolation percentile (``pct`` in 0..100); empty list -> ``None``."""
    nums = sorted(float(v) for v in values if _num(v) is not None)
    if not nums:
        return None
    pos = (max(0.0, min(100.0, float(pct))) / 100.0) * (len(nums) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(nums) - 1)
    return nums[lo] + (nums[hi] - nums[lo]) * (pos - lo)


def is_timeout_task(task: dict[str, Any]) -> bool:
    """True for ``timed_out=True`` or a failed/interrupted/error task whose error mentions a timeout."""
    if task.get("timed_out") is True:
        return True
    if task.get("status") in ("failed", "interrupted", "error", "cancelled"):
        err = str(task.get("error") or "").lower()
        return "timeout" in err or "timed out" in err
    return False


def summarize_tasks_telemetry(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate stored task records (see ``_summarize_base``) plus latency percentiles, timeouts and ``by_arm``."""
    tasks = [t for t in (tasks or []) if isinstance(t, dict)]
    out = _summarize_base(tasks)
    arms: dict[str, list[dict[str, Any]]] = {}
    for t in tasks:
        arm = t.get("arm") if t.get("arm") not in (None, "") else t.get("workflow_arm")
        if arm not in (None, ""):
            arms.setdefault(str(arm), []).append(t)
    out["by_arm"] = {
        arm: {"count": len(items), **{k: v for k, v in _summarize_base(items).items() if k in _ARM_FIELDS}}
        for arm, items in sorted(arms.items())
    }
    return out


def _summarize_base(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate stored task records into one batch telemetry view (pure function, inputs not mutated).

    Subscription quota and API dollars are never mixed: ``api_cost_usd_total`` sums only tasks that carry a numeric
    ``cost_usd``; tasks without one are counted in ``cost_unknown_count`` (never filled with 0).
    """
    tasks = [t for t in (tasks or []) if isinstance(t, dict)]
    counts = {"completed": 0, "failed": 0, "running": 0, "cancelled": 0, "interrupted": 0}
    revise_total = 0
    revised_tasks = 0
    timeouts = 0
    elapsed_samples: list[float] = []
    sum_elapsed = 0.0
    in_total = 0
    cached_total = 0
    usage_missing = 0
    partial = 0
    cost_total = 0.0
    cost_tasks = 0
    cost_unknown = 0
    created: list[float] = []
    updated: list[float] = []
    by_worker: dict[str, dict[str, Any]] = {}

    for t in tasks:
        status = t.get("status")
        if status in counts:
            counts[status] += 1
        worker = str(t.get("worker") or "unknown")
        bw = by_worker.setdefault(
            worker,
            {"tasks": 0, "completed": 0, "failed": 0, "input_tokens": 0, "cache_read_tokens": 0,
             "output_tokens": 0, "elapsed_seconds": 0.0, "api_cost_usd": 0.0, "cost_usd_tasks": 0},
        )
        bw["tasks"] += 1
        if status in ("completed", "failed"):
            bw[status] += 1

        rounds = _num(t.get("rounds"))
        extra = max(0, int(rounds) - 1) if rounds is not None else 0
        revise_total += extra
        if extra > 0:
            revised_tasks += 1

        if is_timeout_task(t):
            timeouts += 1
        el = _num(t.get("elapsed_seconds"))
        if el is not None:
            elapsed_samples.append(el)
            sum_elapsed += el
            bw["elapsed_seconds"] += el
        c, u = _num(t.get("created_at")), _num(t.get("updated_at"))
        if c is not None:
            created.append(c)
        if u is not None:
            updated.append(u)

        usage = t.get("usage")
        if usage_is_empty(usage):
            usage_missing += 1
        else:
            n = normalize_usage(usage, worker)
            in_total += n["input_total"]
            cached_total += n["input_cached"]
            bw["input_tokens"] += n["input_total"]
            bw["cache_read_tokens"] += n["input_cached"]
            bw["output_tokens"] += n["output"]
            if n["cost_usd"] is not None:
                cost_total += n["cost_usd"]
                cost_tasks += 1
                bw["api_cost_usd"] += n["cost_usd"]
                bw["cost_usd_tasks"] += 1
            else:
                cost_unknown += 1
        if usage_is_empty(usage):
            cost_unknown += 1
        if t.get("usage_partial"):
            partial += 1

    terminal = counts["completed"] + counts["failed"] + counts["cancelled"] + counts["interrupted"]
    wall = round(max(updated) - min(created), 2) if created and updated and max(updated) >= min(created) else None
    for bw in by_worker.values():
        bw["elapsed_seconds"] = round(bw["elapsed_seconds"], 2)
        bw["api_cost_usd"] = round(bw["api_cost_usd"], 6) if bw["cost_usd_tasks"] else None
    return {
        "total_tasks": len(tasks),
        **counts,
        "pass_rate": round(counts["completed"] / terminal, 4) if terminal else None,
        "revise_rounds_total": revise_total,
        "revised_tasks_count": revised_tasks,
        "end_to_end_wall_seconds": wall,
        "sum_worker_elapsed_seconds": round(sum_elapsed, 2),
        "elapsed_sample_count": len(elapsed_samples),
        "p50_elapsed_seconds": _round_opt(percentile(elapsed_samples, 50)),
        "p90_elapsed_seconds": _round_opt(percentile(elapsed_samples, 90)),
        "percentile_low_sample_warning": 0 < len(elapsed_samples) < PERCENTILE_LOW_SAMPLE_THRESHOLD,
        "timeout_count": timeouts,
        "input_tokens_total": in_total,
        "cache_read_tokens_total": cached_total,
        "cache_read_ratio": round(cached_total / in_total, 4) if in_total > 0 else None,
        "usage_missing_count": usage_missing,
        "partial_count": partial,
        "api_cost_usd_total": round(cost_total, 6) if cost_tasks else None,
        "cost_usd_tasks_count": cost_tasks,
        "cost_unknown_count": cost_unknown,
        "by_worker": by_worker,
    }


def strip_lists(usage: Any) -> dict[str, Any]:
    """Copy of ``usage`` without bulky list values (e.g. Claude ``iterations[]``), for per-round records."""
    if not isinstance(usage, dict):
        return {}
    return {
        k: (strip_lists(v) if isinstance(v, dict) else v)
        for k, v in usage.items()
        if not isinstance(v, list)
    }
