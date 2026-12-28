"""Real-time quota & balance collectors for Codex (5h/weekly), Claude (5h/weekly), and DeepSeek (balance).

Also a read-only Google Colab compute-unit snapshot (``colab usage``) so idle runtimes do not burn CU unnoticed.

All collectors are cached, thread-safe, zero-dependency, and consume zero LLM tokens.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .usage import normalize_usage
from .workers.base import (
    _build_windows_safe_cmd,
    _terminate_process_tree,
    build_sanitized_subprocess_env,
    find_executable,
    is_worker_enabled,
    run_no_child_subprocess,
    windows_no_window_kwargs,
)


DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage"

DEFAULT_QUOTA_WARN_PERCENT = 20.0
DEFAULT_QUOTA_CRITICAL_PERCENT = 10.0
# 7d uses the same auto-downgrade thresholds as 5h (user decision: no higher 7d threshold, hints only).
DEFAULT_QUOTA_WARN_PERCENT_7D = 20.0
DEFAULT_QUOTA_CRITICAL_PERCENT_7D = 10.0
DEFAULT_DEEPSEEK_WARN_CNY = 10.0
DEFAULT_DEEPSEEK_CRITICAL_CNY = 2.0

_DOWNGRADE_FROM_HIGH = {"max": "medium", "xhigh": "medium", "high": "medium"}
_DOWNGRADE_FROM_ANY = {"max": "medium", "xhigh": "medium", "high": "medium", "medium": "low"}
# DeepSeek V4.1 supports low / high / max (no native medium tier)
_DEEPSEEK_DOWNGRADE_STEP = {"max": "high", "xhigh": "high", "high": "low", "medium": "low"}

# Next-tier-down model downgrade map (stops at S1 floor: sonnet / gpt-6.2-sol / deepseek-flash)
_MODEL_DOWNGRADE_STEP: dict[str, dict[str, str]] = {
    "gemini": {
        "gemini-4-neon-high": "gemini-helium-high",
        "gemini-4-neon-xhigh": "gemini-helium-high",
        "gemini-4-neon-medium": "gemini-helium-high",
        "gemini-4-carbon-high": "gemini-helium-high",
        "gemini-4-carbon-medium": "gemini-helium-high",
        "gemini-helium-high": "gemini-helium-medium",
    },
    "claude": {
        "fable": "opus",
        "opus": "sonnet",
    },
    "codex": {
        "gpt-6.3-astra": "gpt-6.2-sol",
        "gpt-6.2-astra": "gpt-6.2-sol",
    },
    "deepseek": {
        "deepseek-v4-pro": "deepseek-flash",
        "deepseek-reasoner": "deepseek-flash",
    },
}


def resolve_worker_default_model(worker: str, effort: str | None = None) -> str | None:
    """Resolve the effective default model name for a worker from env (never leaving it blank when configured)."""
    w = worker.strip().lower()
    if w == "gemini":
        eff = (effort or "").strip().lower() or _default_worker_effort(w)
        if eff == "low":
            return "gemini-helium-medium"
        if eff in ("high", "xhigh", "max"):
            return os.environ.get("GEMINI_HIGH_MODEL", "").strip() or "gemini-4-neon-high"
        return os.environ.get("GEMINI_MODEL", "").strip() or "gemini-helium-high"
    if w == "claude":
        eff = (effort or os.environ.get("CLAUDE_EFFORT", "")).strip().lower() or "medium"
        if eff in ("high", "xhigh", "max"):
            high_m = os.environ.get("CLAUDE_HIGH_MODEL", "").strip()
            if high_m:
                return high_m
        return os.environ.get("CLAUDE_MODEL", "").strip() or None
    if w == "codex":
        eff = (effort or os.environ.get("CODEX_EFFORT", "")).strip().lower() or "medium"
        if eff in ("high", "xhigh", "max"):
            high_m = os.environ.get("CODEX_HIGH_MODEL", "").strip()
            if high_m:
                return high_m
        return os.environ.get("CODEX_MODEL", "").strip() or None
    if w == "deepseek":
        eff = (effort or os.environ.get("DEEPSEEK_EFFORT", "")).strip().lower() or "medium"
        if eff in ("high", "xhigh", "max"):
            return os.environ.get("DEEPSEEK_REASONER_MODEL", "").strip() or "deepseek-reasoner"
        return os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-chat"
    return None


# Capability tier per worker (higher = stronger / more expensive). Used to make sure a *_FALLBACK_MODEL override
# can only ever move a task DOWN the ladder, never "downgrade" a cheap model into a stronger one.
_MODEL_TIER_KEYWORDS: dict[str, list[tuple[str, int]]] = {
    "gemini": [("carbon", 4), ("neon", 3), ("helium", 2), ("hydrogen", 1)],
    "claude": [("fable", 4), ("opus", 3), ("sonnet", 2), ("haiku", 1)],
    "codex": [("astra", 4), ("sol", 3), ("terra", 2), ("luna", 1)],
    "deepseek": [("pro", 2), ("reasoner", 2), ("flash", 1), ("chat", 1)],
}


def model_tier_rank(worker: str, model: str | None) -> int | None:
    """Return the capability tier of ``model`` for ``worker`` (higher is stronger), or None if unknown."""
    name = (model or "").strip().lower()
    if not name:
        return None
    for keyword, rank in _MODEL_TIER_KEYWORDS.get(worker.strip().lower(), []):
        if keyword in name:
            return rank
    return None


def _next_lower_model(worker: str, current_model: str | None) -> str | None:
    """Return the next-tier-down model for a worker, or None if already at the lowest tier."""
    w = worker.strip().lower()
    env_override = os.environ.get(f"{w.upper()}_FALLBACK_MODEL", "").strip()
    cur = (current_model or "").strip()
    cur_l = cur.lower()
    cur_rank = model_tier_rank(w, cur)
    if env_override and env_override.lower() != cur_l:
        ovr_rank = model_tier_rank(w, env_override)
        # Only honour the override when it is provably a lower tier (or tiers cannot be compared at all).
        if cur_rank is None or ovr_rank is None or ovr_rank < cur_rank:
            return env_override

    env_model = os.environ.get(f"{w.upper()}_MODEL", "").strip()
    if env_model and env_model.lower() != cur_l and cur_rank is not None:
        env_rank = model_tier_rank(w, env_model)
        if env_rank is not None and env_rank < cur_rank:
            return env_model

    ladder = _MODEL_DOWNGRADE_STEP.get(w) or {}
    if cur_l in ladder:
        return ladder[cur_l]
    # Prefix / substring match for full model IDs like claude-opus-5-5; stops at S1 floor
    if w == "claude":
        if "fable" in cur_l:
            return "opus"
        if "opus" in cur_l:
            return "sonnet"
    elif w == "codex":
        if "astra" in cur_l:
            return "gpt-6.2-sol"
    elif w == "deepseek":
        if "pro" in cur_l or "reasoner" in cur_l:
            return "deepseek-flash"
    return None


def _resolve_tier_downgrade(
    worker: str,
    baseline_model: str | None,
    baseline_effort: str,
    level: str,
) -> tuple[str | None, str | None]:
    """Compute (next_model, next_effort) along the S3 -> S2 -> S1 ladder (S1 stays put).

    - warning (<20%): step down 1 tier (S3 -> S2, S2 -> S1, S1 -> no-op)
    - critical (<=10%): drop directly to S1 (S3/S2 -> S1, S1 -> no-op)
    """
    w = worker.strip().lower()
    cur_m = (baseline_model or "").strip()
    cur_l = cur_m.lower()
    eff = (baseline_effort or "medium").strip().lower()
    is_high = eff in ("high", "xhigh", "max")
    if w == "claude":
        if "opus" in cur_l or "fable" in cur_l:
            if is_high and level == "warning":
                return None, "medium"
            # Both families share S2. Resolve below Opus so Fable skips it even with versioned IDs.
            s1_model = _next_lower_model(w, "opus")
            return s1_model, ("medium" if eff != "medium" else None)
        if is_high and "haiku" not in cur_l:
            return None, "medium"
        return None, None

    if w == "gemini":
        # Effort is encoded in the model ID. Never raise an unknown or floor model.
        target = _MODEL_DOWNGRADE_STEP[w].get(cur_l)
        if not target:
            return None, None
        if level == "critical" or target == "gemini-helium-medium":
            return "gemini-helium-medium", "low"
        return target, "medium"

    lower_m = _next_lower_model(w, baseline_model)
    if w == "codex":
        # S3: astra:high -> S2: astra:medium -> S1: gpt-6.2-sol:low; S1 stays put.
        is_astra = "astra" in cur_l
        if is_astra and is_high:
            if level == "warning":
                return None, "medium"  # S3 -> S2
            return lower_m or "gpt-6.2-sol", "low"  # critical: S3 -> S1
        if is_astra:
            # S2 (astra:medium) or astra:low -> S1 (gpt-6.2-sol:low)
            return lower_m or "gpt-6.2-sol", ("low" if eff != "low" else None)
        # Non-astra (e.g. gpt-6.2-sol or unspecified model)
        if eff == "low":
            return None, None
        if not cur_l and is_high and level == "warning":
            return None, "medium"
        return lower_m, "low"

    if w == "deepseek":
        # S3: flash:max -> S2: flash:high -> S1: flash:low; S1 stays put.
        if eff == "low":
            return None, None
        if level == "critical":
            next_e = "low"
        else:
            next_e = _DEEPSEEK_DOWNGRADE_STEP.get(eff)
        return lower_m, next_e

    # Fallback for any custom worker
    next_e = ("low" if eff != "low" else None) if level == "critical" else _DOWNGRADE_FROM_HIGH.get(eff)
    return lower_m, next_e


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _default_worker_effort(worker: str) -> str:
    env_map = {
        "gemini": "GEMINI_EFFORT",
        "claude": "CLAUDE_EFFORT",
        "codex": "CODEX_EFFORT",
        "deepseek": "DEEPSEEK_EFFORT",
    }
    raw = os.environ.get(env_map.get(worker, ""), "").strip().lower()
    return raw or "medium"


def _pick_deepseek_primary_balance(ds: dict[str, Any]) -> tuple[float | None, str]:
    balances = ds.get("balances") or []
    if not isinstance(balances, list) or not balances:
        return None, "CNY"
    # Prefer CNY if present, otherwise highest total_balance
    for b in balances:
        if isinstance(b, dict) and str(b.get("currency") or "").upper() == "CNY":
            try:
                return float(b.get("total_balance", 0)), "CNY"
            except (TypeError, ValueError):
                pass
    best_val: float | None = None
    best_cur = "CNY"
    for b in balances:
        if not isinstance(b, dict):
            continue
        try:
            v = float(b.get("total_balance", 0))
        except (TypeError, ValueError):
            continue
        if best_val is None or v > best_val:
            best_val = v
            best_cur = str(b.get("currency") or "CNY").upper()
    return best_val, best_cur


def extract_worker_quota_point(quotas: dict[str, Any] | None, worker: str) -> dict[str, Any] | None:
    """Extract a compact point-in-time quota snapshot for before/after task delta tracking."""
    if not isinstance(quotas, dict):
        return None
    w = worker.strip().lower()
    info = quotas.get(w)
    if not isinstance(info, dict) or info.get("status") != "ok":
        return None

    if w in ("claude", "codex", "gemini"):
        fh = info.get("five_hour") or {}
        wk = info.get("weekly") or {}
        return {
            "five_hour_remaining": fh.get("remaining_percent"),
            "weekly_remaining": wk.get("remaining_percent"),
            "captured_at": info.get("fetched_at") or quotas.get("updated_at"),
        }
    if w == "deepseek":
        bal, cur = _pick_deepseek_primary_balance(info)
        return {
            "balance": bal,
            "currency": cur,
            "is_available": bool(info.get("is_available")),
            "captured_at": info.get("fetched_at") or quotas.get("updated_at"),
        }
    return None


def evaluate_worker_quota(
    quotas: dict[str, Any] | None,
    worker: str,
    requested_effort: str | None = None,
    requested_model: str | None = None,
    auto_downgrade: bool = True,
    warn_percent: float | None = None,
    critical_percent: float | None = None,
    deepseek_warn_cny: float | None = None,
    deepseek_critical_cny: float | None = None,
) -> dict[str, Any]:
    """Evaluate cached quota headroom for a worker and decide warning / model+effort auto-downgrade."""
    w = worker.strip().lower()
    req_effort = requested_effort.strip().lower() if isinstance(requested_effort, str) and requested_effort.strip() else None
    req_model = requested_model.strip() if isinstance(requested_model, str) and requested_model.strip() else None
    baseline_model = req_model or resolve_worker_default_model(w, req_effort)

    warn_pct = warn_percent if warn_percent is not None else _env_float("QUOTA_WARN_PERCENT", DEFAULT_QUOTA_WARN_PERCENT)
    crit_pct = critical_percent if critical_percent is not None else _env_float("QUOTA_CRITICAL_PERCENT", DEFAULT_QUOTA_CRITICAL_PERCENT)
    # Explicit overrides apply to both windows; otherwise the 7d window uses its own (higher) thresholds.
    warn_pct_7d = warn_percent if warn_percent is not None else _env_float("QUOTA_WARN_PERCENT_7D", DEFAULT_QUOTA_WARN_PERCENT_7D)
    crit_pct_7d = critical_percent if critical_percent is not None else _env_float("QUOTA_CRITICAL_PERCENT_7D", DEFAULT_QUOTA_CRITICAL_PERCENT_7D)
    ds_warn = deepseek_warn_cny if deepseek_warn_cny is not None else _env_float("DEEPSEEK_WARN_CNY", DEFAULT_DEEPSEEK_WARN_CNY)
    ds_crit = deepseek_critical_cny if deepseek_critical_cny is not None else _env_float("DEEPSEEK_CRITICAL_CNY", DEFAULT_DEEPSEEK_CRITICAL_CNY)

    result: dict[str, Any] = {
        "level": "unknown",
        "worker": w,
        "requested_effort": req_effort,
        "effective_effort": req_effort,
        "requested_model": baseline_model,
        "effective_model": baseline_model,
        "auto_downgraded": False,
        "downgraded_from": None,
        "model_downgraded": False,
        "model_downgraded_from": None,
        "window": None,
        "remaining_percent": None,
        "balance": None,
        "currency": None,
        "resets_at": None,
        "message": None,
        "suggested_effort": None,
        "suggested_model": None,
        "alternative_workers": [],
        "unknown_reason": None,
    }
    # "unknown" (no snapshot / failed query / missing windows) is deliberately NOT "ok": callers must not treat a
    # broken quota probe as healthy headroom (e.g. announce a recovery), but also must not downgrade on no data.
    if not isinstance(quotas, dict):
        result["unknown_reason"] = "no quota snapshot"
        return result

    info = quotas.get(w)
    if not isinstance(info, dict):
        result["unknown_reason"] = f"no quota data for {w}"
        return result
    if info.get("status") != "ok":
        result["unknown_reason"] = f"{w} quota status={info.get('status')!r}: {info.get('error') or 'query failed'}"
        return result

    # Collect healthier alternatives from the same cached snapshot
    alternatives: list[str] = []

    for alt in ("codex", "claude", "deepseek", "gemini"):
        if alt == w or not is_worker_enabled(alt):
            continue
        alt_info = quotas.get(alt)
        if not isinstance(alt_info, dict) or alt_info.get("status") != "ok":
            continue
        if alt in ("codex", "claude", "gemini"):
            fh_rem = (alt_info.get("five_hour") or {}).get("remaining_percent")
            wk_rem = (alt_info.get("weekly") or {}).get("remaining_percent")
            vals = [v for v in (fh_rem, wk_rem) if isinstance(v, (int, float))]
            if (
                vals
                and (not isinstance(fh_rem, (int, float)) or fh_rem >= warn_pct)
                and (not isinstance(wk_rem, (int, float)) or wk_rem >= warn_pct_7d)
            ):
                alternatives.append(f"{alt} (5h: {fh_rem:.0f}% left)" if isinstance(fh_rem, (int, float)) else f"{alt} (weekly: {wk_rem:.0f}% left)")
        elif alt == "deepseek" and alt_info.get("is_available"):
            bal, cur = _pick_deepseek_primary_balance(alt_info)
            if bal is None or bal >= ds_warn:
                sym = "¥" if cur == "CNY" else ("$" if cur == "USD" else "")
                alternatives.append(f"deepseek (balance: {sym}{bal:.2f})" if bal is not None else "deepseek (sufficient balance)")

    level = "ok"
    reason_prefix = ""
    if w in ("claude", "codex", "gemini"):
        fh = info.get("five_hour") or {}
        wk = info.get("weekly") or {}
        candidates: list[tuple[float, str, str | None]] = []
        if isinstance(fh.get("remaining_percent"), (int, float)):
            candidates.append((float(fh["remaining_percent"]), "5h", fh.get("resets_at")))
        if isinstance(wk.get("remaining_percent"), (int, float)):
            candidates.append((float(wk["remaining_percent"]), "7d", wk.get("resets_at")))
        if not candidates:
            result["unknown_reason"] = f"{w} quota has no 5h/7d remaining_percent window"
            return result
        def _severity(rem: float, win: str) -> int:
            warn_t, crit_t = (warn_pct_7d, crit_pct_7d) if win == "7d" else (warn_pct, crit_pct)
            return 2 if rem <= crit_t else (1 if rem < warn_t else 0)

        # Binding window: highest severity first, then lowest remaining percent.
        min_rem, min_win, min_reset = max(candidates, key=lambda x: (_severity(x[0], x[1]), -x[0]))
        result["remaining_percent"] = round(min_rem, 1)
        result["window"] = min_win
        result["resets_at"] = min_reset
        now = time.time()
        blocking_windows = []
        for remaining, window, reset in candidates:
            raw_window = fh if window == "5h" else wk
            reset_ts = _reset_epoch(reset)
            confirmed = raw_window.get("exhausted", True) is True and raw_window.get("remaining_percent") is not False
            if confirmed and remaining == 0 and reset_ts is not None and reset_ts > now:
                blocking_windows.append((reset_ts, window, reset))
        if blocking_windows:
            _, window, reset = max(blocking_windows)
            result.update(exhausted=True, resets_at=reset, window=window)
        sev = _severity(min_rem, min_win)
        warn_t, crit_t = (warn_pct_7d, crit_pct_7d) if min_win == "7d" else (warn_pct, crit_pct)
        if sev == 2:
            level = "critical"
            reason_prefix = f"{w} {min_win} quota is critical ({min_rem:.1f}% remaining ≤ {crit_t:.0f}%)"
        elif sev == 1:
            level = "warning"
            reason_prefix = f"{w} {min_win} quota is low ({min_rem:.1f}% remaining < {warn_t:.0f}%)"
    elif w == "deepseek":
        bal, cur = _pick_deepseek_primary_balance(info)
        result["balance"] = bal
        result["currency"] = cur
        sym = "¥" if cur == "CNY" else ("$" if cur == "USD" else "")
        if not info.get("is_available") or (bal is not None and bal <= ds_crit):
            level = "critical"
            reason_prefix = f"deepseek balance is critical ({sym}{bal:.2f} left)" if bal is not None else "Insufficient deepseek balance"
        elif bal is not None and bal < ds_warn:
            level = "warning"
            reason_prefix = f"deepseek balance is low ({sym}{bal:.2f} left < {sym}{ds_warn:.0f})"

    if level == "ok":
        result["level"] = "ok"
        return result

    result["level"] = level
    result["alternative_workers"] = alternatives

    baseline_effort = req_effort or _default_worker_effort(w)
    next_model, downgraded_effort = _resolve_tier_downgrade(w, baseline_model, baseline_effort, level)
    result["suggested_effort"] = downgraded_effort
    result["suggested_model"] = next_model

    actions: list[str] = []
    if auto_downgrade:
        if next_model and next_model != baseline_model:
            result["effective_model"] = next_model
            result["model_downgraded"] = True
            result["model_downgraded_from"] = baseline_model
            result["auto_downgraded"] = True
            actions.append(f"automatically downgraded the model from {baseline_model} to {next_model}")
        if downgraded_effort and downgraded_effort != baseline_effort:
            result["effective_effort"] = downgraded_effort
            result["downgraded_from"] = baseline_effort
            result["auto_downgraded"] = True
            actions.append(f"reduced reasoning effort from {baseline_effort} to {downgraded_effort}")
        action_note = ", ".join(actions) if actions else "already at the lowest settings"
    else:
        sugg_parts: list[str] = []
        if next_model and next_model != baseline_model:
            sugg_parts.append(f"model {baseline_model} -> {next_model}")
        if downgraded_effort and downgraded_effort != baseline_effort:
            sugg_parts.append(f"reasoning effort {baseline_effort} -> {downgraded_effort}")
        action_note = (
            f"recommended downgrade ({', '.join(sugg_parts)}). Settings unchanged because auto_downgrade=false"
            if sugg_parts
            else "already at the lowest settings"
        )

    alt_note = f". Consider routing work to {' / '.join(alternatives)}" if alternatives else ""
    result["message"] = f"{reason_prefix}: {action_note}{alt_note}."
    return result


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_reset_timestamp(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        # Handle seconds vs milliseconds epoch
        ts = raw / 1000.0 if raw > 1e12 else float(raw)
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


# Checked first: a logged-in user hitting one of these must keep their card.
_TRANSIENT_ERROR_RE = re.compile(
    r"\b429\b|\b50[0234]\b|rate.?limit(?:ed|\s+(?:exceeded|reached))|too many requests|time(?:d)?.?out|network|connection|econn|"
    r"temporarily|unreachable|getaddrinfo|\bssl\b|\bdns\b",
    re.IGNORECASE,
)
_UNAUTHENTICATED_ERROR_RE = re.compile(
    r"not (?:logged|signed)[ -]?in|log[ -]?in required|unauthenticated|unauthorized|\b401\b|"
    r"(?:missing|no) (?:\w+ )?credentials?\b|(?:missing|no) (?:oauth|access|auth) token|"
    r"oauth (?:access )?token (?:is )?(?:missing|not found)|\b(?:sign|log)[ -]?in (?:to|with|first)\b|"
    r"please (?:sign|log)[ -]?in|authentication (?:failed|required)|invalid[ _]api[ _]key|未登录|请先登录",
    re.IGNORECASE,
)


def _is_unauthenticated_error(msg: str) -> bool:
    """True when an error text means "not logged in / bad credentials" rather than a transient failure."""
    text = str(msg or "")
    return not _TRANSIENT_ERROR_RE.search(text) and bool(_UNAUTHENTICATED_ERROR_RE.search(text))


def _failed_quota(source: str, error: str) -> dict[str, Any]:
    status = "unauthenticated" if _is_unauthenticated_error(error) else "error"
    return {"status": status, "source": source, "error": error}


def _normalize_window(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    used = (
        obj.get("usedPercent")
        if obj.get("usedPercent") is not None
        else obj.get("used_percent")
        if obj.get("used_percent") is not None
        else obj.get("utilization")
    )
    if used is None:
        return None
    try:
        raw_used = float(used)
        used_num = round(raw_used, 1)
    except (TypeError, ValueError):
        return None
    resets_raw = (
        obj.get("resetsAt")
        if obj.get("resetsAt") is not None
        else obj.get("resets_at")
        if obj.get("resets_at") is not None
        else obj.get("resetAt")
    )
    duration = obj.get("windowDurationMins") or obj.get("window_duration_mins")
    return {
        "used_percent": max(0.0, min(100.0, used_num)),
        "remaining_percent": round(max(0.0, 100.0 - used_num), 1),
        "exhausted": raw_used >= 100,
        "resets_at": _parse_reset_timestamp(resets_raw),
        "window_mins": duration,
    }


def _codex_windows(
    rate_result: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    """Return (bucket, five_hour, weekly) for the main Codex limit.

    The ``codex`` entry of ``rateLimitsByLimitId`` wins; other limit ids are separate quotas and are ignored.
    Windows are classified by duration, falling back to primary = 5h and secondary = weekly when it is absent.
    """
    buckets = rate_result.get("rateLimitsByLimitId")
    bucket = buckets.get("codex") if isinstance(buckets, dict) else None
    if not isinstance(bucket, dict):
        legacy = rate_result.get("rateLimits")
        bucket = legacy if isinstance(legacy, dict) else rate_result

    five_hour: dict[str, Any] | None = None
    weekly: dict[str, Any] | None = None
    for key, weekly_by_position in (("primary", False), ("secondary", True)):
        window = _normalize_window(bucket.get(key))
        if window is None:
            continue
        mins = window["window_mins"]
        if mins is None:
            if weekly_by_position:
                if weekly is None:
                    weekly = window
            else:
                if five_hour is None:
                    five_hour = window
        elif isinstance(mins, int) or (isinstance(mins, str) and mins.isdigit()):
            duration = int(mins)
            if duration == 300:
                five_hour = window
            elif duration == 10080:
                weekly = window
    return bucket, five_hour, weekly


def fetch_codex_quota(timeout_seconds: int = 12) -> dict[str, Any]:
    """Query official Codex 5h & weekly rate limits via `codex app-server --stdio`."""
    binary = find_executable("codex", "CODEX_BIN")
    if not binary:
        return {
            "status": "unavailable",
            "source": "codex app-server",
            "error": "Codex CLI not found.",
        }

    cmd = _build_windows_safe_cmd([binary, "app-server", "--stdio"])
    requests_payload = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "multi-agent-monitor", "version": "1.0.0"}},
            }
        )
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "method": "initialized"})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read"})
        + "\n"
    )

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=build_sanitized_subprocess_env(),
            start_new_session=os.name != "nt",
            **windows_no_window_kwargs(),
        )
        assert proc.stdin and proc.stdout
        proc.stdin.write(requests_payload)
        proc.stdin.flush()

        rate_result: dict[str, Any] | None = None
        rpc_error: str | None = None
        deadline = time.monotonic() + timeout_seconds

        def _read_loop() -> None:
            nonlocal rate_result, rpc_error
            assert proc.stdout
            for line in proc.stdout:
                stripped = line.strip()
                if not stripped.startswith("{"):
                    continue
                try:
                    msg = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if msg.get("id") == 2:
                    if "error" in msg:
                        rpc_error = str(msg["error"])
                    else:
                        rate_result = msg.get("result") or {}
                    break

        reader = threading.Thread(target=_read_loop, daemon=True)
        reader.start()
        reader.join(timeout=max(1.0, deadline - time.monotonic()))

        try:
            proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            _terminate_process_tree(proc)
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        if proc.stdout:
            try:
                proc.stdout.close()
            except (OSError, ValueError):
                pass
        if rpc_error:
            return _failed_quota("codex app-server", rpc_error)
        if not rate_result:
            return {
                "status": "error",
                "source": "codex app-server",
                "error": "Timed out waiting for account/rateLimits/read response.",
            }

        rl, five_hour, weekly = _codex_windows(rate_result)
        credits = rl.get("credits") if isinstance(rl.get("credits"), dict) else None
        return {
            "status": "ok",
            "source": "codex app-server",
            "plan_type": rl.get("planType") or rl.get("plan_type"),
            "five_hour": five_hour,
            "weekly": weekly,
            "credits": credits,
            "fetched_at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001
        return _failed_quota("codex app-server", str(exc))


_CLAUDE_REFRESH_LOCK = threading.Lock()
_CLAUDE_LAST_REFRESH_ATTEMPT: float = 0.0
_CLAUDE_REFRESH_COOLDOWN_SECONDS: float = 300.0


def _read_claude_oauth_info() -> tuple[str | None, str | None, bool]:
    """Read Claude Code OAuth accessToken, subscriptionType, and expiry flag from ~/.claude/.credentials.json."""
    cred_path = Path.home() / ".claude" / ".credentials.json"
    if not cred_path.exists():
        return None, None, False
    try:
        data = json.loads(cred_path.read_text(encoding="utf-8", errors="replace"))
        oauth = data.get("claudeAiOauth") or {}
        token = oauth.get("accessToken")
        sub_type = oauth.get("subscriptionType") or oauth.get("rateLimitTier")
        exp = oauth.get("expiresAt")
        is_expired = False
        if isinstance(exp, (int, float)):
            exp_sec = exp / 1000.0 if exp > 1e12 else float(exp)
            # Treat token as expired within 60s of expiry
            is_expired = time.time() >= (exp_sec - 60.0)
        valid_token = token if isinstance(token, str) and token.strip() else None
        return valid_token, sub_type, is_expired
    except (OSError, json.JSONDecodeError):
        return None, None, False


def _read_claude_oauth_token() -> tuple[str | None, str | None]:
    """Backward-compatible wrapper returning (accessToken, subscriptionType)."""
    token, sub_type, _ = _read_claude_oauth_info()
    return token, sub_type


def _claude_may_auth_without_token_file() -> bool:
    """True when a missing OAuth token does not prove Claude is logged out."""
    if any(
        os.environ.get(name, "").strip()
        for name in (
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "CLAUDE_CODE_OAUTH_TOKEN",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_VERTEX",
        )
    ):
        return True
    if sys.platform == "darwin":  # Claude Code keeps credentials in the Keychain there
        return True
    cred_path = Path.home() / ".claude" / ".credentials.json"
    try:
        json.loads(cred_path.read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return False
    except (OSError, json.JSONDecodeError):
        return True  # locked or half-written while the CLI rotates tokens
    return False


def _claude_auto_refresh_enabled() -> bool:
    """Read MULTI_AGENT_CLAUDE_AUTO_REFRESH; unset or unrecognized means on, except on macOS."""
    raw = os.environ.get("MULTI_AGENT_CLAUDE_AUTO_REFRESH", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return sys.platform != "darwin"


def _refresh_claude_oauth_via_cli(timeout_seconds: int = 20) -> bool:
    """Trigger a lightweight Haiku ping via Claude Code CLI so it refreshes its own OAuth accessToken."""
    global _CLAUDE_LAST_REFRESH_ATTEMPT
    if not _claude_auto_refresh_enabled():
        return False
    with _CLAUDE_REFRESH_LOCK:
        now = time.monotonic()
        if _CLAUDE_LAST_REFRESH_ATTEMPT > 0 and (now - _CLAUDE_LAST_REFRESH_ATTEMPT) < _CLAUDE_REFRESH_COOLDOWN_SECONDS:
            return False
        _CLAUDE_LAST_REFRESH_ATTEMPT = now

    binary = find_executable("claude", "CLAUDE_BIN")
    if not binary:
        return False

    cmd = _build_windows_safe_cmd(
        [binary, "-p", "ok", "--model", "haiku", "--effort", "low", "--output-format", "json"]
    )
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
            env=build_sanitized_subprocess_env(),
            **windows_no_window_kwargs(),
        )
        return res.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _scan_claude_local_usage() -> dict[str, Any]:
    """Fallback: aggregate local ~/.claude/projects/**/*.jsonl token usage in last 5h and 7d."""
    projects_dir = Path.home() / ".claude" / "projects"
    if not projects_dir.exists():
        return {"five_hour_tokens": 0, "weekly_tokens": 0, "sessions_scanned": 0}

    now = time.time()
    cutoff_5h = now - 5 * 3600
    cutoff_7d = now - 7 * 86400
    tok_5h = 0
    tok_7d = 0
    read_5h = read_7d = write_5h = write_7d = 0
    files_scanned = 0

    for path in projects_dir.rglob("*.jsonl"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime < cutoff_7d:
            continue
        files_scanned += 1
        try:
            with path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if '"usage"' not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    msg = rec.get("message")
                    usage = msg.get("usage") if isinstance(msg, dict) else rec.get("usage")
                    if not isinstance(usage, dict):
                        continue
                    ts_str = rec.get("timestamp")
                    rec_ts = mtime
                    if isinstance(ts_str, str):
                        try:
                            rec_ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()
                        except ValueError:
                            pass
                    if rec_ts < cutoff_7d:
                        continue
                    # Claude semantics: input_tokens excludes cache, so total input adds cache read + write.
                    norm = normalize_usage(usage, "claude")
                    tokens = norm["input_total"] + norm["output"]
                    tok_7d += tokens
                    read_7d += norm["input_cached"]
                    write_7d += norm["input_cache_write"]
                    if rec_ts >= cutoff_5h:
                        tok_5h += tokens
                        read_5h += norm["input_cached"]
                        write_5h += norm["input_cache_write"]
        except OSError:
            continue

    return {
        "five_hour_tokens": tok_5h,
        "weekly_tokens": tok_7d,
        # Totals above = input (incl. cache read/write) + output; the cache parts are broken out here.
        "five_hour_cache_read_tokens": read_5h,
        "weekly_cache_read_tokens": read_7d,
        "five_hour_cache_write_tokens": write_5h,
        "weekly_cache_write_tokens": write_7d,
        "sessions_scanned": files_scanned,
    }


def _request_claude_usage(token: str, timeout_seconds: int) -> dict[str, Any]:
    req = urllib.request.Request(
        url=CLAUDE_USAGE_URL,
        method="GET",
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "claude-code/2.1.341",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def fetch_claude_quota(timeout_seconds: int = 10) -> dict[str, Any]:
    """Fetch Claude 5h & 7d utilization via OAuth usage endpoint, auto-refreshing expired tokens via CLI."""
    token, sub_type, is_expired = _read_claude_oauth_info()
    local_stats = _scan_claude_local_usage()
    if not token:
        if not find_executable("claude", "CLAUDE_BIN"):
            status = "unavailable"
        elif _claude_may_auth_without_token_file():
            status = "local_only"
        else:
            status = "unauthenticated"
        return {
            "status": status,
            "source": "local_logs",
            "plan_type": sub_type,
            "five_hour": None,
            "weekly": None,
            "local_usage": local_stats,
            **({} if status == "local_only" else {"error": "Claude CLI not found." if status == "unavailable" else "Claude not logged in."}),
            "note": "No OAuth token found in ~/.claude/.credentials.json. Showing only local 5h/7d token counts.",
            "fetched_at": _now_iso(),
        }

    refreshed_this_call = False
    if is_expired:
        refreshed_this_call = _refresh_claude_oauth_via_cli()
        if refreshed_this_call:
            new_tok, new_sub, _ = _read_claude_oauth_info()
            if new_tok:
                token = new_tok
            if new_sub:
                sub_type = new_sub

    try:
        try:
            data = _request_claude_usage(token, timeout_seconds)
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and not refreshed_this_call and _refresh_claude_oauth_via_cli():
                new_tok, new_sub, _ = _read_claude_oauth_info()
                if new_tok:
                    token = new_tok
                if new_sub:
                    sub_type = new_sub
                data = _request_claude_usage(token, timeout_seconds)
            else:
                raise
        return {
            "status": "ok",
            "source": "anthropic_oauth_usage",
            "plan_type": sub_type,
            "five_hour": _normalize_window(data.get("five_hour")),
            "weekly": _normalize_window(data.get("seven_day")),
            "weekly_sonnet": _normalize_window(data.get("seven_day_sonnet")),
            "weekly_opus": _normalize_window(data.get("seven_day_opus")),
            "extra_usage": data.get("extra_usage"),
            "local_usage": local_stats,
            "fetched_at": _now_iso(),
        }
    except urllib.error.HTTPError as exc:
        err_msg = f"HTTP {exc.code}"
        if exc.code == 429:
            err_msg = "HTTP 429 (rate limited; using cached/local view)"
        elif exc.code == 401:
            err_msg = "HTTP 401 (the short-lived token expired and automatic renewal failed). Run claude in a terminal to sign in, then refresh."
        return {
            "status": "local_only",
            "source": "local_logs_fallback",
            "plan_type": sub_type,
            "five_hour": None,
            "weekly": None,
            "local_usage": local_stats,
            "error": err_msg,
            "fetched_at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "local_only",
            "source": "local_logs_fallback",
            "plan_type": sub_type,
            "five_hour": None,
            "weekly": None,
            "local_usage": local_stats,
            "error": str(exc),
            "fetched_at": _now_iso(),
        }


def fetch_deepseek_balance(timeout_seconds: int = 10) -> dict[str, Any]:
    """Fetch exact DeepSeek account balance via official GET /user/balance endpoint."""
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    base_url = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_DEEPSEEK_BASE_URL).strip()
    if not api_key:
        return {
            "status": "unavailable",
            "source": "deepseek_api",
            "error": "DEEPSEEK_API_KEY not configured.",
        }

    url = base_url.rstrip("/") + "/user/balance"
    req = urllib.request.Request(
        url=url,
        method="GET",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return {
            "status": "ok",
            "source": "deepseek_api",
            "is_available": bool(data.get("is_available")),
            "balances": data.get("balance_infos") or [],
            "default_model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
            "reasoner_model": os.environ.get("DEEPSEEK_REASONER_MODEL", "deepseek-reasoner"),
            "fetched_at": _now_iso(),
        }
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:240]
        status = "unauthenticated" if exc.code == 401 else "error"
        return {"status": status, "source": "deepseek_api", "error": f"HTTP {exc.code}: {err_body}"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "source": "deepseek_api", "error": str(exc)}


def _normalize_agy_bucket(bucket: Any) -> dict[str, Any] | None:
    if not isinstance(bucket, dict):
        return None
    frac = bucket.get("remaining_fraction")
    if frac is None:
        return None
    try:
        rem = round(max(0.0, min(100.0, float(frac) * 100.0)), 1)
    except (TypeError, ValueError):
        return None
    used = round(max(0.0, 100.0 - rem), 1)
    return {
        "used_percent": used,
        "remaining_percent": rem,
        "resets_at": _parse_reset_timestamp(bucket.get("reset_time")),
        "description": bucket.get("description"),
    }


def fetch_gemini_quota(timeout_seconds: int = 12) -> dict[str, Any]:
    """Query official Gemini (Antigravity) 5h & weekly limits via `agy usage --json`."""
    binary = find_executable("agy", "AGY_BIN")
    if not binary:
        return {
            "status": "unavailable",
            "source": "agy usage --json",
            "error": "agy CLI not found. Install the Antigravity CLI or set AGY_BIN in mcp_config.json.",
        }

    cmd = _build_windows_safe_cmd([binary, "usage", "--json"])
    try:
        res = run_no_child_subprocess(cmd, timeout=timeout_seconds)
        raw = (res.stdout or "").strip()
        if not raw:
            return _failed_quota("agy usage --json", (res.stderr or "").strip() or f"agy exited with {res.returncode}")

        data: dict[str, Any] | None = None
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            for line in reversed(raw.splitlines()):
                stripped = line.strip()
                if stripped.startswith("{") and stripped.endswith("}"):
                    try:
                        parsed = json.loads(stripped)
                        if isinstance(parsed, dict):
                            data = parsed
                            break
                    except json.JSONDecodeError:
                        continue

        if not data:
            detail = f"{(res.stderr or '').strip()} {raw[:200]}".strip()
            return _failed_quota("agy usage --json", f"Failed to parse JSON from agy usage: {detail}")

        groups = ((data.get("command") or {}).get("data") or {}).get("groups") or []
        gemini_group: dict[str, Any] | None = None
        third_party_group: dict[str, Any] | None = None

        for grp in groups:
            if not isinstance(grp, dict):
                continue
            name_lower = str(grp.get("name") or "").lower()
            if "gemini" in name_lower and gemini_group is None:
                gemini_group = grp
            elif ("claude" in name_lower or "gpt" in name_lower) and third_party_group is None:
                third_party_group = grp

        if gemini_group is None and groups:
            gemini_group = groups[0] if isinstance(groups[0], dict) else None

        five_hour = None
        weekly = None
        for b in (gemini_group or {}).get("buckets") or []:
            if not isinstance(b, dict):
                continue
            win = str(b.get("window") or "").lower()
            bid = str(b.get("id") or "").lower()
            if win == "5h" or "5h" in bid:
                five_hour = _normalize_agy_bucket(b)
            elif win == "weekly" or "weekly" in bid:
                weekly = _normalize_agy_bucket(b)

        tp_5h = None
        tp_weekly = None
        for b in (third_party_group or {}).get("buckets") or []:
            if not isinstance(b, dict):
                continue
            win = str(b.get("window") or "").lower()
            if win == "5h":
                tp_5h = _normalize_agy_bucket(b)
            elif win == "weekly":
                tp_weekly = _normalize_agy_bucket(b)

        if not groups:
            # No quota groups at all: the payload / stderr may be explaining that nobody is signed in.
            failed = _failed_quota("agy usage --json", f"{(res.stderr or '').strip()} {raw[:400]}".strip())
            if failed["status"] == "unauthenticated":
                return failed

        return {
            "status": "ok" if (five_hour or weekly) else "error",
            "source": "agy usage --json",
            "plan_type": "Antigravity",
            "five_hour": five_hour,
            "weekly": weekly,
            "third_party_5h": tp_5h,
            "third_party_weekly": tp_weekly,
            "models_note": (gemini_group or {}).get("description"),
            "fetched_at": _now_iso(),
        }
    except subprocess.TimeoutExpired:
        return {"status": "error", "source": "agy usage --json", "error": f"agy usage timed out after {timeout_seconds}s"}
    except Exception as exc:  # noqa: BLE001
        return _failed_quota("agy usage --json", str(exc))


_COLAB_SOURCE = "colab usage"
_COLAB_NUMBER = r"(-?\d[\d,]*(?:\.\d+)?)"
_COLAB_FIELDS = {
    "balance": re.compile(rf"^\s*Current balance:\s*{_COLAB_NUMBER}\s*compute units\s*$", re.MULTILINE),
    "usage_rate_per_hr": re.compile(rf"^\s*Usage rate:\s*{_COLAB_NUMBER}\s*/\s*hr\s*$", re.MULTILINE),
    "active_assignments": re.compile(r"^\s*Active assignments:\s*(\d+)\s*$", re.MULTILINE),
}


def fetch_colab_usage(timeout_seconds: float = 10) -> dict[str, Any]:
    """Read the Colab CU balance via the read-only ``colab usage`` command. Never raises.

    A tree-killing ``Popen`` is used rather than ``run_no_child_subprocess``: Python console-script launchers need a
    child interpreter, and a timeout must also reap that child or it keeps the pipes open.
    """
    try:
        binary = find_executable("colab", "COLAB_BIN")
        if not binary:
            return {"status": "unavailable", "source": _COLAB_SOURCE, "error": "Colab CLI not found."}
        proc = subprocess.Popen(
            _build_windows_safe_cmd([binary, "usage"]),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=os.name != "nt",
            **windows_no_window_kwargs(),
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            _terminate_process_tree(proc)
            proc.communicate(timeout=2.0)
            return {"status": "error", "source": _COLAB_SOURCE, "error": f"colab usage timed out after {timeout_seconds}s"}
        if proc.returncode != 0:
            detail = (stderr or stdout or "").strip()[-240:]
            return _failed_quota(_COLAB_SOURCE, f"colab usage exited with {proc.returncode}: {detail}")
        matches = {key: pattern.search(stdout or "") for key, pattern in _COLAB_FIELDS.items()}
        if not all(matches.values()):
            return _failed_quota(_COLAB_SOURCE, f"Unrecognized colab usage output: {(stdout or stderr or '').strip()[:240]}")
        balance, rate, assignments = (float(matches[key].group(1).replace(",", "")) for key in _COLAB_FIELDS)
        return {
            "status": "ok",
            "source": _COLAB_SOURCE,
            "balance": balance,
            "usage_rate_per_hr": rate,
            "active_assignments": int(assignments),
            "burning": assignments > 0 or rate > 0,
            "fetched_at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001 - an optional probe must never break the worker quota collectors
        return {"status": "error", "source": _COLAB_SOURCE, "error": str(exc)}


def _reset_epoch(resets_at: Any) -> float | None:
    if not isinstance(resets_at, str) or not resets_at:
        return None
    try:
        return datetime.fromisoformat(resets_at.replace("Z", "+00:00")).timestamp()
    except (OSError, OverflowError, ValueError):
        return None


def _is_reset_passed(resets_at: str | None, now_ts: float | None = None) -> bool:
    reset_ts = _reset_epoch(resets_at)
    if reset_ts is None:
        return False
    current = now_ts if now_ts is not None else time.time()
    return current >= reset_ts


def is_worker_reset_passed(worker_info: dict[str, Any] | None, now_ts: float | None = None) -> bool:
    """Return True if a cached worker's 5h or weekly reset timestamp has already elapsed."""
    if not isinstance(worker_info, dict) or worker_info.get("status") != "ok":
        return False
    for key in ("five_hour", "weekly"):
        win = worker_info.get(key)
        if isinstance(win, dict) and _is_reset_passed(win.get("resets_at"), now_ts=now_ts):
            return True
    return False


