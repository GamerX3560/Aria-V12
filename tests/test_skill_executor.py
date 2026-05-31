"""End-to-end tests for core/skill_executor.py.

Builds a synthetic skills tree under TemporaryDirectory, points the
registry at it via ``ARIA_SKILLS_DIR``, and runs the executor on real
subprocess bodies. Each test isolates its trust ladder + metrics DB
so they can run in parallel.
"""

from __future__ import annotations

import asyncio
import importlib
import os
import shutil
import textwrap
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


from core import skill_executor as executor_module
from core import skill_metrics as metrics_module
from core import skill_registry as registry_module
from core import trust_ladder as trust_module
from core.skill_metrics import SkillMetrics, get_metrics
from core.skill_registry import SkillRegistry
from core.skill_schema import (
    SkillFrontmatter,
    TrustTier,
    VerifierRule,
    render_skill_md,
)
from core.trust_ladder import TrustLadder, hash_input


def _write_skill(
    skills_root: Path,
    name: str,
    *,
    description: str = "Test skill",
    body_python: str,
    verifies: list[VerifierRule] | None = None,
    trust_tier: TrustTier = TrustTier.REVERSIBLE,
) -> Path:
    fm = SkillFrontmatter(
        name=name,
        description=description,
        verifies=verifies or [],
        trust_tier=trust_tier,
    )
    folder = skills_root / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(render_skill_md(fm, "Body.\n", drop_defaults=False))
    (folder / "skill.py").write_text(textwrap.dedent(body_python))
    (folder / "skill.py").chmod(0o755)
    return folder


class _ExecutorTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.skills = Path(self.tmpdir.name) / "skills"
        self.skills.mkdir()

        # Isolated registry
        self.registry = SkillRegistry(
            self.skills,
            cache_path=Path(self.tmpdir.name) / "cache.json",
            embed_cache_path=Path(self.tmpdir.name) / "embed.json",
            enable_vector=False,
        )
        registry_module._registry = self.registry  # noqa: SLF001
        # Isolated trust ladder + metrics
        self.trust = TrustLadder(Path(self.tmpdir.name) / "trust.db")
        trust_module._ladder = self.trust  # noqa: SLF001
        self.metrics = SkillMetrics(Path(self.tmpdir.name) / "metrics.db")
        metrics_module._metrics = self.metrics  # noqa: SLF001
        # ARIA_SKILLS_DIR for the registry singleton getter
        self._old_env = os.environ.get("ARIA_SKILLS_DIR")
        os.environ["ARIA_SKILLS_DIR"] = str(self.skills)

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("ARIA_SKILLS_DIR", None)
        else:
            os.environ["ARIA_SKILLS_DIR"] = self._old_env
        registry_module._registry = None  # noqa: SLF001
        trust_module._ladder = None  # noqa: SLF001
        metrics_module._metrics = None  # noqa: SLF001
        self.tmpdir.cleanup()

    async def _invoke(self, name: str, **kwargs):
        # `invoke` re-fetches registry singleton; bypass by walking before each test.
        self.registry.walk()
        return await executor_module.invoke(name, **kwargs)


class TestVerifiedRun(_ExecutorTestBase):
    def test_verifier_passes_on_clean_run(self) -> None:
        _write_skill(
            self.skills,
            "echo_ok",
            body_python="""
            #!/usr/bin/env python3
            import sys
            print("Triaged 7 messages")
            sys.exit(0)
            """,
            verifies=[
                VerifierRule(kind="exit_code", spec="0"),
                VerifierRule(kind="output_matches", spec=r"^Triaged \d+ messages$"),
            ],
        )

        async def run() -> None:
            result = await self._invoke("echo_ok")
            self.assertTrue(result.verified)
            self.assertEqual(result.failure_tag, "ok")
            self.assertIn("[VERIFIED]", result.summary)
            self.assertIn("Triaged 7 messages", result.summary)
            self.assertEqual(result.exit_code, 0)
            # Metric recorded.
            summaries = self.metrics.summary()
            self.assertEqual(len(summaries), 1)
            self.assertEqual(summaries[0].invocations, 1)
            self.assertEqual(summaries[0].success_rate, 1.0)

        asyncio.run(run())

    def test_no_rules_means_exit_code_only(self) -> None:
        _write_skill(
            self.skills,
            "no_rules",
            body_python="""
            #!/usr/bin/env python3
            print("hello")
            """,
        )

        async def run() -> None:
            result = await self._invoke("no_rules")
            self.assertTrue(result.verified)
            self.assertEqual(result.failure_tag, "ok")

        asyncio.run(run())


