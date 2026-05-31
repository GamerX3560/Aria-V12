"""Unit tests for core/trust_ladder.py.

Each test gets its own temporary SQLite DB so they can run in parallel.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from core.skill_schema import TrustTier
from core.trust_ladder import TrustLadder, TrustQuery, hash_input


def _ladder(tmp: Path) -> TrustLadder:
    return TrustLadder(tmp / "trust.db")


class TestCheck(unittest.TestCase):
    def test_tier0_and_tier1_allow(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            for tier in (TrustTier.READ_ONLY, TrustTier.REVERSIBLE):
                v = ladder.check(TrustQuery("any", "h", tier))
                self.assertEqual(v.decision, "allow")

    def test_tier2_dry_run_initially(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            v = ladder.check(TrustQuery("email_agent", "abc", TrustTier.OUTBOUND))
            self.assertEqual(v.decision, "dry_run")
            self.assertEqual(v.effective_tier, TrustTier.OUTBOUND)

    def test_tier3_always_asks(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            v = ladder.check(TrustQuery("dangerous", "abc", TrustTier.DESTRUCTIVE))
            self.assertEqual(v.decision, "ask")

    def test_tier4_always_asks(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            v = ladder.check(TrustQuery("first", "abc", TrustTier.FIRST_TIME))
            self.assertEqual(v.decision, "ask")


class TestPromotion(unittest.TestCase):
    def test_auto_promote_after_n_confirmations(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            q = TrustQuery("email_agent", "abc", TrustTier.OUTBOUND, promotion_threshold=3)

            # Below threshold → no promotion.
            for _ in range(2):
                ladder.record_confirmation(
                    "email_agent", "abc", channel="cli", decision=True
                )
            self.assertIsNone(ladder.maybe_promote(q))

            # Hit the threshold → promotes to REVERSIBLE.
            ladder.record_confirmation("email_agent", "abc", channel="cli", decision=True)
            new_tier = ladder.maybe_promote(q)
            self.assertEqual(new_tier, TrustTier.REVERSIBLE)

            # Subsequent check returns "allow".
            v = ladder.check(q)
            self.assertEqual(v.decision, "allow")

    def test_destructive_never_promotes(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            q = TrustQuery("rm_rf", "abc", TrustTier.DESTRUCTIVE, promotion_threshold=1)
            ladder.record_confirmation("rm_rf", "abc", channel="cli", decision=True)
            ladder.record_confirmation("rm_rf", "abc", channel="cli", decision=True)
            ladder.record_confirmation("rm_rf", "abc", channel="cli", decision=True)
            self.assertIsNone(ladder.maybe_promote(q))
            v = ladder.check(q)
            self.assertEqual(v.decision, "ask")

    def test_denials_dont_count(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            q = TrustQuery("email_agent", "abc", TrustTier.OUTBOUND, promotion_threshold=2)
            ladder.record_confirmation("email_agent", "abc", channel="cli", decision=False)
            ladder.record_confirmation("email_agent", "abc", channel="cli", decision=False)
            self.assertIsNone(ladder.maybe_promote(q))


class TestManualOps(unittest.TestCase):
    def test_manual_promote_and_demote(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            ladder.manual_promote("email_agent", target_tier=TrustTier.REVERSIBLE)
            v = ladder.check(
                TrustQuery("email_agent", hash_input(["draft"]), TrustTier.OUTBOUND)
            )
            self.assertEqual(v.decision, "allow")

            n = ladder.manual_demote("email_agent")
            self.assertGreaterEqual(n, 1)
            v2 = ladder.check(
                TrustQuery("email_agent", hash_input(["draft"]), TrustTier.OUTBOUND)
            )
            self.assertEqual(v2.decision, "dry_run")


class TestAudit(unittest.TestCase):
    def test_audit_returns_recent_first(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            ladder.record_confirmation("a", "h1", channel="cli", decision=True, note="first")
            ladder.record_confirmation("a", "h2", channel="cli", decision=False, note="second")
            rows = ladder.audit()
            self.assertEqual(rows[0].note, "second")
            self.assertEqual(rows[1].note, "first")

    def test_audit_filter_by_skill(self) -> None:
        with TemporaryDirectory() as tmp:
            ladder = _ladder(Path(tmp))
            ladder.record_confirmation("a", "h", channel="cli", decision=True)
            ladder.record_confirmation("b", "h", channel="cli", decision=True)
            rows = ladder.audit(skill_name="a")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].skill_name, "a")


class TestHashInput(unittest.TestCase):
    def test_deterministic_and_collision_free(self) -> None:
        h1 = hash_input(["send", "x@y"])
        h2 = hash_input(["send", "x@y"])
        h3 = hash_input(["send", "y@x"])
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
