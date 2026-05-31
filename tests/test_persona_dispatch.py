"""Tests for v12 Phase F.1 — persona dispatch payload.

The executor queues a :class:`PersonaPayload` in ``core/persona_state``
when a skill with ``persona: true`` runs and verifies. The next call
to ``core/context_builder.build_prompt`` consumes the payload and
swaps the system prompt's voice while keeping the skills / KG /
Memory Tree blocks underneath.
"""

from __future__ import annotations

import asyncio
import sys
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

# Make sure imports resolve when tests are run from repo root.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import persona_state
from core.persona_state import PersonaPayload, consume, current, set_pending


# ────────────────────────────────────────────────────────────────────
#  PersonaPayload + persona_state
# ────────────────────────────────────────────────────────────────────


class PersonaStateTests(unittest.TestCase):
    def setUp(self) -> None:
        persona_state.clear()

    def tearDown(self) -> None:
        persona_state.clear()

    def test_set_and_consume_decrements_ttl(self) -> None:
        set_pending(
            PersonaPayload(
                name="personas/finance",
                system_prompt="You are the Finance persona.",
                ttl_turns=2,
            )
        )
        first = consume()
        assert first is not None
        self.assertEqual(first.name, "personas/finance")
        # current should still be queued with ttl=1
        rem = current()
        assert rem is not None
        self.assertEqual(rem.ttl_turns, 1)

        second = consume()
        assert second is not None
        # second consume returns the snapshot, then clears
        self.assertEqual(second.ttl_turns, 1)
        self.assertIsNone(current())

    def test_default_ttl_one_clears_after_one_consume(self) -> None:
        set_pending(
            PersonaPayload(
                name="personas/research",
                system_prompt="You are the Research persona.",
            )
        )
        snap = consume()
        self.assertIsNotNone(snap)
        self.assertIsNone(consume())

    def test_clear_resets(self) -> None:
        set_pending(PersonaPayload(name="x", system_prompt="x"))
        persona_state.clear()
        self.assertIsNone(consume())

    def test_set_none_clears(self) -> None:
        set_pending(PersonaPayload(name="x", system_prompt="x"))
        set_pending(None)
        self.assertIsNone(current())


# ────────────────────────────────────────────────────────────────────
#  Executor: persona dispatch attaches payload + skips trust ladder
# ────────────────────────────────────────────────────────────────────


