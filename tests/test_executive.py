"""Unit tests for core/executive.py — gating + dispatch.

No Ollama; the brain call is stubbed via constructor injection.
"""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from core.executive import (
    Executive,
    ExecutiveConfig,
    ExecutiveDecision,
    _parse_decision,
)
from core.goal_stack import GoalKind, GoalStack


def _stack(tmp: Path) -> GoalStack:
    return GoalStack(tmp / "goals.db")


@dataclass
class FakeSkillResult:
    verified: bool
    summary: str = "ok"


class _ExecutiveBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.stack = _stack(self.tmp)
        self.skill_calls: list[tuple[str, list[str]]] = []
        self.notify_calls: list[str] = []

        async def fake_invoke(name: str, *, args=None, channel=None, timeout=None):
            self.skill_calls.append((name, list(args or [])))
            return FakeSkillResult(verified=True)

        async def fake_notify(msg: str, _goal):
            self.notify_calls.append(msg)

        self.fake_invoke = fake_invoke
        self.fake_notify = fake_notify

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def make_executive(self, *, brain_decision: ExecutiveDecision,
                       scheduler_busy: bool = False,
                       config: ExecutiveConfig | None = None) -> Executive:
        async def brain(_goal, _exec):
            return brain_decision

        return Executive(
            config=config or ExecutiveConfig(enabled=True, queue_threshold=2,
                                             user_active_window_s=120),
            goal_stack=self.stack,
            brain_call=brain,
            skill_invoke=self.fake_invoke,
            scheduler_busy=lambda: scheduler_busy,
            operator_notify=self.fake_notify,
        )


class TestSkipReasons(_ExecutiveBase):
    def test_disabled_skips(self) -> None:
        e = self.make_executive(
            brain_decision=ExecutiveDecision(action="wait", confidence=0.0),
            config=ExecutiveConfig(enabled=False),
        )
        tick = asyncio.run(e.tick_once())
        self.assertEqual(tick.skipped_reason, "disabled")

    def test_user_active_skips(self) -> None:
        self.stack.add(kind=GoalKind.STANDING, title="anything", priority=5)
        e = self.make_executive(
            brain_decision=ExecutiveDecision(action="wait", confidence=0.0)
        )
        e.mark_user_active()
        tick = asyncio.run(e.tick_once())
        self.assertEqual(tick.skipped_reason, "user_active")

    def test_queue_full_skips(self) -> None:
        self.stack.add(kind=GoalKind.STANDING, title="anything", priority=5)
        e = self.make_executive(
            brain_decision=ExecutiveDecision(action="wait", confidence=0.0),
            scheduler_busy=True,
        )
        tick = asyncio.run(e.tick_once())
        self.assertEqual(tick.skipped_reason, "queue_full")

    def test_no_goals_skips(self) -> None:
        e = self.make_executive(
            brain_decision=ExecutiveDecision(action="wait", confidence=0.0)
        )
        tick = asyncio.run(e.tick_once())
        self.assertEqual(tick.skipped_reason, "no_goals")


