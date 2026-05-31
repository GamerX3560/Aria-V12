"""Tests for core/multi_intent — Phase G."""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import multi_intent as mi  # noqa: E402


# ─────────────────────────────────────────────────────────────────────
#  Heuristic
# ─────────────────────────────────────────────────────────────────────


class LooksCompoundTests(unittest.TestCase):
    def test_then_connective(self) -> None:
        self.assertTrue(mi.looks_compound("open brave then search benchmarks"))

    def test_three_commas(self) -> None:
        self.assertTrue(
            mi.looks_compound("a thing, another thing, a third thing")
        )

    def test_simple_prompt_is_not_compound(self) -> None:
        self.assertFalse(mi.looks_compound("what's my email count"))

    def test_empty_prompt(self) -> None:
        self.assertFalse(mi.looks_compound(""))


# ─────────────────────────────────────────────────────────────────────
#  Topological order + cycle detection
# ─────────────────────────────────────────────────────────────────────


class TopologicalOrderTests(unittest.TestCase):
    def test_simple_chain(self) -> None:
        ilist = mi.IntentList(
            intents=[
                mi.Intent(id="step_a", description="x"),
                mi.Intent(id="step_b", description="y", depends_on=["step_a"]),
                mi.Intent(id="step_c", description="z", depends_on=["step_b"]),
            ]
        )
        order = [i.id for i in ilist.topological_order()]
        self.assertEqual(order, ["step_a", "step_b", "step_c"])

    def test_cycle_raises(self) -> None:
        ilist = mi.IntentList(
            intents=[
                mi.Intent(id="a", description="x", depends_on=["b"]),
                mi.Intent(id="b", description="y", depends_on=["a"]),
            ]
        )
        with self.assertRaises(ValueError):
            ilist.topological_order()

    def test_unknown_dep_raises(self) -> None:
        ilist = mi.IntentList(
            intents=[mi.Intent(id="a", description="x", depends_on=["ghost"])]
        )
        with self.assertRaises(ValueError):
            ilist.topological_order()


# ─────────────────────────────────────────────────────────────────────
#  JSON parse path
# ─────────────────────────────────────────────────────────────────────


class ParseToIntentListTests(unittest.TestCase):
    def test_clean_json(self) -> None:
        payload = json.dumps(
            {
                "intents": [
                    {
                        "id": "open_brave",
                        "description": "open brave browser",
                        "skill_hint": "browser_agent",
                        "args_hint": ["open"],
                        "depends_on": [],
                    },
                    {
                        "id": "search_web",
                        "description": "search benchmarks",
                        "skill_hint": "browser_agent",
                        "args_hint": ["search", "benchmarks"],
                        "depends_on": ["open_brave"],
                    },
                ]
            }
        )
        ilist = mi._parse_to_intent_list(payload)
        self.assertIsNotNone(ilist)
        assert ilist is not None
        self.assertEqual(len(ilist.intents), 2)

    def test_garbage_returns_none(self) -> None:
        self.assertIsNone(mi._parse_to_intent_list("just a sentence"))

    def test_invalid_dag_returns_none(self) -> None:
        payload = json.dumps(
            {
                "intents": [
                    {"id": "a", "description": "x", "depends_on": ["ghost"]}
                ]
            }
        )
        self.assertIsNone(mi._parse_to_intent_list(payload))

    def test_empty_intents_returns_none(self) -> None:
        self.assertIsNone(mi._parse_to_intent_list('{"intents": []}'))


# ─────────────────────────────────────────────────────────────────────
#  Placeholder substitution
# ─────────────────────────────────────────────────────────────────────


class PlaceholderTests(unittest.TestCase):
    def test_substitution(self) -> None:
        out = mi._substitute_placeholders(
            ["use {{step_a.output}}", "no placeholder here"],
            {"step_a": "VERIFIED hello"},
        )
        self.assertEqual(out, ["use VERIFIED hello", "no placeholder here"])

    def test_unknown_id_left_untouched(self) -> None:
        out = mi._substitute_placeholders(
            ["{{ghost.output}}"],
            {"step_a": "x"},
        )
        self.assertEqual(out, ["{{ghost.output}}"])


# ─────────────────────────────────────────────────────────────────────
#  DAG runner — mocked skill_executor
# ─────────────────────────────────────────────────────────────────────


def _fake_invocation(name, *, verified, summary, confirm=False, elapsed_ms=10):
    return SimpleNamespace(
        skill_name=name,
        verified=verified,
        summary=summary,
        confirmation_required=confirm,
        elapsed_ms=elapsed_ms,
    )


class DagRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_happy_path_chains_summaries(self) -> None:
        ilist = mi.IntentList(
            intents=[
                mi.Intent(
                    id="step_a",
                    description="step a",
                    skill_hint="echo_skill",
                    args_hint=["a"],
                ),
                mi.Intent(
                    id="step_b",
                    description="step b",
                    skill_hint="echo_skill",
                    args_hint=["{{step_a.output}}"],
                    depends_on=["step_a"],
                ),
            ]
        )

        captured_args: list[list[str]] = []

        async def fake_invoke(name, *, args, channel, timeout):
            captured_args.append(list(args))
            return _fake_invocation(name, verified=True, summary=f"VERIFIED {name}:{args}")

        with patch("core.skill_executor.invoke", side_effect=fake_invoke):
            report = await mi.run_dag(ilist)

        self.assertEqual(report.overall_status, "ok")
        self.assertEqual(len(report.results), 2)
        # step_b should have step_a's verified summary substituted
        self.assertEqual(captured_args[0], ["a"])
        self.assertIn("VERIFIED echo_skill:['a']", captured_args[1][0])

    async def test_failure_halts_dag(self) -> None:
        ilist = mi.IntentList(
            intents=[
                mi.Intent(id="step_a", description="x", skill_hint="bad_skill"),
                mi.Intent(
                    id="step_b",
                    description="y",
                    skill_hint="other_skill",
                    depends_on=["step_a"],
                ),
            ]
        )

        async def fake_invoke(name, *, args, channel, timeout):
            return _fake_invocation(
                name, verified=False, summary=f"UNVERIFIED {name}"
            )

        with patch("core.skill_executor.invoke", side_effect=fake_invoke):
            report = await mi.run_dag(ilist)

        statuses = [r.status for r in report.results]
        self.assertEqual(statuses, ["unverified", "skipped"])
        self.assertEqual(report.overall_status, "failed")

    async def test_missing_skill_hint_marks_unverified(self) -> None:
        ilist = mi.IntentList(
            intents=[mi.Intent(id="step_a", description="no skill")]
        )
        report = await mi.run_dag(ilist)
        self.assertEqual(len(report.results), 1)
        self.assertEqual(report.results[0].status, "unverified")
        self.assertIn("no skill_hint", report.results[0].summary)

    async def test_envelope_renders_steps(self) -> None:
        ilist = mi.IntentList(
            intents=[
                mi.Intent(id="step_a", description="x", skill_hint="s"),
                mi.Intent(id="step_b", description="y", skill_hint="s"),
            ]
        )

        async def fake_invoke(name, *, args, channel, timeout):
            return _fake_invocation(name, verified=True, summary=f"ok {name}")

        with patch("core.skill_executor.invoke", side_effect=fake_invoke):
            report = await mi.run_dag(ilist)

        envelope = report.render_envelope()
        self.assertIn("[VERIFIED] multi-intent", envelope)
        self.assertIn("step 1", envelope)
        self.assertIn("step 2", envelope)


if __name__ == "__main__":
    unittest.main()