class ExecutorPersonaDispatchTests(unittest.IsolatedAsyncioTestCase):
    """End-to-end: build a tiny persona skill in a temp dir, dispatch it."""

    async def asyncSetUp(self) -> None:
        persona_state.clear()
        # Build a temp skills root with one persona.
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp.name)
        persona_dir = self.tmp_root / "personas" / "test_finance"
        persona_dir.mkdir(parents=True)
        (persona_dir / "SKILL.md").write_text(
            textwrap.dedent(
                """\
                ---
                name: test_finance
                description: Finance test persona
                persona: true
                priority: USER_INPUT
                trust_tier: 3
                tos_risk: low
                enabled: true
                toolset:
                  - file_intelligence
                retrieval_slice:
                  - domains/finance
                verifies:
                  - kind: output_contains
                    spec: "persona: test_finance"
                tags:
                  - persona
                ---

                You are the test Finance persona. Speak directly. Reference
                Memory Tree leaves under domains/finance/.
                """
            ),
            encoding="utf-8",
        )
        body = persona_dir / "skill.py"
        body.write_text(
            "#!/usr/bin/env python3\nprint('persona: test_finance')\n",
            encoding="utf-8",
        )
        body.chmod(0o755)

        # Re-point the registry singleton at the temp dir.
        from core import skill_registry

        self._old_registry = skill_registry._registry  # type: ignore[attr-defined]
        skill_registry._registry = None  # type: ignore[attr-defined]
        self._old_dir = skill_registry.DEFAULT_SKILLS_DIR
        skill_registry.DEFAULT_SKILLS_DIR = self.tmp_root
        # Force a fresh registry rooted at the temp dir.
        self.registry = skill_registry.SkillRegistry(
            skills_dir=self.tmp_root,
            cache_path=self.tmp_root / ".cache.json",
            embed_cache_path=self.tmp_root / ".embed.json",
            enable_vector=False,
        )
        self.registry.walk()
        skill_registry._registry = self.registry  # type: ignore[attr-defined]

    async def asyncTearDown(self) -> None:
        from core import skill_registry

        skill_registry._registry = self._old_registry  # type: ignore[attr-defined]
        skill_registry.DEFAULT_SKILLS_DIR = self._old_dir
        self._tmp.cleanup()
        persona_state.clear()

    async def test_persona_dispatch_queues_payload(self) -> None:
        from core.skill_executor import invoke

        result = await invoke(
            "test_finance",
            args=[],
            channel="cli",
            timeout=15,
        )
        self.assertTrue(result.verified, msg=result.summary)
        self.assertIsNotNone(result.persona_payload)
        assert result.persona_payload is not None
        self.assertEqual(result.persona_payload["name"], "test_finance")
        self.assertIn("Finance persona", result.persona_payload["system_prompt"])

        # state has the payload queued
        queued = current()
        assert queued is not None
        self.assertEqual(queued.name, "test_finance")
        self.assertEqual(queued.ttl_turns, 1)

    async def test_persona_dispatch_bypasses_trust_ladder(self) -> None:
        """tier-3 persona dispatches without confirmation."""
        from core.skill_executor import invoke

        # tier_tier=3 in the SKILL.md, but persona dispatch must not
        # ask for confirmation
        result = await invoke(
            "test_finance",
            args=[],
            channel="cli",
            timeout=15,
            confirmed=False,  # explicitly NOT pre-confirmed
        )
        self.assertFalse(
            result.confirmation_required,
            msg=f"persona was asked for confirmation: {result.summary}",
        )
        self.assertTrue(result.verified, msg=result.summary)


# ────────────────────────────────────────────────────────────────────
#  context_builder honours queued persona override
# ────────────────────────────────────────────────────────────────────


class ContextBuilderPersonaOverrideTests(unittest.TestCase):
    def setUp(self) -> None:
        persona_state.clear()

    def tearDown(self) -> None:
        persona_state.clear()

    def test_no_persona_queued_returns_default_prompt(self) -> None:
        from core.context_builder import build_prompt

        prompt = build_prompt(channel="telegram")
        # Default voice mentions ARIA somewhere
        self.assertIn("ARIA", prompt)

    def test_persona_queued_swaps_voice(self) -> None:
        from core.context_builder import build_prompt

        set_pending(
            PersonaPayload(
                name="personas/test_xx",
                system_prompt="UNIQUE_PERSONA_VOICE_SENTINEL_AAA",
                ttl_turns=1,
            )
        )
        prompt = build_prompt(channel="telegram")
        self.assertIn("UNIQUE_PERSONA_VOICE_SENTINEL_AAA", prompt)
        # consume should have been called → state is now empty
        self.assertIsNone(current())

    def test_persona_override_preserves_aux_blocks(self) -> None:
        """Persona replaces the head, but skills / Memory Tree / KG blocks survive."""
        from core import context_builder

        set_pending(
            PersonaPayload(
                name="personas/test_yy",
                system_prompt="HEAD_REPLACEMENT_TOKEN",
                ttl_turns=1,
            )
        )

        # Force the Memory Tree section to return a sentinel block we
        # can detect.  Patching the function the prompt builder uses.
        with patch.object(
            context_builder,
            "memory_tree_section",
            return_value="MEMTREE_BLOCK_SENTINEL",
        ):
            prompt = context_builder.build_prompt(
                channel="telegram",
                user_message="hello",
            )

        self.assertTrue(prompt.startswith("HEAD_REPLACEMENT_TOKEN"))
        self.assertIn("MEMTREE_BLOCK_SENTINEL", prompt)


if __name__ == "__main__":
    unittest.main()
