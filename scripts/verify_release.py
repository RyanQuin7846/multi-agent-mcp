#!/usr/bin/env python3
"""Unified release acceptance: 4 gates, pure standard library.

Gate 1  full test suite (pytest if available, else unittest discover)
Gate 2  skill validation (quick_validate.py, or strict built-in equivalent)
Gate 3  isolated ``install.ps1 -TestRoot`` installation layout
Gate 4  ``magent.cmd`` smoke from unrelated non-Git dir and a fresh Git repo

Usage: python scripts/verify_release.py [--gates 1,2,3,4] [--keep]
Exit 0 only if every selected gate passes.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ("multi-agent-orchestrator", "multi-agent-offline", "meeting-room-worker")
HOME = Path.home()
QV_CANDIDATES = (
    HOME / ".gemini/config/skills/skill-creator/scripts/quick_validate.py",
    HOME / ".codex/skills/.system/skill-creator/scripts/quick_validate.py",
)


def run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("encoding", "utf-8")
    kw.setdefault("errors", "replace")
    return subprocess.run(cmd, **kw)


def tail(text: str, n: int = 15) -> str:
    return "\n".join((text or "").strip().splitlines()[-n:])


# ---------------------------------------------------------------- gate 1
def gate1(tmp: Path) -> list[str]:
    if importlib.util.find_spec("pytest"):
        cmd = [sys.executable, "-m", "pytest", "-q", "-rs", "--color=no", f"--basetemp={tmp / 'pytest_tmp'}"]
    else:
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]
    r = run(cmd, cwd=ROOT)
    if r.returncode != 0:
        return [f"test run failed ({' '.join(cmd[1:4])}) rc={r.returncode}:\n{tail(r.stdout + r.stderr, 25)}"]
    output = r.stdout + "\n" + r.stderr
    unittest_skips = re.search(r"^OK \([^\n]*\bskipped=[1-9]\d*\b", output, re.M)
    pytest_skips = re.search(r"^SKIPPED \[|(?:^|, |== )[1-9]\d* skipped\b", output, re.M)
    if unittest_skips or pytest_skips:
        return [f"test run included skipped tests:\n{tail(output, 25)}"]
    return []


# ---------------------------------------------------------------- gate 2
def builtin_validate(path: Path) -> str:
    skill = path / "SKILL.md"
    if not skill.is_file():
        raise ValueError("SKILL.md missing")
    text = skill.read_text(encoding="utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", text, re.S)
    if not m:
        raise ValueError("missing or unterminated YAML frontmatter")
    front, body = m.groups()
    keys: dict[str, str] = {}
    cur = None
    for line in front.splitlines():
        km = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if km:
            cur = km.group(1)
            keys[cur] = km.group(2).strip()
        elif cur and line.strip():
            keys[cur] += " " + line.strip()
    extra = set(keys) - {"name", "description", "license", "allowed-tools", "metadata"}
    if extra:
        raise ValueError(f"unexpected frontmatter keys: {sorted(extra)}")
    name = keys.get("name", "").strip("'\"")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > 64:
        raise ValueError(f"invalid name: {name!r}")
    if name != path.name:
        raise ValueError(f"name {name!r} != directory {path.name!r}")
    desc = keys.get("description", "").lstrip(">|-+ ").strip()
    if not desc or len(desc) > 1024 or "<" in desc or ">" in desc:
        raise ValueError("description empty, >1024 chars, or contains angle brackets")
    if len(text.splitlines()) > 500:
        raise ValueError("SKILL.md exceeds 500 lines")
    if re.search(r"^\[TODO:", body, re.M):
        raise ValueError("unfinished TODO placeholder")
    for t in re.findall(r"\]\((?:\./)?((?:scripts|references|examples|resources)/[^)#\s]+)", body):
        if not (path / t).exists():
            raise ValueError(f"missing linked resource: {t}")
    return name


def _norm_sha256(path: Path) -> str:
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def _check_live_skill_sync(skill_name: str, src_dir: Path) -> list[str]:
    live_dir = HOME / ".gemini/config/skills" / skill_name
    if not live_dir.is_dir():
        return []
    drift: list[str] = []
    for src in sorted(src_dir.rglob("*")):
        if not src.is_file() or "__pycache__" in src.parts:
            continue
        rel = src.relative_to(src_dir)
        dst = live_dir / rel
        if not dst.is_file():
            drift.append(f"{skill_name}/{rel.as_posix()} missing in live skills ({live_dir})")
        elif _norm_sha256(src) != _norm_sha256(dst):
            drift.append(f"{skill_name}/{rel.as_posix()} drifted vs live skills ({live_dir}); re-sync from repo skill/")
    return drift


def gate2(_tmp: Path) -> list[str]:
    qv = next((p for p in QV_CANDIDATES if p.is_file()), None)
    errs = []
    for s in SKILLS:
        d = ROOT / "skill" / s
        if qv:
            r = run([sys.executable, str(qv), str(d)])
            combined = (r.stdout + r.stderr).strip()
            if r.returncode != 0 and "No module named 'yaml'" in combined:
                try:
                    msg, ok = "VALID (built-in fallback: PyYAML missing): " + builtin_validate(d), True
                except (ValueError, OSError) as e:
                    msg, ok = f"INVALID (built-in): {e}", False
            else:
                ok = r.returncode == 0 and ("VALID" in r.stdout or "Skill is valid!" in r.stdout)
                msg = combined
        else:
            try:
                msg, ok = "VALID (built-in): " + builtin_validate(d), True
            except (ValueError, OSError) as e:
                msg, ok = f"INVALID (built-in): {e}", False
        print(f"    {s}: {msg}")
        if not ok:
            errs.append(f"{s} failed validation: {msg}")
        drift = _check_live_skill_sync(s, d)
        if drift:
            errs.extend(drift)
    return errs


# ---------------------------------------------------------------- gate 3
def gate3(tmp: Path) -> list[str]:
    root = tmp / "install_root"
    r = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(ROOT / "install.ps1"), "-TestRoot", str(root), "-PythonPath", sys.executable], cwd=tmp)
    if r.returncode != 0:
        return [f"install.ps1 -TestRoot rc={r.returncode}:\n{tail(r.stdout + r.stderr)}"]
    expect = [
        root / ".gemini/config/skills/multi-agent-orchestrator/references/meeting_room_templates.md",
        root / ".gemini/config/skills/multi-agent-orchestrator/SKILL.md",
        root / ".gemini/config/skills/multi-agent-offline/SKILL.md",
        root / ".gemini/config/skills/meeting-room-worker/SKILL.md",
        root / ".codex/skills/meeting-room-worker/SKILL.md",
        root / ".claude/skills/meeting-room-worker/SKILL.md",
        root / ".gemini/config/mcp_config.json",
        root / ".magent/bin/magent.cmd",
    ]
    return [f"missing: {p.relative_to(root)}" for p in expect if not p.is_file()]


# ---------------------------------------------------------------- gate 4
def gate4(tmp: Path) -> list[str]:
    bindir = tmp / "install_root" / ".magent" / "bin"
    if not (bindir / "magent.cmd").is_file():
        return ["magent.cmd not installed (run gate 3 first)"]
    env = dict(os.environ, PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""))
    errs: list[str] = []

    def magent(args, cwd):
        return run(["cmd", "/c", "magent.cmd", *args], cwd=cwd, env=env)

    def expect(label, r, rc, ok=None):
        if r.returncode != rc:
            errs.append(f"{label}: rc={r.returncode}, want {rc}: {tail(r.stdout + r.stderr, 6)}")
            return
        if ok is not None:
            try:
                got = json.loads(r.stdout).get("ok")
            except (ValueError, AttributeError):
                errs.append(f"{label}: stdout not JSON object: {tail(r.stdout, 4)}")
                return
            if got is not ok:
                errs.append(f"{label}: ok={got}, want {ok}")

    plain = Path(tempfile.mkdtemp(prefix="magent_plain_", dir=tmp))
    expect("--help", magent(["--help"], plain), 0)
    expect("non-git --json doctor", magent(["--json", "doctor"], plain), 1, ok=False)
    expect("non-git board init", magent(["board", "init"], plain), 2)
    leftover = list(plain.iterdir())
    if leftover:
        errs.append(f"non-git board init wrote files: {[p.name for p in leftover]}")

    repo = Path(tempfile.mkdtemp(prefix="magent_repo_", dir=tmp))
    g = run(["git", "init", "-q"], cwd=repo)
    if g.returncode != 0:
        return errs + [f"git init failed: {g.stderr.strip()}"]
    expect("git board init", magent(["board", "init"], repo), 0)
    expect("git --json doctor", magent(["--json", "doctor"], repo), 0, ok=True)
    return errs


GATES = {1: ("full tests", gate1), 2: ("skill validation", gate2),
         3: ("isolated install", gate3), 4: ("magent CLI smoke", gate4)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gates", default="1,2,3,4", help="comma list, default 1,2,3,4 (gate 4 needs 3)")
    ap.add_argument("--keep", action="store_true", help="keep temp dir")
    args = ap.parse_args()
    try:
        selected = sorted({int(x) for x in args.gates.split(",") if x.strip()})
    except ValueError:
        selected = []
    if not selected or any(g not in GATES for g in selected):
        print("invalid --gates", file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="verify_release_")).resolve()
    failed = False
    try:
        for g in selected:
            title, fn = GATES[g]
            print(f"[Gate {g}] {title} ...")
            errs = fn(tmp)
            if errs:
                failed = True
                print(f"[Gate {g}] FAIL")
                for e in errs:
                    print("  - " + e.replace("\n", "\n    "))
            else:
                print(f"[Gate {g}] PASS")
    finally:
        if args.keep:
            print(f"temp kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT:", "FAIL" if failed else "ALL GATES PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
