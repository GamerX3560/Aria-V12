"""Unit tests for core/personality_ocean.py.

No Ollama. The drift check is exercised by patching the brain call.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from core.personality_ocean import (
    DEFAULT_OCEAN,
    DriftReport,
    OceanVector,
    Personality,
)


class TestOceanVector(unittest.TestCase):
    def test_defaults(self) -> None:
        v = OceanVector()
        self.assertEqual(v.O, 0.85)
        self.assertEqual(v.E, 0.40)

    def test_clamp_via_validation(self) -> None:
        with self.assertRaises(ValueError):
            OceanVector(O=1.5)
        with self.assertRaises(ValueError):
            OceanVector(N=-0.1)


class TestLoadFromYaml(unittest.TestCase):
    def test_missing_file_uses_defaults(self) -> None:
        with TemporaryDirectory() as tmp:
            p = Personality.load_from_yaml(Path(tmp) / "no_such_file.yaml")
            self.assertEqual(p.ocean.O, DEFAULT_OCEAN["O"])

    def test_partial_override(self) -> None:
        with TemporaryDirectory() as tmp:
            ident = Path(tmp) / "identity.yaml"
            ident.write_text(
                yaml.safe_dump({"personality": {"ocean": {"E": 0.6}}}),
                encoding="utf-8",
            )
            p = Personality.load_from_yaml(ident)
            self.assertAlmostEqual(p.ocean.E, 0.6)
            self.assertEqual(p.ocean.O, DEFAULT_OCEAN["O"])

    def test_invalid_yaml_falls_back(self) -> None:
        with TemporaryDirectory() as tmp:
            ident = Path(tmp) / "identity.yaml"
            ident.write_text(": not yaml :", encoding="utf-8")
            p = Personality.load_from_yaml(ident)
            self.assertEqual(p.ocean.O, DEFAULT_OCEAN["O"])

    def test_clamps_out_of_range_values(self) -> None:
        with TemporaryDirectory() as tmp:
            ident = Path(tmp) / "identity.yaml"
            ident.write_text(
                yaml.safe_dump({"personality": {"ocean": {"E": 5.0, "O": -0.5}}}),
                encoding="utf-8",
            )
            p = Personality.load_from_yaml(ident)
            self.assertEqual(p.ocean.E, 1.0)
            self.assertEqual(p.ocean.O, 0.0)


class TestSystemPromptSection(unittest.TestCase):
    def test_section_includes_vector_and_voice(self) -> None:
        p = Personality(ocean=OceanVector())
        text = p.system_prompt_section()
        self.assertIn("[PERSONALITY]", text)
        self.assertIn("O=0.85", text)
        self.assertIn("Hindi/Hinglish", text)
        self.assertIn("[/PERSONALITY]", text)


class TestDriftDetection(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.cache = Path(self.tmpdir.name) / "drift.json"
        self.p = Personality(ocean=OceanVector(), drift_cache_path=self.cache)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_no_replies_returns_zero(self) -> None:
        report = asyncio.run(self.p.detect_drift([]))
        self.assertEqual(report.drift_score, 0.0)
        self.assertEqual(report.nearest_dimension, "none")
        self.assertEqual(report.sample_count, 0)

    def test_brain_returns_high_drift(self) -> None:
        async def fake_brain(_: str) -> str:
            return json.dumps(
                {
                    "drift_score": 0.8,
                    "nearest_dimension": "E",
                    "suggestion": "stay direct, avoid corporate-speak",
                }
            )

        report = asyncio.run(
            self.p.detect_drift(["pretty intense reply", "another"], brain_call=fake_brain)
        )
        self.assertGreater(report.drift_score, 0.5)
        self.assertEqual(report.nearest_dimension, "E")
        self.assertIn("direct", report.suggestion)

    def test_brain_failure_returns_zero_drift(self) -> None:
        async def boom(_: str) -> str:
            raise RuntimeError("ollama unreachable")

        report = asyncio.run(
            self.p.detect_drift(["x"], brain_call=boom)
        )
        self.assertEqual(report.drift_score, 0.0)
        self.assertEqual(report.nearest_dimension, "none")

    def test_brain_returns_garbage_handled(self) -> None:
        async def garbage(_: str) -> str:
            return "definitely not json"

        report = asyncio.run(
            self.p.detect_drift(["x"], brain_call=garbage)
        )
        self.assertEqual(report.drift_score, 0.0)

    def test_drift_cache_round_trip(self) -> None:
        async def fake(_: str) -> str:
            return json.dumps({"drift_score": 0.4, "nearest_dimension": "C"})

        asyncio.run(self.p.detect_drift(["x"], brain_call=fake))
        cached = self.p.last_drift()
        self.assertIsNotNone(cached)
        self.assertEqual(cached.nearest_dimension, "C")


class TestReinforcementInjection(unittest.TestCase):
    def test_below_threshold_yields_empty(self) -> None:
        p = Personality(ocean=OceanVector())
        empty = p.reinforcement_injection(
            DriftReport(drift_score=0.2, nearest_dimension="C")
        )
        self.assertEqual(empty, "")

    def test_above_threshold_emits_block(self) -> None:
        p = Personality(ocean=OceanVector())
        block = p.reinforcement_injection(
            DriftReport(drift_score=0.7, nearest_dimension="E", suggestion="stay direct")
        )
        self.assertIn("[PERSONALITY-REINFORCE]", block)
        self.assertIn("E", block)
        self.assertIn("stay direct", block)


if __name__ == "__main__":
    unittest.main(verbosity=2)