class TestDispatch(_ExecutiveBase):
    def test_dispatch_skill_decision_invokes_executor(self) -> None:
        self.stack.add(kind=GoalKind.STANDING, title="ship v12", priority=5)
        e = self.make_executive(
            brain_decision=ExecutiveDecision(
                action="dispatch_skill",
                confidence=0.9,
                skill_name="git_status_aria",
                skill_args=[],
                rationale="check repo status",
            )
        )
        tick = asyncio.run(e.tick_once())
        self.assertEqual(self.skill_calls, [("git_status_aria", [])])
        self.assertEqual(tick.dispatched_skill, "git_status_aria")
        self.assertTrue(tick.verified)

    def test_below_floor_does_not_dispatch(self) -> None:
        self.stack.add(kind=GoalKind.STANDING, title="x", priority=3)
        e = self.make_executive(
            brain_decision=ExecutiveDecision(
                action="dispatch_skill",
                confidence=0.2,
                skill_name="anything",
            ),
            config=ExecutiveConfig(confidence_floor=0.4, queue_threshold=10),
        )
        tick = asyncio.run(e.tick_once())
        self.assertEqual(self.skill_calls, [])
        self.assertIsNone(tick.dispatched_skill)
        self.assertIn("below confidence floor", " ".join(tick.notes))

    def test_split_goal_creates_subgoals(self) -> None:
        parent = self.stack.add(kind=GoalKind.STANDING, title="grow GitHub", priority=4)
        e = self.make_executive(
            brain_decision=ExecutiveDecision(
                action="split_goal",
                confidence=0.9,
                new_subgoals=["readme polish", "release notes draft"],
            )
        )
        tick = asyncio.run(e.tick_once())
        children = self.stack.descendants(parent.id)
        self.assertEqual(len(children), 2)
        self.assertIn("split into 2 subgoals", " ".join(tick.notes))

    def test_ask_operator_uses_notify_channel(self) -> None:
        self.stack.add(kind=GoalKind.STANDING, title="x", priority=3)
        e = self.make_executive(
            brain_decision=ExecutiveDecision(
                action="ask_operator",
                confidence=0.8,
                operator_question="Which framework should I use for the resume?",
            )
        )
        tick = asyncio.run(e.tick_once())
        self.assertEqual(len(self.notify_calls), 1)
        self.assertIn("framework", self.notify_calls[0])
        self.assertIn("asked operator", " ".join(tick.notes))

    def test_close_goal_marks_status(self) -> None:
        g = self.stack.add(kind=GoalKind.SHORT_TERM, title="finish task")
        e = self.make_executive(
            brain_decision=ExecutiveDecision(
                action="close_goal",
                confidence=0.9,
                target_status="done",
            )
        )
        asyncio.run(e.tick_once())
        closed = self.stack.get(g.id)
        self.assertEqual(closed.status, "done")


class TestChangeTriggers(_ExecutiveBase):
    def test_memory_tree_leaf_added_creates_short_term_goal(self) -> None:
        e = self.make_executive(
            brain_decision=ExecutiveDecision(action="wait", confidence=0.0)
        )
        e.on_memory_tree_leaf_added(Path("/tmp/leaf.md"), domain="work")
        leaves = self.stack.list(kind=GoalKind.SHORT_TERM)
        self.assertEqual(len(leaves), 1)
        self.assertIn("review new memory leaf", leaves[0].title)

    def test_skill_failure_creates_diagnose_goal(self) -> None:
        e = self.make_executive(
            brain_decision=ExecutiveDecision(action="wait", confidence=0.0)
        )
        e.on_skill_failure("email_agent", "tool_missing", summary="argv mismatch")
        items = self.stack.list(kind=GoalKind.SHORT_TERM)
        self.assertEqual(len(items), 1)
        self.assertIn("diagnose email_agent", items[0].title)

    def test_integration_delta_creates_react_goal(self) -> None:
        e = self.make_executive(
            brain_decision=ExecutiveDecision(action="wait", confidence=0.0)
        )
        e.on_integration_delta("github", "new PR review request", priority=4)
        items = self.stack.list(kind=GoalKind.SHORT_TERM)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].priority, 4)


class TestParseDecision(unittest.TestCase):
    def test_parses_valid_json(self) -> None:
        raw = '{"action": "wait", "confidence": 0.5, "rationale": "ok"}'
        d = _parse_decision(raw)
        self.assertEqual(d.action, "wait")

    def test_extracts_object_from_chatter(self) -> None:
        raw = (
            "Sure! Here's my decision:\n"
            '{"action": "dispatch_skill", "confidence": 0.9, "skill_name": "git_status_aria", "rationale": "check"}\n'
            "Hope that helps."
        )
        d = _parse_decision(raw)
        self.assertEqual(d.action, "dispatch_skill")
        self.assertEqual(d.skill_name, "git_status_aria")

    def test_falls_back_to_wait_on_garbage(self) -> None:
        d = _parse_decision("nope, not JSON")
        self.assertEqual(d.action, "wait")
        self.assertEqual(d.confidence, 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
