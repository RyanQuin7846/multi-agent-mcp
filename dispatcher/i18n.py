"""Locale selection for monitor defaults and worker reports."""

import os
import re


def normalize_locale(value: str | None) -> str | None:
    match = re.fullmatch(r"(en|zh|ja)(?:[-_][a-z0-9]{1,8})*", (value or "").strip(), re.I)
    return match[1].lower() if match else None


def get_locale() -> str:
    return normalize_locale(os.getenv("MULTI_AGENT_LOCALE")) or "en"


def get_report_locale() -> str:
    return (normalize_locale(os.getenv("MULTI_AGENT_REPORT_LOCALE"))
            or normalize_locale(os.getenv("MULTI_AGENT_LOCALE")) or "zh")


_CATALOG = {
    "benchmark.candidate_label": {
        "en": "[Blind candidate {number}] {title}",
        "zh": "[盲测候选 {number}] {title}",
        "ja": "[ブラインドテスト候補 {number}] {title}",
    },
    "benchmark.judge_label": {
        "en": "[Blind judge] {title}",
        "zh": "[盲测评委] {title}",
        "ja": "[ブラインドテスト審査員] {title}",
    },
    "benchmark.language": {"en": "English", "zh": "Simplified Chinese", "ja": "Japanese"},
}


def t(key: str, locale: str | None = None, **kwargs) -> str:
    return _CATALOG[key][normalize_locale(locale) or get_locale()].format(**kwargs)
