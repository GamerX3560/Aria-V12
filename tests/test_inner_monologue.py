"""Unit tests for core/inner_monologue.py.

The brain call is stubbed via constructor injection. JSONL log goes to
TemporaryDirectory.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from core.inner_monologue import (
    InnerMonologue,
    InnerThought,
    MonologueConfig,
    TickOutcome,
    _parse_thought,
)


def _config(tmp: Path, **overrides) -> MonologueConfig:
    base = MonologueConfig(
        enabled=True,
        tick_seconds=90,
        confidence_threshold=0.7,
        user_active_window_s=300,
        max_per_day=8,
        log_path=tmp / "inner.jsonl",
    )
    for k, v in overrides.items():
        setattr(base, k, v)
    return base


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.pushed: list[tuple[str, str]] = []

        async def fake_push(body: str, channel: str) -> None:
            self.pushed.append((body, channel))

        self.fake_push = fake_push

    def tearDown(self) -> None:
        self.tmpdir.cleanup()


class TestConfidenceGate(_Base):
    def test_below_threshold_silent(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(
                has_thought=True,
                urgency="now",
                channel="telegram",
                confidence=0.5,
                body="anyone home?",
                reasoning="low confidence",
            )

        m = InnerMonologue(
            config=_config(self.tmp),
            brain_call=brain,
            push_fn=self.fake_push,
        )
        outcome = asyncio.run(m.tick_once())
        self.assertFalse(outcome.pushed)
        self.assertEqual(self.pushed, [])
        self.assertIn("below_confidence", outcome.skipped_reason)

    def test_above_threshold_pushes(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(
                has_thought=True,
                urgency="next_idle",
                channel="telegram",
                confidence=0.9,
                body="your PR has been waiting 3 days",
                reasoning="real signal",
            )

        m = InnerMonologue(
            config=_config(self.tmp),
            brain_call=brain,
            push_fn=self.fake_push,
        )
        outcome = asyncio.run(m.tick_once())
        self.assertTrue(outcome.pushed)
        self.assertEqual(self.pushed, [("your PR has been waiting 3 days", "telegram")])


class TestUserActiveBackoff(_Base):
    def test_user_active_blocks_non_now_urgency(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(
                has_thought=True,
                urgency="next_idle",
                channel="telegram",
                confidence=0.9,
                body="hey",
            )

        m = InnerMonologue(
            config=_config(self.tmp),
            brain_call=brain,
            push_fn=self.fake_push,
        )
        m.mark_user_active()
        outcome = asyncio.run(m.tick_once())
        self.assertFalse(outcome.pushed)
        self.assertEqual(outcome.skipped_reason, "user_active")

    def test_now_urgency_breaks_through(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(
                has_thought=True,
                urgency="now",
                channel="telegram",
                confidence=0.95,
                body="urgent thing",
            )

        m = InnerMonologue(
            config=_config(self.tmp),
            brain_call=brain,
            push_fn=self.fake_push,
        )
        m.mark_user_active()
        outcome = asyncio.run(m.tick_once())
        self.assertTrue(outcome.pushed)


class TestSilenceConditions(_Base):
    def test_silent_channel_skips(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(
                has_thought=True,
                urgency="now",
                channel="silent",
                confidence=0.9,
                body="x",
            )

        m = InnerMonologue(config=_config(self.tmp), brain_call=brain, push_fn=self.fake_push)
        outcome = asyncio.run(m.tick_once())
        self.assertFalse(outcome.pushed)
        self.assertIn("channel=silent", outcome.skipped_reason)

    def test_no_thought_skips(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(has_thought=False)

        m = InnerMonologue(config=_config(self.tmp), brain_call=brain, push_fn=self.fake_push)
        outcome = asyncio.run(m.tick_once())
        self.assertFalse(outcome.pushed)
        self.assertEqual(outcome.skipped_reason, "has_thought=false")

    def test_empty_body_skips(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(
                has_thought=True,
                urgency="now",
                channel="telegram",
                confidence=0.9,
                body="",
            )

        m = InnerMonologue(config=_config(self.tmp), brain_call=brain, push_fn=self.fake_push)
        outcome = asyncio.run(m.tick_once())
        self.assertFalse(outcome.pushed)
        self.assertEqual(outcome.skipped_reason, "empty_body")


class TestQuotaAndLogging(_Base):
    def test_daily_quota(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(
                has_thought=True,
                urgency="now",
                channel="telegram",
                confidence=0.9,
                body="hi",
            )

        m = InnerMonologue(
            config=_config(self.tmp, max_per_day=2),
            brain_call=brain,
            push_fn=self.fake_push,
        )
        for _ in range(2):
            asyncio.run(m.tick_once())
        third = asyncio.run(m.tick_once())
        self.assertFalse(third.pushed)
        self.assertEqual(third.skipped_reason, "daily_quota_exceeded")
        self.assertEqual(len(self.pushed), 2)

    def test_jsonl_log_appends_every_tick(self) -> None:
        async def brain(_, __) -> InnerThought:
            return InnerThought(has_thought=False)

        m = InnerMonologue(config=_config(self.tmp), brain_call=brain, push_fn=self.fake_push)
        for _ in range(3):
            asyncio.run(m.tick_once())

        log_path = self.tmp / "inner.jsonl"
        self.assertTrue(log_path.exists())
        rows = [json.loads(line) for line in log_path.read_text().splitlines() if line]
        self.assertEqual(len(rows), 3)
        self.assertFalse(rows[0]["pushed"])

    def test_brain_failure_records_skipped(self) -> None:
        async def brain(_, __) -> InnerThought:
            raise RuntimeError("ollama down")

        m = InnerMonologue(config=_config(self.tmp), brain_call=brain, push_fn=self.fake_push)
        outcome = asyncio.run(m.tick_once())
        self.assertFalse(outcome.pushed)
        self.assertTrue(outcome.skipped_reason.startswith("brain_error"))


class TestParseThought(unittest.TestCase):
    def test_clean_json(self) -> None:
        raw = json.dumps(
            {"has_thought": True, "urgency": "now", "channel": "telegram",
             "confidence": 0.9, "body": "hi", "reasoning": "ok"}
        )
        t = _parse_thought(raw)
        self.assertTrue(t.has_thought)

    def test_garbage_falls_back(self) -> None:
        t = _parse_thought("not json at all")
        self.assertFalse(t.has_thought)
        self.assertEqual(t.urgency, "skip")


if __name__ == "__main__":
    unittest.main(verbosity=2)
