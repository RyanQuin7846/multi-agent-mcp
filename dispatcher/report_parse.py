"""Extract the monitor header from a worker's seven-field report."""

import re


_FIELD = re.compile(r"^(结论|状态|待裁决)[:：](.*)$")
_STATUS = re.compile(r"✅|⚠️|❌")
_INVALID_TEXT = re.compile(r"[\x00\ud800-\udfff\ufffd]")
_AC_NUMBER = re.compile(r"\[AC-([1-9])\]")  # At most eight checks per contract.
_EXIT_CODE = re.compile(r"(?<![\w-])exit\s*[0-9]+(?![a-zA-Z0-9_])", re.I)
_EMPTY_PENDING = re.compile(
    r"^(?:无|暂无|none|n/a|[-—]+)(?:[。.;；,!！]|\s*[（(][^）)]*[）)][。.;；]?)?$",
    re.I,
)


def parse_ac_gate(output: object, acceptance: list[str] | None) -> dict | None:
    """Check same-line report citations only. Exit codes are self-reported."""
    if not acceptance:
        return None
    declared = set(range(1, len(acceptance) + 1))
    cited: set[int] = set()
    unexecuted: set[int] = set()
    for line in str.splitlines(output) if isinstance(output, str) else ():
        numbers = declared.intersection(map(int, _AC_NUMBER.findall(line)))
        if not numbers:
            continue
        if "未执行" in line:
            unexecuted.update(numbers)
        elif not _EXIT_CODE.search(line):
            continue
        cited.update(numbers)
    return {
        "declared": len(declared),
        "cited": sorted(cited),
        "missing": sorted(declared - cited),
        "unexecuted": sorted(unexecuted),
    }


def parse_report(output: object) -> dict | None:
    """Return bounded display fields. Conformance only checks the header."""
    if not issubclass(type(output), str):
        return None

    conclusion = status = pending = None
    for line in str.splitlines(output):
        match = _FIELD.match(line)
        if not match:
            continue
        field, value = match.groups()
        if _INVALID_TEXT.search(value):
            return None
        value = value.strip()
        if field == "结论" and conclusion is None:
            conclusion = value[:80]
        elif field == "状态" and status is None:
            symbol = _STATUS.match(value)
            status = symbol.group() if symbol else ""
        elif field == "待裁决":
            pending = None if (not value or _EMPTY_PENDING.match(value)) else value[:120]

    if not conclusion:
        return None
    return {
        "conclusion": conclusion,
        "status": status or "",
        "pending": pending,
        "conform": bool(status),
    }
