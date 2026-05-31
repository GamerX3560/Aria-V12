"""Tests for core/self_grounding — Phase W."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import self_grounding as sg  # noqa: E402


class GroundingDisabledTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_returns_no_ask(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sg.GroundingConfig(
                enabled=False,
                audit_path=Path(tmpdir) / "audit.jsonl",
            )
            result = await sg.check(
                skill_name="rm_skill",
                description="delete files",
                args=["/tmp/x"],
                args_hash="abc",
                declared_tier=3,
                config=cfg,
            )
        self.assertFalse(result.asked)
        self.assertEqual(result.skipped_reason, "disabled")


class TierFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_tier_below_threshold_skips(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sg.GroundingConfig(
                audit_path=Path(tmpdir) / "audit.jsonl",
                min_tier=3,
            )
            result = await sg.check(
                skill_name="read_skill",
                description="read a file",
                args=["/tmp/x"],
                args_hash="abc",
                declared_tier=1,
                config=cfg,
            )
        self.assertFalse(result.asked)
        self.assertEqual(result.skipped_reason, "tier_below_threshold")


class BrainAvailableTests(unittest.IsolatedAsyncioTestCase):
    async def test_high_confidence_no_ask(self) -> None:
        payload = {
            "confidence": 0.95,
            "needs_clarification": False,
            "question": "",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sg.GroundingConfig(
                audit_path=Path(tmpdir) / "audit.jsonl",
                threshold=0.7,
            )
            with patch.object(sg, "_ask_brain", new=AsyncMock(return_value=payload)):
                result = await sg.check(
                    skill_name="rm_skill",
                    description="delete /tmp/foo.txt",
                    args=["/tmp/foo.txt"],
                    args_hash="abc",
                    declared_tier=3,
                    config=cfg,
                )

        self.assertFalse(result.asked)
        self.assertGreaterEqual(result.confidence, 0.9)

    async def test_low_confidence_with_question_asks(self) -> None:
        payload = {
            "confidence": 0.4,
            "needs_clarification": True,
            "question": "delete *all* files in /home/gamerx/projects/old?",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sg.GroundingConfig(
                audit_path=Path(tmpdir) / "audit.jsonl",
                threshold=0.7,
            )
            with patch.object(sg, "_ask_brain", new=AsyncMock(return_value=payload)):
                result = await sg.check(
                    skill_name="rm_skill",
                    description="delete files",
                    args=["/home/gamerx/projects/old"],
                    args_hash="abc",
                    declared_tier=3,
                    config=cfg,
                )

        self.assertTrue(result.asked)
        self.assertIn("delete *all*", result.question)

    async def test_low_confidence_but_no_question_does_not_ask(self) -> None:
        payload = {
            "confidence": 0.3,
            "needs_clarification": True,
            "question": "",  # empty
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sg.GroundingConfig(
                audit_path=Path(tmpdir) / "audit.jsonl",
                threshold=0.7,
            )
            with patch.object(sg, "_ask_brain", new=AsyncMock(return_value=payload)):
                result = await sg.check(
                    skill_name="rm_skill",
                    description="delete",
                    args=[],
                    args_hash="abc",
                    declared_tier=3,
                    config=cfg,
                )

        self.assertFalse(result.asked)


class FailureClosedTests(unittest.IsolatedAsyncioTestCase):
    async def test_brain_unavailable_falls_through(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sg.GroundingConfig(audit_path=Path(tmpdir) / "audit.jsonl")
            with patch.object(sg, "_ask_brain", new=AsyncMock(return_value=None)):
                result = await sg.check(
                    skill_name="rm_skill",
                    description="delete",
                    args=["/tmp/x"],
                    args_hash="abc",
                    declared_tier=3,
                    config=cfg,
                )
        self.assertFalse(result.asked)
        self.assertEqual(result.skipped_reason, "brain_unavailable")


class AuditTests(unittest.IsolatedAsyncioTestCase):
    async def test_every_check_appends_audit_line(self) -> None:
        payload = {
            "confidence": 0.95,
            "needs_clarification": False,
            "question": "",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            audit_path = Path(tmpdir) / "audit.jsonl"
            cfg = sg.GroundingConfig(audit_path=audit_path, threshold=0.7)

            with patch.object(sg, "_ask_brain", new=AsyncMock(return_value=payload)):
                await sg.check(
                    skill_name="rm_skill",
                    description="delete",
                    args=["/tmp/x"],
                    args_hash="abc",
                    declared_tier=3,
                    config=cfg,
                )

            self.assertTrue(audit_path.exists())
            line = audit_path.read_text(encoding="utf-8").strip()
            row = json.loads(line)
            self.assertEqual(row["skill"], "rm_skill")
            self.assertEqual(row["asked"], False)
            self.assertGreaterEqual(row["confidence"], 0.9)


if __name__ == "__main__":
    unittest.main()