class TestVerifierBlocked(_ExecutorTestBase):
    def test_verifier_failure_recorded(self) -> None:
        _write_skill(
            self.skills,
            "lying_skill",
            body_python="""
            #!/usr/bin/env python3
            print("All good")
            """,
            verifies=[
                VerifierRule(kind="output_matches", spec=r"^Triaged \d+ messages$"),
            ],
        )

        async def run() -> None:
            result = await self._invoke("lying_skill")
            self.assertFalse(result.verified)
            self.assertEqual(result.failure_tag, "verifier_blocked")
            self.assertIn("[UNVERIFIED]", result.summary)
            self.assertIn("does not match", result.summary)

        asyncio.run(run())

    def test_runtime_error_classified(self) -> None:
        _write_skill(
            self.skills,
            "boom",
            body_python="""
            #!/usr/bin/env python3
            import sys
            sys.exit(2)
            """,
            verifies=[VerifierRule(kind="exit_code", spec="0")],
        )

        async def run() -> None:
            result = await self._invoke("boom")
            self.assertFalse(result.verified)
            self.assertEqual(result.failure_tag, "verifier_blocked")
            self.assertEqual(result.exit_code, 2)

        asyncio.run(run())


class TestTrustLadder(_ExecutorTestBase):
    def test_outbound_returns_dry_run_envelope_first(self) -> None:
        _write_skill(
            self.skills,
            "send_thing",
            description="send a draft email",
            body_python="""
            #!/usr/bin/env python3
            print("sent")
            """,
            trust_tier=TrustTier.OUTBOUND,
        )

        async def run() -> None:
            result1 = await self._invoke("send_thing", args=["to=mangesh"])
            self.assertTrue(result1.confirmation_required)
            self.assertIn("[CONFIRM]", result1.summary)
            self.assertEqual(result1.failure_tag, "trust_blocked")

            result2 = await self._invoke("send_thing", args=["to=mangesh"], confirmed=True)
            self.assertFalse(result2.confirmation_required)
            self.assertTrue(result2.verified)

        asyncio.run(run())

    def test_destructive_always_asks(self) -> None:
        _write_skill(
            self.skills,
            "deleter",
            description="permanently delete records",
            body_python="""
            #!/usr/bin/env python3
            print("gone")
            """,
            trust_tier=TrustTier.DESTRUCTIVE,
        )

        async def run() -> None:
            for _ in range(3):
                r = await self._invoke("deleter", args=["target=x"], confirmed=False)
                self.assertTrue(r.confirmation_required)
                # Mark a confirmation manually.
                self.trust.record_confirmation(
                    "deleter", hash_input(["target=x"], None),
                    channel="cli", decision=True,
                )
            # Even after 3 confirmations, tier 3 still asks.
            r = await self._invoke("deleter", args=["target=x"], confirmed=False)
            self.assertTrue(r.confirmation_required)

        asyncio.run(run())


class TestUnknownAndDisabled(_ExecutorTestBase):
    def test_unknown_skill_returns_envelope(self) -> None:
        async def run() -> None:
            result = await self._invoke("nope_does_not_exist")
            self.assertFalse(result.verified)
            self.assertEqual(result.failure_tag, "tool_missing")
            self.assertIn("[UNKNOWN]", result.summary)

        asyncio.run(run())

    def test_disabled_skill_blocked(self) -> None:
        fm = SkillFrontmatter(
            name="zombie",
            description="parked",
            enabled=False,
            status="deferred",
        )
        folder = self.skills / "zombie"
        folder.mkdir()
        (folder / "SKILL.md").write_text(render_skill_md(fm, "", drop_defaults=False))
        (folder / "skill.py").write_text("print('should not run')\n")

        async def run() -> None:
            result = await self._invoke("zombie")
            self.assertEqual(result.failure_tag, "trust_blocked")
            self.assertIn("[BLOCKED]", result.summary)

        asyncio.run(run())


class TestTimeout(_ExecutorTestBase):
    def test_long_skill_times_out(self) -> None:
        _write_skill(
            self.skills,
            "sleeper",
            body_python="""
            #!/usr/bin/env python3
            import time
            time.sleep(5)
            """,
        )

        async def run() -> None:
            result = await self._invoke("sleeper", timeout=1)
            self.assertEqual(result.failure_tag, "timeout")
            self.assertIn("[TIMED OUT]", result.summary)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
