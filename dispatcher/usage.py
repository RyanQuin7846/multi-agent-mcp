"""Unified token-usage normalization and multi-round accumulation.

Provider semantics differ, which is the root cause of mis-reported totals:

* Claude  : ``input_tokens`` EXCLUDES cache; total input = input + cache_read_input_tokens + cache_creation_input_tokens.
* Codex   : ``input_tokens`` ALREADY INCLUDES ``cached_input_tokens`` (never add them again).
* DeepSeek: ``prompt_tokens`` ALREADY INCLUDES ``cached_input_tokens`` (== prompt_cache_hit_tokens).

``normalize_usage`` maps all three onto one schema so every consumer (manager views, Agent Monitor, quota scan)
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
    if w in ("claude", "codex", "deepseek"):
        return w
    if "prompt_tokens" in usage or "prompt_cache_hit_tokens" in usage:
        return "deepseek"
    if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:
        return "claude"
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

    cached = _first(usage, "cached_input_tokens", "cache_read_input_tokens", "prompt_cache_hit_tokens")
    cache_write = _first(usage, "cache_creation_input_tokens")
    if provider == "claude":
        base_in = _first(usage, "input_tokens") or 0
        input_total = base_in + (cached or 0) + (cache_write or 0)
    else:
        # Codex / DeepSeek: the base figure already contains the cached portion.
        base = _first(usage, "input_tokens", "prompt_tokens")
        input_total = base if base is not None else 0
        if cached is not None and cached > input_total:
            input_total = cached  # defensive: never report fewer total than cached
    out_details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
    comp_details = (
        usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    )
    reasoning = _first(usage, "reasoning_tokens", "reasoning_output_tokens")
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
        "steps": _first(usage, "num_turns", "steps"),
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


def strip_lists(usage: Any) -> dict[str, Any]:
    """Copy of ``usage`` without bulky list values (e.g. Claude ``iterations[]``), for per-round records."""
    if not isinstance(usage, dict):
        return {}
    return {
        k: (strip_lists(v) if isinstance(v, dict) else v)
        for k, v in usage.items()
        if not isinstance(v, list)
    }