def _is_definitively_signed_out(info: dict[str, Any]) -> bool:
    """Not installed or no credentials at all (an HTTP 401 from an existing token may still recover)."""
    return info.get("status") in ("unavailable", "unauthenticated") and info.get("source") == "local_logs"


class QuotaService:
    """Thread-safe cached aggregator for Codex, Claude, DeepSeek, and Gemini quotas plus the Colab CU snapshot."""

    def __init__(
        self,
        ttl_seconds: int = 90,
        min_force_interval: int = 20,
        gemini_ttl_seconds: int | None = None,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.min_force_interval = min_force_interval
        if gemini_ttl_seconds is not None:
            self.gemini_ttl_seconds = max(ttl_seconds, int(gemini_ttl_seconds))
        else:
            env_gttl = os.environ.get("GEMINI_QUOTA_TTL_SECONDS", "").strip()
            try:
                parsed_gttl = int(env_gttl) if env_gttl else 600
            except ValueError:
                parsed_gttl = 600
            self.gemini_ttl_seconds = max(ttl_seconds, parsed_gttl)
        self._lock = threading.RLock()
        self._cache: dict[str, Any] | None = None
        self._last_fetch: float = 0.0
        self._gemini_last_fetch: float = 0.0
        self._worker_last_fetch: dict[str, float] = {}
        # Monotonic time at which the fetch that produced each cached worker entry *started*. A slower refresh that
        # started earlier must never overwrite a newer single-worker refresh result that landed in the meantime.
        self._worker_fetch_started: dict[str, float] = {}
        self._inflight: threading.Event | None = None
        self._worker_inflight: dict[str, threading.Event] = {}

    def get_cached_quotas(self) -> dict[str, Any] | None:
        """Return cached quota snapshot immediately without blocking on network/subprocesses."""
        with self._lock:
            if self._cache is None:
                return None
            age = time.monotonic() - self._last_fetch
            return {**self._cache, "cached": True, "cache_age_seconds": round(age, 1)}

    def refresh_worker_quota(self, worker: str, timeout_seconds: int = 5) -> dict[str, Any] | None:
        """Fast single-worker refresh (~0.2-0.5s) used when reset time elapsed or low-quota cache expired."""
        w = worker.strip().lower()
        if w not in ("claude", "codex", "deepseek", "gemini"):
            return self.get_cached_quotas()

        inflight_ev: threading.Event | None = None
        while True:
            wait_ev: threading.Event | None = None
            with self._lock:
                # Short per-worker dedup cooldown (8s) so parallel burst dispatches don't hammer the API
                last_w = max(self._last_fetch, self._worker_last_fetch.get(w, 0.0))
                existing_info = (self._cache or {}).get(w)
                if (
                    self._cache is not None
                    and isinstance(existing_info, dict)
                    and (time.monotonic() - last_w) < 8.0
                    and not is_worker_reset_passed(existing_info)
                ):
                    return self.get_cached_quotas()
                if w in self._worker_inflight:
                    wait_ev = self._worker_inflight[w]
                else:
                    inflight_ev = threading.Event()
                    self._worker_inflight[w] = inflight_ev
                    break
            wait_ev.wait(timeout=float(timeout_seconds) + 2.0)
            return self.get_cached_quotas()

        try:
            fetch_started = time.monotonic()
            if w == "gemini":
                fresh = fetch_gemini_quota(timeout_seconds=timeout_seconds)
            elif w == "claude":
                fresh = fetch_claude_quota(timeout_seconds=timeout_seconds)
            elif w == "codex":
                fresh = fetch_codex_quota(timeout_seconds=timeout_seconds)
            else:
                fresh = fetch_deepseek_balance(timeout_seconds=timeout_seconds)

            with self._lock:
                if self._worker_fetch_started.get(w, float("-inf")) > fetch_started and self._cache is not None:
                    # A refresh that started after us already landed; our result is older -> keep the newer one.
                    return self.get_cached_quotas()
                base = dict(self._cache) if self._cache else {}
                prev_w = base.get(w) if isinstance(base.get(w), dict) else None
                # Keep previous Claude OAuth window on temporary 429 ONLY if its reset time hasn't passed
                if (
                    w == "claude"
                    and fresh.get("status") != "ok"
                    and not _is_definitively_signed_out(fresh)
                    and isinstance(prev_w, dict)
                    and prev_w.get("status") == "ok"
                    and not is_worker_reset_passed(prev_w)
                ):
                    fresh = {
                        **prev_w,
                        "stale_note": f"Using the last successful cached result (latest request: {fresh.get('error', 'rate limited')})",
                        "local_usage": fresh.get("local_usage"),
                    }
                base[w] = fresh
                base["updated_at"] = _now_iso()
                self._cache = base
                self._worker_last_fetch[w] = time.monotonic()
                self._worker_fetch_started[w] = fetch_started
                if w == "gemini":
                    self._gemini_last_fetch = self._worker_last_fetch[w]
                return {**base, "cached": False, "cache_age_seconds": 0.0}
        finally:
            with self._lock:
                if self._worker_inflight.get(w) is inflight_ev:
                    self._worker_inflight.pop(w, None)
            if inflight_ev is not None:
                inflight_ev.set()

    def get_quotas_for_worker(self, worker: str, timeout_seconds: int = 5) -> dict[str, Any] | None:
        """Smart pre-dispatch quota check: 0ms when healthy & fresh; fast single-worker sync refresh on reset/stale-low."""
        w = worker.strip().lower()
        with self._lock:
            cache = dict(self._cache) if self._cache is not None else None
            last_w = max(self._last_fetch, self._worker_last_fetch.get(w, 0.0))
            age = (time.monotonic() - last_w) if last_w > 0 else float("inf")

        if cache is None or not isinstance(cache.get(w), dict):
            return self.refresh_worker_quota(w, timeout_seconds=timeout_seconds)

        worker_info = cache.get(w)
        reset_passed = is_worker_reset_passed(worker_info)
        was_low = evaluate_worker_quota(cache, worker=w, auto_downgrade=False).get("level") in ("warning", "critical")

        # Immediately refresh the single target worker when 5h/7d reset passed OR when a low-quota cache expired
        if reset_passed or (was_low and age >= self.ttl_seconds):
            return self.refresh_worker_quota(w, timeout_seconds=timeout_seconds)

        # Healthy & stale -> 0ms return + background refresh
        if age >= self.ttl_seconds:
            self.trigger_background_refresh()
        return {**cache, "cached": True, "cache_age_seconds": round(age, 1)}

    def trigger_background_refresh(self) -> None:
        """Refresh expired/empty quota cache asynchronously without blocking the caller."""
        with self._lock:
            if self._inflight is not None:
                return
            if self._cache is not None and (time.monotonic() - self._last_fetch) < self.ttl_seconds:
                return

        def _bg() -> None:
            try:
                self.get_quotas(force_refresh=False)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_bg, name="quota-bg-refresh", daemon=True).start()

    def get_quotas(self, force_refresh: bool = False) -> dict[str, Any]:
        inflight_event: threading.Event | None = None
        while True:
            wait_event: threading.Event | None = None
            with self._lock:
                now = time.monotonic()
                age = now - self._last_fetch
                if self._cache is not None:
                    if not force_refresh and age < self.ttl_seconds:
                        return {**self._cache, "cached": True, "cache_age_seconds": round(age, 1)}
                    if force_refresh and age < self.min_force_interval:
                        return {
                            **self._cache,
                            "cached": True,
                            "cache_age_seconds": round(age, 1),
                            "cooldown_note": f"To avoid rate limits, wait {int(self.min_force_interval - age) + 1}s before forcing another refresh.",
                        }
                if self._inflight is not None:
                    wait_event = self._inflight
                else:
                    inflight_event = threading.Event()
                    self._inflight = inflight_event
                    break

            # Another caller is already fetching fresh quotas; wait and reuse its result.
            wait_event.wait(timeout=20.0)
            with self._lock:
                if self._cache is not None:
                    age = time.monotonic() - self._last_fetch
                    return {**self._cache, "cached": True, "cache_age_seconds": round(age, 1)}

        try:
            full_started = time.monotonic()
            with self._lock:
                prev_gemini = (self._cache or {}).get("gemini") if self._cache else None
                gemini_age = (
                    (time.monotonic() - self._gemini_last_fetch)
                    if self._gemini_last_fetch > 0
                    else float("inf")
                )
            reuse_gemini = (
                not force_refresh
                and isinstance(prev_gemini, dict)
                and prev_gemini.get("status") == "ok"
                and gemini_age < self.gemini_ttl_seconds
                and not is_worker_reset_passed(prev_gemini)
            )

            # Fetch providers in parallel outside the lock (skip spawning agy CLI when its longer TTL is still fresh)
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
                f_gemini = None if reuse_gemini else pool.submit(fetch_gemini_quota)
                f_codex = pool.submit(fetch_codex_quota)
                f_claude = pool.submit(fetch_claude_quota)
                f_deepseek = pool.submit(fetch_deepseek_balance)
                f_colab = pool.submit(fetch_colab_usage)
                gemini_data = dict(prev_gemini) if reuse_gemini and isinstance(prev_gemini, dict) else f_gemini.result()
                codex_data = f_codex.result()
                claude_data = f_claude.result()
                deepseek_data = f_deepseek.result()
                colab_data = f_colab.result()

            # If Claude temporarily hit 429 but previous cache had valid OAuth windows, keep previous OAuth numbers with a note
            with self._lock:
                prev_claude = (self._cache or {}).get("claude") if self._cache else None
                if (
                    claude_data.get("status") != "ok"
                    and not _is_definitively_signed_out(claude_data)
                    and isinstance(prev_claude, dict)
                    and prev_claude.get("status") == "ok"
                    and not is_worker_reset_passed(prev_claude)
                ):
                    claude_data = {
                        **prev_claude,
                        "stale_note": f"Using the last successful cached result (latest request: {claude_data.get('error', 'rate limited')})",
                        "local_usage": claude_data.get("local_usage"),
                    }

                fresh_by_worker = {"codex": codex_data, "claude": claude_data, "deepseek": deepseek_data}
                current = self._cache or {}
                now_mono = time.monotonic()
                result = {}
                if reuse_gemini:
                    result["gemini"] = current.get("gemini", gemini_data)
                else:
                    fresh_by_worker["gemini"] = gemini_data
                for wk, fresh_data in fresh_by_worker.items():
                    newer = self._worker_fetch_started.get(wk, float("-inf")) > full_started
                    if newer and isinstance(current.get(wk), dict):
                        # A single-worker refresh started after this full refresh and already landed: keep it.
                        result[wk] = current[wk]
                    else:
                        result[wk] = fresh_data
                        self._worker_last_fetch[wk] = now_mono
                        self._worker_fetch_started[wk] = full_started
                        if wk == "gemini":
                            self._gemini_last_fetch = now_mono
                result["colab"] = colab_data
                result.update({"updated_at": _now_iso(), "cached": False, "cache_age_seconds": 0.0})
                self._cache = result
                self._last_fetch = now_mono
                return dict(result)
        finally:
            with self._lock:
                if self._inflight is inflight_event:
                    self._inflight = None
            if inflight_event is not None:
                inflight_event.set()
