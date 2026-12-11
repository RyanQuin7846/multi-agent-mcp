"""Real-time quota & balance collectors for Codex (5h/weekly), Claude (5h/weekly), and DeepSeek (balance).

All collectors are cached, thread-safe, zero-dependency, and consume zero LLM tokens.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .workers.base import _build_windows_safe_cmd, find_executable


DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage"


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
        used_num = round(float(used), 1)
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
        "resets_at": _parse_reset_timestamp(resets_raw),
        "window_mins": duration,
    }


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
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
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
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()

        if rpc_error:
            return {"status": "error", "source": "codex app-server", "error": rpc_error}
        if not rate_result:
            return {
                "status": "error",
                "source": "codex app-server",
                "error": "Timed out waiting for account/rateLimits/read response.",
            }

        rl = rate_result.get("rateLimits") if isinstance(rate_result.get("rateLimits"), dict) else rate_result
        primary = _normalize_window(rl.get("primary"))
        secondary = _normalize_window(rl.get("secondary"))

        # Check buckets if primary/secondary live under rateLimitsByLimitId
        if not primary and isinstance(rate_result.get("rateLimitsByLimitId"), dict):
            for bucket in rate_result["rateLimitsByLimitId"].values():
                if isinstance(bucket, dict) and (bucket.get("primary") or bucket.get("secondary")):
                    rl = bucket
                    primary = _normalize_window(bucket.get("primary"))
                    secondary = _normalize_window(bucket.get("secondary"))
                    break

        credits = rl.get("credits") if isinstance(rl.get("credits"), dict) else None
        return {
            "status": "ok",
            "source": "codex app-server",
            "plan_type": rl.get("planType") or rl.get("plan_type"),
            "five_hour": primary,
            "weekly": secondary,
            "credits": credits,
            "fetched_at": _now_iso(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "source": "codex app-server", "error": str(exc)}


def _read_claude_oauth_token() -> tuple[str | None, str | None]:
    """Read Claude Code OAuth accessToken & subscriptionType from ~/.claude/.credentials.json."""
    cred_path = Path.home() / ".claude" / ".credentials.json"
    if not cred_path.exists():
        return None, None
    try:
        data = json.loads(cred_path.read_text(encoding="utf-8", errors="replace"))
        oauth = data.get("claudeAiOauth") or {}
        token = oauth.get("accessToken")
        sub_type = oauth.get("subscriptionType") or oauth.get("rateLimitTier")
        return (token if isinstance(token, str) and token.strip() else None), sub_type
    except (OSError, json.JSONDecodeError):
        return None, None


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
                    tokens = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
                    tok_7d += tokens
                    if rec_ts >= cutoff_5h:
                        tok_5h += tokens
        except OSError:
            continue

    return {
        "five_hour_tokens": tok_5h,
        "weekly_tokens": tok_7d,
        "sessions_scanned": files_scanned,
    }


def fetch_claude_quota(timeout_seconds: int = 10) -> dict[str, Any]:
    """Fetch Claude 5h & 7d utilization via OAuth usage endpoint, with local log fallback."""
    token, sub_type = _read_claude_oauth_token()
    local_stats = _scan_claude_local_usage()
    if not token:
        return {
            "status": "local_only",
            "source": "local_logs",
            "plan_type": sub_type,
            "five_hour": None,
            "weekly": None,
            "local_usage": local_stats,
            "note": "未在 ~/.claude/.credentials.json 找到 OAuth Token，仅展示本地 5h/7d Token 统计。",
            "fetched_at": _now_iso(),
        }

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
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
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
        return {"status": "error", "source": "deepseek_api", "error": f"HTTP {exc.code}: {err_body}"}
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
            "error": "未找到 agy CLI。请运行 `irm https://antigravity.google/cli/install.ps1 | iex` 安装或在 mcp_config.json 设置 AGY_BIN。",
        }

    cmd = _build_windows_safe_cmd([binary, "usage", "--json"])
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
        raw = (res.stdout or "").strip()
        if not raw:
            return {
                "status": "error",
                "source": "agy usage --json",
                "error": (res.stderr or "").strip() or f"agy exited with {res.returncode}",
            }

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
            return {
                "status": "error",
                "source": "agy usage --json",
                "error": f"Failed to parse JSON from agy usage: {raw[:200]}",
            }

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
        return {"status": "error", "source": "agy usage --json", "error": str(exc)}


class QuotaService:
    """Thread-safe cached aggregator for Codex, Claude, and DeepSeek quotas."""

    def __init__(self, ttl_seconds: int = 90, min_force_interval: int = 20) -> None:
        self.ttl_seconds = ttl_seconds
        self.min_force_interval = min_force_interval
        self._lock = threading.RLock()
        self._cache: dict[str, Any] | None = None
        self._last_fetch: float = 0.0

    def get_quotas(self, force_refresh: bool = False) -> dict[str, Any]:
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
                        "cooldown_note": f"为防止触发官方频率限制，请 {int(self.min_force_interval - age) + 1}s 后再强制刷新。",
                    }

        # Fetch all 4 providers in parallel outside the lock
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            f_gemini = pool.submit(fetch_gemini_quota)
            f_codex = pool.submit(fetch_codex_quota)
            f_claude = pool.submit(fetch_claude_quota)
            f_deepseek = pool.submit(fetch_deepseek_balance)
            gemini_data = f_gemini.result()
            codex_data = f_codex.result()
            claude_data = f_claude.result()
            deepseek_data = f_deepseek.result()

        # If Claude temporarily hit 429 but previous cache had valid OAuth windows, keep previous OAuth numbers with a note
        with self._lock:
            prev_claude = (self._cache or {}).get("claude") if self._cache else None
            if (
                claude_data.get("status") != "ok"
                and isinstance(prev_claude, dict)
                and prev_claude.get("status") == "ok"
            ):
                claude_data = {
                    **prev_claude,
                    "stale_note": f"沿用上次成功缓存（本次请求：{claude_data.get('error', 'rate limited')}）",
                    "local_usage": claude_data.get("local_usage"),
                }

            result = {
                "gemini": gemini_data,
                "codex": codex_data,
                "claude": claude_data,
                "deepseek": deepseek_data,
                "updated_at": _now_iso(),
                "cached": False,
                "cache_age_seconds": 0.0,
            }
            self._cache = result
            self._last_fetch = time.monotonic()
            return dict(result)
