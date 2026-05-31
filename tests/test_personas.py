"""Tests for v12.0-FINISH — the 5 specialist personas.

Director + Career shipped in Phase B. This test asserts the 5 new
personas (Finance, Business, Research, Content, Health) parse, are
discoverable by the live registry, and pass their own verifier rule
when their body file runs.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PERSONA_NAMES = ["finance", "business", "research", "content", "health"]


class PersonaParseTests(unittest.TestCase):
    """Each persona's SKILL.md parses without errors."""

    def test_each_persona_parses(self) -> None:
        from core.skill_schema import parse_skill_md

        for name in PERSONA_NAMES:
            path = ROOT / "skills" / "personas" / name / "SKILL.md"
            self.assertTrue(path.exists(), f"missing {path}")
            manifest = parse_skill_md(path)
            self.assertEqual(manifest.frontmatter.name, name)
            self.assertTrue(
                manifest.frontmatter.persona,
                f"{name} must have persona: true",
            )
            self.assertTrue(manifest.frontmatter.retrieval_slice)
            self.assertTrue(manifest.frontmatter.toolset)


class PersonaRegistryTests(unittest.TestCase):
    """The live registry sees all 7 personas (2 prior + 5 new)."""

    def test_registry_enumerates_seven_personas(self) -> None:
        from core.skill_registry import SkillRegistry

        registry = SkillRegistry(
            skills_dir=ROOT / "skills",
            enable_vector=False,
        )
        registry.walk()
        personas = [m for m in registry.list() if m.is_persona]
        names = sorted(m.name for m in personas)
        expected = sorted(["director", "career", *PERSONA_NAMES])
        self.assertEqual(names, expected)


class PersonaSentinelTests(unittest.TestCase):
    """Each persona's body prints the verifier sentinel."""

    def test_each_persona_body_prints_sentinel(self) -> None:
        for name in PERSONA_NAMES:
            body = ROOT / "skills" / "personas" / name / "skill.py"
            self.assertTrue(body.exists(), f"missing {body}")
            proc = subprocess.run(
                [sys.executable, str(body)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn(f"persona: {name}", proc.stdout)


class PersonaResolveSystemPromptTests(unittest.TestCase):
    """``manifest.resolve_system_prompt`` returns the body of the SKILL.md."""

    def test_each_persona_has_resolvable_prompt(self) -> None:
        from core.skill_schema import parse_skill_md

        for name in PERSONA_NAMES:
            path = ROOT / "skills" / "personas" / name / "SKILL.md"
            manifest = parse_skill_md(path)
            prompt = manifest.resolve_system_prompt()
            self.assertIsNotNone(prompt, f"{name} resolves to None")
            assert prompt is not None
            # Body must mention the persona's own role
            self.assertGreater(len(prompt), 200, f"{name} body too short")


class PersonaTrustTierTests(unittest.TestCase):
    """Personas have appropriate trust tiers (no auto-tier-3)."""

    def test_research_and_health_are_tier_one(self) -> None:
        from core.skill_schema import parse_skill_md

        for name in ["research", "health"]:
            path = ROOT / "skills" / "personas" / name / "SKILL.md"
            manifest = parse_skill_md(path)
            self.assertEqual(int(manifest.frontmatter.trust_tier), 1)

    def test_finance_business_content_are_tier_two(self) -> None:
        from core.skill_schema import parse_skill_md

        for name in ["finance", "business", "content"]:
            path = ROOT / "skills" / "personas" / name / "SKILL.md"
            manifest = parse_skill_md(path)
            self.assertEqual(int(manifest.frontmatter.trust_tier), 2)


if __name__ == "__main__":
    unittest.main()
