"""Canonical task title formatting (``MMDD｜类型｜主题``) for dispatched worker tasks.

Rules enforced:
- ``MMDD``: 4-digit month/day derived strictly from the dispatch timestamp (``created_at``)
  converted to the user's timezone (``MULTI_AGENT_TZ`` / ``DISPATCH_TZ`` if set, else host
  local timezone; never ``updated_at``).
- ``类型``: one of ``功能、设计、修复、优化、发布、探索、文档、研究``, resolved on overlap
  with priority ``修复＞发布＞功能＞优化＞设计＞文档＞研究＞探索``.
- ``主题``: 4-14 Chinese chars (or <= 24 mixed CJK/ASCII chars), core keyword first,
  without redundant project name, ``｜``, ``|``, newlines, or redundant punctuation.
- Separator: full-width vertical bar ``｜`` with no spaces on either side.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


TITLE_SEPARATOR = "｜"

VALID_TASK_TYPES: tuple[str, ...] = (
    "功能",
    "设计",
    "修复",
    "优化",
    "发布",
    "探索",
    "文档",
    "研究",
)

# Priority order when multiple intents overlap.
TASK_TYPE_PRIORITY: tuple[str, ...] = (
    "修复",
    "发布",
    "功能",
    "优化",
    "设计",
    "文档",
    "研究",
    "探索",
)

MIN_TOPIC_LEN = 4
MAX_CJK_TOPIC_LEN = 14
MAX_MIXED_TOPIC_LEN = 24

# Ordered strictly by TASK_TYPE_PRIORITY.
_TYPE_KEYWORDS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "修复",
        ("修复", "排错", "报错", "崩溃", "缺陷", "故障", "异常", "修补", "闪退", "死锁", "回归"),
        ("fix", "bug", "bugfix", "hotfix", "patch", "error", "crash", "fail", "failing", "debug", "broken", "regression"),
    ),
    (
        "发布",
        ("发布", "发版", "部署", "打包", "构建", "安装", "上线"),
        ("release", "deploy", "publish", "build", "package", "install", "ship", "rollout"),
    ),
    (
        "功能",
        ("新增", "实现", "添加", "支持", "开发", "功能", "接入", "扩展"),
        ("feat", "feature", "add", "implement", "create", "support", "integrate"),
    ),
    (
        "优化",
        ("优化", "重构", "性能", "提速", "润色", "精简", "提示词", "瘦身", "清理", "整理"),
        ("optimize", "refactor", "perf", "performance", "polish", "improve", "simplify", "slim", "cleanup", "prompt"),
    ),
    (
        "设计",
        ("设计", "架构", "方案", "契约", "规划", "蓝图", "接口定义", "数据结构"),
        ("design", "arch", "architecture", "plan", "spec", "contract", "schema", "rfc", "blueprint"),
    ),
    (
        "文档",
        ("文档", "说明", "注释", "手册", "指南", "纪要", "汇报", "教程"),
        ("doc", "docs", "readme", "changelog", "guide", "manual", "documentation", "comment"),
    ),
    (
        "研究",
        ("研究", "分析", "审计", "审阅", "审校", "评审", "复检", "盲测", "对比", "实验", "核查", "评估", "红队", "检查"),
        ("research", "analyze", "analysis", "audit", "review", "benchmark", "eval", "evaluate", "inspect", "compare", "experiment"),
    ),
    (
        "探索",
        ("探索", "调研", "试探", "摸底", "原型", "可行性"),
        ("explore", "investigate", "probe", "prototype", "spike", "survey", "feasibility"),
    ),
)

# Use ASCII word boundaries so CJK-adjacent English (e.g. "请fix登录超时", "分析error日志") still matches,
# while substrings inside larger ASCII words (e.g. "prefix") do not.
_EN_KEYWORD_PATTERNS: tuple[tuple[str, tuple[str, ...], re.Pattern[str]], ...] = tuple(
    (
        t_name,
        zh_words,
        re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(w) for w in en_words) + r")(?![A-Za-z0-9_])", re.IGNORECASE),
    )
    for t_name, zh_words, en_words in _TYPE_KEYWORDS
)

_SEP_SPLIT_RE = re.compile(r"\s*[｜|]\s*")
_MMDD_RE = re.compile(r"^\d{4}$")
_BRACKET_RE = re.compile(r"[\[\]【】]")
_WHITESPACE_RE = re.compile(r"\s+")
_ASCII_ALNUM_RE = re.compile(r"[A-Za-z0-9]")
_INNER_FORBIDDEN_RE = re.compile(r"[｜|\r\n\t]+")
_INNER_REDUNDANT_PUNCT_RE = re.compile(r"[!！?？。，,；;：:~`]+")
_EDGE_PUNCT = " \t\r\n.,，。:：;；!！?？-—_/\\\"'“”‘’()（）<>《》·•~`|" + TITLE_SEPARATOR
_TRAILING_DANGLING_PUNCT = " \t.,，。:：;；!！?？-—_/\\\"'“”‘’([{（《·•~`+"

_BENCH_CANDIDATE_RE = re.compile(r"^\[盲测候选\s*(\d+)\]\s*(.*)$")
_BENCH_JUDGE_RE = re.compile(r"^\[盲测评委\]\s*(.*)$")


def _is_cjk_char(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2A6DF
        or 0x2A700 <= code <= 0x2EBEF
    )


def _is_cjk_only(text: str) -> bool:
    """True when text contains no ASCII letters/digits (e.g. pure Chinese, including CJK extensions or spaces)."""
    return bool(text) and not _ASCII_ALNUM_RE.search(text)


def _resolve_user_tz(explicit_tz: tzinfo | None = None) -> tzinfo | None:
    if explicit_tz is not None:
        return explicit_tz
    tz_name = (os.environ.get("MULTI_AGENT_TZ") or os.environ.get("DISPATCH_TZ") or "").strip()
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return None


def format_dispatch_mmdd(created_at: float | int | None = None, *, tz: tzinfo | None = None) -> str:
    """Format dispatch timestamp as 4-digit ``MMDD`` in the user's timezone (or host local timezone)."""
    if created_at is None or isinstance(created_at, bool) or not isinstance(created_at, (int, float)):
        ts = time.time()
    else:
        ts = float(created_at)
    target_tz = _resolve_user_tz(tz)
    dt = datetime.fromtimestamp(ts, tz=target_tz) if target_tz is not None else datetime.fromtimestamp(ts).astimezone()
    return dt.strftime("%m%d")


