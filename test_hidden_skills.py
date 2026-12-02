"""Guard for skills hidden from model invocation (ADR-0028 D6).

A skill with ``disable-model-invocation: true`` stays reachable only when the user
types ``/name``: the Skill tool refuses it and an agent's ``skills:`` preload drops
it. Flagging a skill that an agent preloads or that route_nudge tells the model to
consult would silently break that path, so both overlaps must stay empty.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKILLS = ROOT / "content/skills"
AGENTS = ROOT / "content/agents"
ROUTE_NUDGE = ROOT / "assets/claude/hooks/handlers/route_nudge.py"

# The D6 decision: explicit-invocation-only skills. Changing this set is a recorded decision.
HIDDEN = {
    "arch-review", "changelog", "cli-update", "codebase-onboarding", "eval-harness",
    "harness-review", "hotfix", "tech-debt", "walkthrough",
}


def _frontmatter(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\r?\n(.*?)\r?\n---", text, re.S)
    if not match:
        raise AssertionError(f"no frontmatter: {path}")
    return match.group(1).splitlines()


def _flagged_skills() -> set[str]:
    flagged = set()
    for skill in SKILLS.glob("*/SKILL.md"):
        if any(line.strip() == "disable-model-invocation: true" for line in _frontmatter(skill)):
            flagged.add(skill.parent.name)
    return flagged


def _agent_preloads() -> dict[str, set[str]]:
    preloads = {}
    for agent in AGENTS.rglob("*.md"):
        names, in_skills = set(), False
        for line in _frontmatter(agent):
            if line.startswith("skills:"):
                in_skills = True
                continue
            if in_skills:
                item = re.match(r"\s+-\s*(\S+)", line)
                if not item:
                    break
                names.add(item.group(1))
        preloads[agent.stem] = names
    return preloads


def _route_nudge_consults() -> set[str]:
    source = ROUTE_NUDGE.read_text(encoding="utf-8")
    domain_keys = set(re.findall(r'\(\s*"([\w-]+)",\s*"ue-[\w-]+\.md"', source))
    literal = set(re.findall(r"`/([a-z][\w-]*)`", source))
    return domain_keys | literal


class HiddenSkillsTest(unittest.TestCase):
    def test_flagged_set_matches_d6_decision(self):
        self.assertEqual(_flagged_skills(), HIDDEN)

    def test_hidden_skills_exist(self):
        for name in HIDDEN:
            self.assertTrue((SKILLS / name / "SKILL.md").is_file(), name)

    def test_no_agent_preloads_a_hidden_skill(self):
        preloads = _agent_preloads()
        self.assertTrue(any(preloads.values()), "agent skills: parsing found nothing")
        for agent, names in preloads.items():
            with self.subTest(agent=agent):
                self.assertFalse(names & _flagged_skills(), f"{agent} preloads hidden skill")

    def test_route_nudge_never_consults_a_hidden_skill(self):
        consults = _route_nudge_consults()
        self.assertTrue({"ue", "umg", "gas", "repl", "bp"} <= consults, consults)
        self.assertFalse(consults & _flagged_skills())


if __name__ == "__main__":
    unittest.main()
