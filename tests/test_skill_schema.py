"""Unit tests for core/skill_schema.py.

Pure Python, no Ollama or network. Uses unittest so it slots into the
existing ``./bin/aria test`` suite.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from core.skill_schema import (
    SkillFrontmatter,
    SkillParseError,
    TrustTier,
    VerifierRule,
    parse_skill_md,
    render_skill_md,
    schema_template,
    split_frontmatter,
)


class TestSplitFrontmatter(unittest.TestCase):
    def test_no_frontmatter_returns_empty_yaml(self) -> None:
        body = "# Just markdown\nNo frontmatter here.\n"
        yaml_block, body_md = split_frontmatter(body)
        self.assertEqual(yaml_block, "")
        self.assertEqual(body_md, body)

    def test_frontmatter_only(self) -> None:
        text = "---\nname: foo\ndescription: bar\n---\n"
        yaml_block, body_md = split_frontmatter(text)
        self.assertIn("name: foo", yaml_block)
        self.assertEqual(body_md.strip(), "")

    def test_frontmatter_plus_body(self) -> None:
        text = "---\nname: foo\ndescription: bar\n---\n\n# Body\nstuff\n"
        yaml_block, body_md = split_frontmatter(text)
        self.assertIn("name: foo", yaml_block)
        self.assertIn("# Body", body_md)

    def test_bom_tolerated(self) -> None:
        text = "\ufeff---\nname: foo\ndescription: bar\n---\n"
        yaml_block, _ = split_frontmatter(text)
        self.assertIn("name: foo", yaml_block)


class TestFrontmatterValidation(unittest.TestCase):
    def test_minimal_frontmatter_validates(self) -> None:
        fm = SkillFrontmatter(name="memory_agent", description="Store and recall facts")
        self.assertEqual(fm.name, "memory_agent")
        self.assertEqual(fm.priority, "USER_INPUT")
        self.assertTrue(fm.enabled)
        self.assertEqual(fm.trust_tier, TrustTier.REVERSIBLE)

    def test_invalid_name_rejected(self) -> None:
        with self.assertRaises(ValueError):
            SkillFrontmatter(name="Bad-Name", description="x")
        with self.assertRaises(ValueError):
            SkillFrontmatter(name="9starts_with_digit", description="x")

    def test_blank_description_rejected(self) -> None:
        with self.assertRaises(ValueError):
            SkillFrontmatter(name="ok", description="   ")

    def test_trust_tier_int_coerced_to_enum(self) -> None:
        fm = SkillFrontmatter(name="ok", description="x", trust_tier=3)  # type: ignore[arg-type]
        self.assertEqual(fm.trust_tier, TrustTier.DESTRUCTIVE)

    def test_extra_keys_allowed(self) -> None:
        # Forward-compat: tolerate keys this version doesn't know about.
        fm = SkillFrontmatter.model_validate(
            {"name": "ok", "description": "x", "future_key": "future_value"}
        )
        self.assertEqual(fm.model_dump().get("future_key"), "future_value")

    def test_verifier_rule_round_trip(self) -> None:
        rule = VerifierRule(kind="exit_code", spec="0")
        dumped = rule.model_dump(mode="json")
        restored = VerifierRule.model_validate(dumped)
        self.assertEqual(rule, restored)


class TestRenderRoundTrip(unittest.TestCase):
    """Render → write to file → parse → assert equal."""

    def _round_trip(self, fm: SkillFrontmatter, body: str = "Body.\n") -> SkillFrontmatter:
        text = render_skill_md(fm, body, drop_defaults=False)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / fm.name
            folder.mkdir()
            skill_md = folder / "SKILL.md"
            skill_md.write_text(text)
            # Body file does not need to exist for parse to succeed; the
            # registry checks body presence later.
            manifest = parse_skill_md(skill_md)
            return manifest.frontmatter

    def test_minimal_round_trip(self) -> None:
        fm = SkillFrontmatter(name="memory_agent", description="store/recall facts")
        restored = self._round_trip(fm)
        self.assertEqual(restored.name, fm.name)
        self.assertEqual(restored.description, fm.description)
        self.assertEqual(restored.trust_tier, fm.trust_tier)

    def test_full_shape_round_trip(self) -> None:
        fm = SkillFrontmatter(
            name="email_agent",
            description="Gmail send/read/search via Google API",
            cli="python3 ~/aria/skills/email_agent.py --send|--read|--search",
            priority="SERVICE",
            verifies=[
                VerifierRule(kind="exit_code", spec="0"),
                VerifierRule(kind="output_contains", spec="✓"),
            ],
            trust_tier=TrustTier.OUTBOUND,
            tos_risk="medium",
            tags=["email", "communication"],
            examples=["read my latest 3 emails", "send a self-test email"],
        )
        restored = self._round_trip(fm)
        self.assertEqual(restored.cli, fm.cli)
        self.assertEqual(len(restored.verifies), 2)
        self.assertEqual(restored.tags, fm.tags)
        self.assertEqual(restored.tos_risk, "medium")

    def test_persona_round_trip(self) -> None:
        fm = SkillFrontmatter(
            name="director",
            description="Friendly conversational front-end for the operator.",
            persona=True,
            retrieval_slice=["root", "branches"],
            toolset=["*"],
            system_prompt="You are Director, ARIA's friendly conversational front.",
        )
        restored = self._round_trip(fm)
        self.assertTrue(restored.persona)
        self.assertEqual(restored.retrieval_slice, ["root", "branches"])
        self.assertEqual(restored.toolset, ["*"])

    def test_drop_defaults_omits_default_fields(self) -> None:
        fm = SkillFrontmatter(name="ok", description="x")
        text = render_skill_md(fm, "", drop_defaults=True)
        # version is "1.0.0" (default) — should be dropped
        self.assertNotIn("version: 1.0.0", text)
        # name + description always rendered
        self.assertIn("name: ok", text)
        self.assertIn("description: x", text)


class TestParseErrors(unittest.TestCase):
    def test_missing_file_raises(self) -> None:
        with self.assertRaises(SkillParseError):
            parse_skill_md(Path("/tmp/_does_not_exist_aria_test.md"))

    def test_no_frontmatter_raises(self) -> None:
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "SKILL.md"
            p.write_text("just markdown\n")
            with self.assertRaises(SkillParseError):
                parse_skill_md(p)

    def test_bad_yaml_raises(self) -> None:
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "SKILL.md"
            p.write_text("---\nname: ok\n  bad: indent\n---\n")
            with self.assertRaises(SkillParseError):
                parse_skill_md(p)

    def test_bad_name_raises(self) -> None:
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "SKILL.md"
            p.write_text("---\nname: Bad-Name\ndescription: x\n---\n")
            with self.assertRaises(SkillParseError):
                parse_skill_md(p)

    def test_yaml_must_be_mapping(self) -> None:
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "SKILL.md"
            p.write_text("---\n- list\n- items\n---\n")
            with self.assertRaises(SkillParseError):
                parse_skill_md(p)


class TestSchemaTemplate(unittest.TestCase):
    def test_template_parses(self) -> None:
        text = schema_template()
        # Sanity: the rendered template is a valid SKILL.md.
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "SKILL.md"
            p.write_text(text)
            manifest = parse_skill_md(p)
        self.assertEqual(manifest.name, "example_skill")
        self.assertEqual(len(manifest.frontmatter.verifies), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