def _match_task_type(text: str) -> str | None:
    haystack = (text or "").strip()
    if not haystack:
        return None
    for t_name, zh_words, en_pat in _EN_KEYWORD_PATTERNS:
        if any(w in haystack for w in zh_words) or en_pat.search(haystack):
            return t_name
    return None


def infer_task_type(text: str, sandbox_mode: str = "workspace-write") -> str:
    """Infer one of the 8 canonical task types using strict priority order."""
    matched = _match_task_type(text)
    if matched is not None:
        return matched
    if sandbox_mode == "read-only":
        return "研究"
    return "功能"


def _strip_project_name(topic: str, project_name: str | None) -> str:
    proj = (project_name or "").strip()
    if len(proj) < 2 or not topic:
        return topic
    # Match project_name even when directly adjacent to CJK chars or Chinese punctuation,
    # while avoiding partial hits inside longer ASCII identifiers.
    pattern = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(proj) + r"(?![A-Za-z0-9_-])", re.IGNORECASE)

    def _repl(match: re.Match[str]) -> str:
        start, end = match.span()
        left = topic[start - 1] if start > 0 else ""
        right = topic[end] if end < len(topic) else ""
        if left and right and _is_cjk_char(left) and _is_cjk_char(right):
            return ""
        return " "

    candidate = pattern.sub(_repl, topic)
    candidate = _WHITESPACE_RE.sub(" ", candidate).strip(_EDGE_PUNCT)
    if len(candidate) >= MIN_TOPIC_LEN:
        return candidate
    return topic


def _extract_prompt_snippet(prompt: str) -> str:
    for line in (prompt or "").splitlines():
        cleaned = line.strip().lstrip("#>-*0123456789.、) ").strip()
        if cleaned:
            clause = re.split(r"[。！？!?;\n]", cleaned, maxsplit=1)[0].strip()
            if clause:
                return clause
    return ""


def _truncate_topic(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    cut = text[:max_len]
    # Avoid chopping an ASCII word in half when a word boundary exists after MIN_TOPIC_LEN.
    if (
        max_len < len(text)
        and text[max_len - 1].isascii()
        and text[max_len - 1].isalnum()
        and text[max_len].isascii()
        and text[max_len].isalnum()
    ):
        last_space = cut.rfind(" ")
        if last_space >= MIN_TOPIC_LEN:
            cut = cut[:last_space]
    cut = cut.rstrip(_TRAILING_DANGLING_PUNCT)
    # Post-truncation re-check: if chopping ASCII tail left a CJK-only string > 14 chars, re-cap to 14.
    if _is_cjk_only(cut) and len(cut) > MAX_CJK_TOPIC_LEN:
        cut = cut[:MAX_CJK_TOPIC_LEN].rstrip(_TRAILING_DANGLING_PUNCT)
    return cut


def _clean_topic_raw(raw: str, *, project_name: str | None = None) -> str:
    text = str(raw or "")
    text = _INNER_FORBIDDEN_RE.sub(" ", text)
    text = _BRACKET_RE.sub(" ", text)
    text = _strip_project_name(text, project_name)
    text = _INNER_REDUNDANT_PUNCT_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text).strip(_EDGE_PUNCT)
    return text


