"""Unit tests for core/goal_stack.py.

Each test gets its own SQLite DB under TemporaryDirectory.
"""

from __future__ import annotations

import time
import unittest
from datetime import timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from core.goal_stack import (
    Goal,
    GoalKind,
    GoalStack,
    GoalStatus,
    _utcnow,
)


def _stack(tmp: Path) -> GoalStack:
    return GoalStack(tmp / "goals.db")


class TestCRUD(unittest.TestCase):
    def test_add_and_get(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            g = s.add(kind=GoalKind.STANDING, title="ship v12", priority=5)
            self.assertEqual(g.title, "ship v12")
            self.assertEqual(g.priority, 5)
            self.assertEqual(g.status, GoalStatus.OPEN.value)
            again = s.get(g.id)
            self.assertEqual(again.id, g.id)
            self.assertEqual(again.title, "ship v12")

    def test_update_changes_fields_and_audit(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            g = s.add(kind=GoalKind.SHORT_TERM, title="draft about")
            updated = s.update(g.id, priority=4, description="LinkedIn About refresh")
            self.assertEqual(updated.priority, 4)
            self.assertEqual(updated.description, "LinkedIn About refresh")
            audit = s.audit()
            self.assertGreaterEqual(len(audit), 2)  # added + updated
            self.assertEqual(audit[0].action, "updated")

    def test_close_sets_status(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            g = s.add(kind=GoalKind.ATOMIC, title="open browser")
            closed = s.close(g.id)
            self.assertEqual(closed.status, GoalStatus.DONE.value)

    def test_close_rejects_non_terminal_status(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            g = s.add(kind=GoalKind.ATOMIC, title="x")
            with self.assertRaises(ValueError):
                s.close(g.id, status=GoalStatus.OPEN)

    def test_unknown_field_rejected_in_update(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            g = s.add(kind=GoalKind.STANDING, title="x")
            with self.assertRaises(ValueError):
                s.update(g.id, totally_invented_field=42)


class TestList(unittest.TestCase):
    def test_list_filters_by_kind_and_status(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            s.add(kind=GoalKind.STANDING, title="a")
            s.add(kind=GoalKind.STANDING, title="b")
            s.add(kind=GoalKind.ATOMIC, title="c")
            opens = s.list(kind=GoalKind.STANDING)
            self.assertEqual({g.title for g in opens}, {"a", "b"})

    def test_list_descendants(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            parent = s.add(kind=GoalKind.STANDING, title="grow github")
            child = s.add(
                kind=GoalKind.SHORT_TERM,
                title="readme polish",
                parent_id=parent.id,
            )
            kids = s.descendants(parent.id)
            self.assertEqual({k.id for k in kids}, {child.id})


class TestPickNext(unittest.TestCase):
    def test_pick_higher_priority_first(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            low = s.add(kind=GoalKind.STANDING, title="low", priority=2)
            high = s.add(kind=GoalKind.STANDING, title="high", priority=5)
            picked = s.pick_next(kind=GoalKind.STANDING)
            self.assertEqual(picked.id, high.id)

    def test_pick_recency_breaks_ties(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            old = s.add(kind=GoalKind.STANDING, title="old", priority=3)
            time.sleep(1.05)  # ensure mtime/created_at differs
            new = s.add(kind=GoalKind.STANDING, title="new", priority=3)
            picked = s.pick_next(kind=GoalKind.STANDING)
            self.assertEqual(picked.id, new.id)

    def test_pick_returns_none_when_empty(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            self.assertIsNone(s.pick_next(kind=GoalKind.STANDING))


class TestMarkProgress(unittest.TestCase):
    def test_mark_progress_updates_timestamp_and_picks_first(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            old = s.add(kind=GoalKind.STANDING, title="old", priority=3)
            new = s.add(kind=GoalKind.STANDING, title="new", priority=3)
            time.sleep(1.05)
            s.mark_progress(old.id, note="touched")
            picked = s.pick_next(kind=GoalKind.STANDING)
            self.assertEqual(picked.id, old.id)


class TestSeedFromIdentity(unittest.TestCase):
    def _write_identity(self, tmp: Path, entries) -> Path:
        path = tmp / "identity.yaml"
        path.write_text(
            yaml.safe_dump({"goals": {"standing": entries}}),
            encoding="utf-8",
        )
        return path

    def test_seed_inserts_new_goals(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            ident = self._write_identity(
                Path(tmp),
                [
                    {"title": "ship v12", "priority": 5},
                    {"title": "stay healthy", "priority": 3},
                ],
            )
            n = s.seed_from_identity(ident)
            self.assertEqual(n, 2)
            self.assertEqual(len(s.list(kind=GoalKind.STANDING)), 2)

    def test_seed_idempotent(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            ident = self._write_identity(
                Path(tmp), [{"title": "ship v12", "priority": 5}]
            )
            s.seed_from_identity(ident)
            n2 = s.seed_from_identity(ident)
            self.assertEqual(n2, 0)
            self.assertEqual(len(s.list(kind=GoalKind.STANDING)), 1)

    def test_seed_tolerates_string_entries(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            ident = self._write_identity(
                Path(tmp), ["ship v12", "stay healthy"]
            )
            n = s.seed_from_identity(ident)
            self.assertEqual(n, 2)


class TestCounts(unittest.TestCase):
    def test_counts_by_kind(self) -> None:
        with TemporaryDirectory() as tmp:
            s = _stack(Path(tmp))
            s.add(kind=GoalKind.STANDING, title="a")
            s.add(kind=GoalKind.STANDING, title="b")
            s.add(kind=GoalKind.ATOMIC, title="c")
            counts = s.counts_by_kind()
            self.assertEqual(counts[GoalKind.STANDING.value], 2)
            self.assertEqual(counts[GoalKind.ATOMIC.value], 1)
            self.assertEqual(counts[GoalKind.SHORT_TERM.value], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
