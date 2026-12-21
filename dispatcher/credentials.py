"""Shared credential filtering for task inputs and displayed logs."""

from __future__ import annotations

import re
from collections.abc import Iterable


_PRIVATE_KEY_END = re.compile(r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----")
_PRIVATE_KEY_BLOCK = re.compile(
    rf"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----.*?(?:(?P<end>{_PRIVATE_KEY_END.pattern})|\Z)",
    re.DOTALL,
)
_PRIVATE_KEY_LOG_LINE_LIMIT = 128
_CREDENTIAL_NAME = r"[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)"
_CREDENTIAL_ASSIGNMENT = re.compile(
    rf"""(?P<assignment>(?:(?<![\w-]){_CREDENTIAL_NAME}[ \t]*=[ \t]*|
           (?P<name_quote>\\?"){_CREDENTIAL_NAME}(?P=name_quote)\s*:\s*(?=\\?")))"""
    r"""(?:(?P<quote>\\?["'])
           (?:(?!(?P=quote))(?:\\[^\r\n]|[^\\\r\n]))*
           (?:(?P<close>(?P=quote))|\\?(?=\r?$))|
           [^\s"'`;&|<>]+)""",
    re.IGNORECASE | re.MULTILINE | re.VERBOSE,
)
# Require a long contiguous segment for sk- to avoid matching hyphenated names.
_API_KEY = re.compile(r"(?<![\w-])(?:sk-(?=[A-Za-z0-9_-]*[A-Za-z0-9_]{20})|ghp_|xoxb-)[A-Za-z0-9_-]{20,}")
_BEARER_TOKEN = re.compile(
    r"(?P<prefix>\b(?i:Bearer)[ \t]+)(?=[A-Za-z0-9._~+/-]*[0-9_~+/-]|\w+\.\w)"
    r"[A-Za-z0-9._~+/-]{19,}[A-Za-z0-9_~+/-]=*"
)


def _redact_credentials(text: str, open_private_keys: dict[str, int] | None = None) -> str:
    """Redact credentials, tracking private keys across log callbacks when requested."""
    stream = ""
    if open_private_keys is not None:
        # The CLI pumps prefix stdout and stderr separately and their callbacks can interleave.
        stream = text[:5] if text.startswith(("[out]", "[err]")) else ""
        if stream in open_private_keys:
            end = _PRIVATE_KEY_END.search(text)
            if end is None:
                remaining = open_private_keys[stream] - (text.count("\n") + 1)
                if remaining > 0:
                    open_private_keys[stream] = remaining
                else:
                    del open_private_keys[stream]
                return ""
            del open_private_keys[stream]
            text = text[end.end():]
            if not text.strip():
                return ""
            if stream:
                text = f"{stream} {text.lstrip()}"

    def replace_private_key(match: re.Match[str]) -> str:
        if open_private_keys is not None and match["end"] is None:
            open_private_keys[stream] = _PRIVATE_KEY_LOG_LINE_LIMIT
        return "[REDACTED:private-key]"

    def replace_assignment(match: re.Match[str]) -> str:
        quote = match["quote"] or ""
        close = match["close"] or ""
        return f'{match["assignment"]}{quote}[REDACTED:env]{close}'

    text = _PRIVATE_KEY_BLOCK.sub(replace_private_key, text)
    text = _CREDENTIAL_ASSIGNMENT.sub(replace_assignment, text)
    text = _API_KEY.sub("[REDACTED:api-key]", text)
    return _BEARER_TOKEN.sub(r"\g<prefix>[REDACTED:bearer-token]", text)


def redact_log_lines(lines: Iterable[object]) -> list[str]:
    """Filter stored logs in order so a tail can safely omit earlier key markers."""
    open_private_keys: dict[str, int] = {}
    return [filtered for line in lines if (filtered := _redact_credentials(str(line), open_private_keys))]
