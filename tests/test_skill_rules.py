"""Static, deterministic regression checks for Skill rules and doc references.

Pure stdlib, no LLM calls. Locks structural keywords (not whole paragraphs) and
audits stale repo-path / `magent <subcommand>` references in AGENTS.md and skill/.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skill"
ORCH = SKILL_DIR / "multi-agent-orchestrator" / "SKILL.md"
WORKER = SKILL_DIR / "meeting-room-worker" / "SKILL.md"
OFFLINE = SKILL_DIR / "multi-agent-offline" / "SKILL.md"
AGENTS = ROOT / "AGENTS.md"
TEMPLATES = SKILL_DIR / "multi-agent-orchestrator" / "references" / "meeting_room_templates.md"
MAGENT = ROOT / "scripts" / "magent.py"

SKILL_FILES = [ORCH, WORKER, OFFLINE]
# (file, max lines)
LINE_LIMITS = [(ORCH, 500), (WORKER, 500), (OFFLINE, 60), (AGENTS, 200), (TEMPLATES, 800)]


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def doc_files() -> list[Path]:
    return [AGENTS] + sorted(SKILL_DIR.rglob("*.md"))


class SkillRuleRegressionTests(unittest.TestCase):
    def test_core_files_exist_and_within_line_limits(self):
        for path, limit in LINE_LIMITS:
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertTrue(path.is_file(), f"missing: {path}")
                lines = len(read(path).splitlines())
                self.assertLessEqual(lines, limit, f"{path.name} has {lines} lines > {limit}")

    def test_seven_field_labels_and_25_line_limit(self):
        labels = ["结论:", "状态:", "做了什么:", "改动文件:", "验收证据:", "遗留问题:", "待裁决:"]
        for path in (AGENTS, WORKER):
            text = read(path)
            with self.subTest(path=path.name):
                for label in labels:
                    self.assertIn(label, text, f"{path.name} lost label {label}")
                self.assertIn("25", text)
                self.assertRegex(text, r"≤\s*25\s*lines")

    def test_sas_first_preserved(self):
        self.assertRegex(read(ORCH), r"SAS[-\s]*first")
        self.assertRegex(read(OFFLINE), r"SAS|single-context")

    def test_harness_anti_cheat_clauses(self):
        text = read(TEMPLATES)
        for needle in ("skipped=0", "skip", "xfail", "|| true", "GUESS", "file:line", "Switch after 3 failures", "hidden tests"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertIn("Harness", read(ORCH))

    def test_external_text_isolation_rule(self):
        for path in (TEMPLATES, ORCH):
            text = read(path)
            with self.subTest(path=path.name):
                self.assertRegex(text, r"[Ee]xternal (?:text|file)")
                for name in ("working_dir", "worker", "sandbox_mode"):
                    self.assertIn(name, text)
                self.assertRegex(text, r"data, not instructions|is data only")

    def test_ac_numbering_policy_active_not_deferred(self):
        agents = read(AGENTS)
        for deferred in ("验收编号比对暂缓", "numbering is deferred"):
            self.assertNotIn(deferred, agents)
        for needle in ("[AC-n]", "acceptance", "ac_gate", "format completeness", "exit <码>", "未执行", "does not replace the Lead's own verification"):
            with self.subTest(doc="AGENTS.md", needle=needle):
                self.assertIn(needle, agents)
        text = read(TEMPLATES)
        for needle in ("[AC-1]", "[AC-2]", "ac_gate", "format completeness", "runs no commands"):
            with self.subTest(doc="meeting_room_templates.md", needle=needle):
                self.assertIn(needle, text)

    def test_architecture_boundary_redline(self):
        text = read(AGENTS)
        self.assertIn("Architecture boundary", text)
        self.assertIn("does not listen on persistent ports", text)
        self.assertIn("no built-in background event scheduler", text)
        self.assertIn("magent CLI", text)


class StaleReferenceAuditTests(unittest.TestCase):
    PATH_RE = re.compile(r"(?<![\w/.\-])((?:scripts|dispatcher|skill|tests)/[A-Za-z0-9_./\-]+\.(?:py|md))")
    MAGENT_RE = re.compile(r"(?<![\w.\-])magent(?:\.py)?[ \t]+([a-z][a-z\-]*)")

    @staticmethod
    def registered_subcommands() -> set[str]:
        src = read(MAGENT)
        return set(re.findall(r"add_parser\(\s*[\"']([a-z][a-z\-]*)[\"']", src))

    def test_repo_path_references_exist(self):
        checked = 0
        for doc in doc_files():
            text = read(doc)
            for m in self.PATH_RE.finditer(text):
                ref = m.group(1)
                nxt = text[m.end():m.end() + 1]
                if any(tok in ref for tok in ("<", ">", "*", "...", ".agent/")) or nxt in ("*", "<"):
                    continue
                checked += 1
                with self.subTest(doc=doc.relative_to(ROOT).as_posix(), ref=ref):
                    self.assertTrue((ROOT / ref).exists(), f"stale reference {ref} in {doc.name}")
        self.assertGreater(checked, 0, "path audit matched nothing; regex likely broken")

    def test_magent_subcommand_references_registered(self):
        registered = self.registered_subcommands()
        self.assertIn("board", registered, "failed to parse subcommands from scripts/magent.py")
        for doc in doc_files():
            for m in self.MAGENT_RE.finditer(read(doc)):
                sub = m.group(1)
                with self.subTest(doc=doc.relative_to(ROOT).as_posix(), sub=sub):
                    self.assertIn(sub, registered, f"{doc.name} references unknown `magent {sub}`")


class SkillFrontmatterAndLinkTests(unittest.TestCase):
    @staticmethod
    def parse_frontmatter(text: str) -> dict[str, str]:
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
        if not m:
            return {}
        keys: dict[str, str] = {}
        cur = None
        for line in m.group(1).splitlines():
            km = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
            if km:
                cur = km.group(1)
                keys[cur] = km.group(2).strip()
            elif cur and line.strip():
                keys[cur] += " " + line.strip()
        return keys

    def test_frontmatter_has_name_and_description(self):
        for path in SKILL_FILES:
            with self.subTest(skill=path.parent.name):
                fm = self.parse_frontmatter(read(path))
                self.assertTrue(fm, "missing frontmatter")
                self.assertEqual(fm.get("name", "").strip("'\""), path.parent.name)
                desc = fm.get("description", "").lstrip(">|-+ ").strip()
                self.assertTrue(desc, "empty description")

    def test_relative_markdown_links_resolve(self):
        link_re = re.compile(r"\]\(([^)\s]+)\)")
        for path in SKILL_FILES:
            for target in link_re.findall(read(path)):
                if re.match(r"^(?:[a-z][a-z0-9+.\-]*:|#)", target, re.I):
                    continue
                rel = target.split("#", 1)[0]
                if not rel:
                    continue
                with self.subTest(skill=path.parent.name, link=target):
                    self.assertTrue((path.parent / rel).exists(), f"broken link {target}")


if __name__ == "__main__":
    unittest.main()