def sanitize_topic(
    raw: str,
    *,
    project_name: str | None = None,
    fallback: str = "常规派单任务",
    prompt: str = "",
    max_len_override: int | None = None,
) -> str:
    """Clean and length-bound a task topic per naming rules (min 4 chars, max 14 CJK / 24 mixed)."""
    text = _clean_topic_raw(raw, project_name=project_name)

    # Enforce lower bound (4 chars): supplement from prompt snippet if too short, then fallback.
    if len(text) < MIN_TOPIC_LEN and prompt:
        snippet = _clean_topic_raw(_extract_prompt_snippet(prompt), project_name=project_name)
        if snippet:
            if text and text not in snippet:
                text = f"{text} {snippet}".strip()
            else:
                text = snippet

    if len(text) < MIN_TOPIC_LEN:
        text = fallback

    max_len = max_len_override if max_len_override is not None else (
        MAX_CJK_TOPIC_LEN if _is_cjk_only(text) else MAX_MIXED_TOPIC_LEN
    )
    text = _truncate_topic(text, max_len)
    if len(text) < MIN_TOPIC_LEN:
        text = _truncate_topic(fallback, MAX_MIXED_TOPIC_LEN)
    return text


def extract_topic(label: str | None) -> str:
    """Extract the topic portion from a ``MMDD｜类型｜主题`` or ``类型｜主题`` label."""
    raw = str(label or "").strip()
    if not raw:
        return ""
    parts = [p.strip() for p in _SEP_SPLIT_RE.split(raw) if p.strip()]
    if len(parts) >= 3 and _MMDD_RE.match(parts[0]) and parts[1] in VALID_TASK_TYPES:
        return " ".join(parts[2:])
    if len(parts) >= 2 and parts[0] in VALID_TASK_TYPES:
        return " ".join(parts[1:])
    return raw


def format_task_label(
    task_label: str | None,
    *,
    prompt: str = "",
    created_at: float | int | None = None,
    sandbox_mode: str = "workspace-write",
    project_name: str | None = None,
    worker: str | None = None,
    tz: tzinfo | None = None,
) -> str:
    """Normalize any task label into canonical ``MMDD｜类型｜主题`` format.

    - ``MMDD`` always reflects ``created_at`` in the user's timezone (``MULTI_AGENT_TZ`` / ``DISPATCH_TZ`` or local).
    - Benchmark sub-tasks (``[盲测候选 N]`` / ``[盲测评委]``) are locked to ``研究`` with core topic placed first.
    - If caller passed ``MMDD｜类型｜主题`` or ``类型｜主题`` (full-width ``｜`` or half-width ``|``),
      the caller's valid ``类型`` is preserved and ``主题`` is sanitized/bounded.
    - Otherwise, ``类型`` is inferred label-first (then prompt fallback) by priority.
    """
    mmdd = format_dispatch_mmdd(created_at, tz=tz)
    raw_label = str(task_label or "").strip()
    fallback_topic = f"{worker}派单任务" if worker else "常规派单任务"

    # Special handling for benchmark candidate/judge sub-tasks: lock type to 研究 and keep core topic first.
    if raw_label:
        cand_m = _BENCH_CANDIDATE_RE.match(raw_label)
        judge_m = _BENCH_JUDGE_RE.match(raw_label)
        if cand_m or judge_m:
            role_suffix = f"候选{cand_m.group(1)}" if cand_m else "评委"
            core_raw = (cand_m.group(2) if cand_m else judge_m.group(1)).strip()
            core_clean = _clean_topic_raw(core_raw, project_name=project_name) or "盲测任务"
            combined_is_cjk_only = _is_cjk_only(f"{core_clean} {role_suffix}")
            total_cap = MAX_CJK_TOPIC_LEN if combined_is_cjk_only else MAX_MIXED_TOPIC_LEN
            core_cap = max(MIN_TOPIC_LEN, total_cap - len(role_suffix) - 1)
            core_bounded = _truncate_topic(core_clean, core_cap)
            topic = f"{core_bounded} {role_suffix}"
            return f"{mmdd}{TITLE_SEPARATOR}研究{TITLE_SEPARATOR}{topic}"

    task_type: str | None = None
    raw_topic = ""

    if raw_label:
        parts = [p.strip() for p in _SEP_SPLIT_RE.split(raw_label)]
        if len(parts) >= 3 and _MMDD_RE.match(parts[0]) and parts[1] in VALID_TASK_TYPES:
            task_type = parts[1]
            raw_topic = " ".join(p for p in parts[2:] if p)
        elif len(parts) >= 2 and parts[0] in VALID_TASK_TYPES:
            task_type = parts[0]
            raw_topic = " ".join(p for p in parts[1:] if p)
        else:
            # Label-first type inference prevents background text in prompt from overriding label intent.
            task_type = (
                _match_task_type(raw_label)
                or _match_task_type(prompt)
                or ("研究" if sandbox_mode == "read-only" else "功能")
            )
            raw_topic = raw_label
    else:
        task_type = infer_task_type(prompt, sandbox_mode=sandbox_mode)
        raw_topic = _extract_prompt_snippet(prompt)

    topic = sanitize_topic(
        raw_topic,
        project_name=project_name,
        fallback=fallback_topic,
        prompt=prompt,
    )
    return f"{mmdd}{TITLE_SEPARATOR}{task_type}{TITLE_SEPARATOR}{topic}"
