"""Read-only role defaults. MULTI_AGENT_PRESETS_FILE maps roles to partial overrides."""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import quota
from .credentials import _redact_credentials


BUILTIN_PRESETS = {
    "architect": {
        "worker": "claude", "tier": "S3", "sandbox_mode": "workspace-write",
        "preamble": "Design a solution and write the report to .agent/reports/ by convention. The software does not enforce this.",
    },
    "implementer": {
        "worker": "codex", "tier": "S2", "sandbox_mode": "workspace-write",
        "preamble": "Implement the authorized changes, run the acceptance commands, and report the results.",
    },
    "reviewer": {
        "worker": "claude", "tier": "S2", "sandbox_mode": "read-only",
        "preamble": "Prefer a different worker provider from the implementer. Assume the implementation has defects. Support findings with file:line references or command output. Label unsupported claims GUESS.",
    },
    "scout": {
        "worker": "deepseek", "tier": "S1", "sandbox_mode": "read-only",
        "preamble": "Search in read-only mode and report relevant paths and evidence.",
    },
}

_FIELDS = {"worker", "tier", "sandbox_mode", "preamble"}
_WORKERS = ("claude", "codex", "deepseek", "gemini")
_TIERS = ("S1", "S2", "S3")


def resolve_tier(worker: str, tier: str) -> tuple[str, str]:
    """Start at quota's S3 and apply its warning (S2) or critical (S1) step."""
    if worker not in _WORKERS or tier not in _TIERS:
        raise ValueError("Unknown worker or tier")
    ladder = quota._MODEL_DOWNGRADE_STEP[worker]
    # Codex and Gemini list the preferred generation first. Claude starts at the
    # intermediate rung, and DeepSeek uses the floor model at every effort.
    if worker in ("codex", "gemini"):
        model = next(iter(ladder))
    elif worker == "claude":
        model = next(name for name in ladder.values() if name in ladder)
    else:
        model = next(iter(ladder.values()))
    effort = "max" if worker == "deepseek" else "high"
    if tier == "S3":
        return model, effort
    level = "warning" if tier == "S2" else "critical"
    lower, reduced = quota._resolve_tier_downgrade(worker, model, effort, level)
    return lower or model, reduced or effort


def _read_overrides(path: str) -> dict[str, dict[str, str]]:
    overrides = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(overrides, dict) or overrides.keys() - BUILTIN_PRESETS.keys():
        raise ValueError("expected an object keyed by built-in role")
    for role, fields in overrides.items():
        if not isinstance(fields, dict) or fields.keys() - _FIELDS:
            raise ValueError(f"{role}: expected only worker, tier, sandbox_mode or preamble")
        if not all(isinstance(value, str) for value in fields.values()):
            raise ValueError(f"{role}: fields must be strings")
        preset = BUILTIN_PRESETS[role] | fields
        if preset["worker"] not in _WORKERS or preset["tier"] not in _TIERS:
            raise ValueError(f"{role}: invalid worker or tier")
        # Full access requires an explicit dispatch argument.
        modes = ("read-only",) if role in ("reviewer", "scout") else ("read-only", "workspace-write")
        if preset["sandbox_mode"] not in modes:
            raise ValueError(f"{role}: sandbox_mode must be {' or '.join(modes)}")
        preset["preamble"].encode("utf-8")  # Reject unpaired JSON surrogates.
    return overrides


def load_presets() -> tuple[dict[str, dict[str, str]], list[str]]:
    """Validate the whole override file before applying any of its fields."""
    path = os.environ.get("MULTI_AGENT_PRESETS_FILE")
    overrides = {}
    warnings = []
    if path is not None:
        try:
            overrides = _read_overrides(path)
        except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
            warnings.append("Cannot read MULTI_AGENT_PRESETS_FILE as JSON. Using built-in presets.")
        except ValueError as exc:
            warnings.append(f"Invalid MULTI_AGENT_PRESETS_FILE ({exc}). Using built-in presets.")

    presets = {}
    for role, defaults in BUILTIN_PRESETS.items():
        preset = defaults | overrides.get(role, {})
        preset["preamble"] = _redact_credentials(preset["preamble"])[:600]
        preset["model"], preset["reasoning_effort"] = resolve_tier(preset["worker"], preset["tier"])
        presets[role] = preset
    return presets, warnings
