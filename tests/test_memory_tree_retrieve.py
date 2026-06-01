"""Tests for the root → branch → leaf retrieve walker."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from core.memory_tree import MemoryTree, TreeConfig


def _tree(tmp: Path) -> MemoryTree:
    return MemoryTree(
        config=TreeConfig(
            vault_path=tmp / "tree",
            db_path=tmp / "memory_tree.db",
        )
    )


def _seed_summaries(tree: MemoryTree) -> None:
    """Plant a root + 3 branch summaries + leaves so the walker has all 3 layers to pull from."""

    # Force the vault layout to exist before we write summaries.
    tree._ensure()
    vault = tree.config.vault_path
    (vault / "root.md").write_text(
        "Mangesh is shipping ARIA v12. Phase B and B-EXEC are done; Phase C is in flight.\n"
        "Current focus: Memory Tree, then Auto-fetch.\n",
        encoding="utf-8",
    )
    (vault / "domains" / "work" / "projects" / "aria-v12").mkdir(parents=True, exist_ok=True)
    (vault / "domains" / "work" / "projects" / "aria-v12" / "_summary.md").write_text(
        "# aria-v12\n\nPhase B (skill folders) and B-EXEC (executive layer) shipped. "
        "Phase C in flight: Memory Tree, TokenJuice, Auto-fetch.\n",
        encoding="utf-8",
    )
    (vault / "domains" / "communications" / "email" / "work").mkdir(parents=True, exist_ok=True)
    (vault / "domains" / "communications" / "email" / "work" / "_summary.md").write_text(
        "# Work mail\n\nPranay asked about v12 launch deadline. The college sent two reminders.\n",
        encoding="utf-8",
    )
    (vault / "domains" / "personal" / "calendar").mkdir(parents=True, exist_ok=True)
    (vault / "domains" / "personal" / "calendar" / "_summary.md").write_text(
        "# Calendar\n\nDoctor Wednesday 11am. Pranay meeting Thursday 4pm.\n",
        encoding="utf-8",
    )

    tree.add_leaf(
        "Pranay sent an email about the v12 launch deadline. Reply by Friday.",
        source="comms-email-work",
        domain="communications/email/work",
    )
    tree.add_leaf(
        "Phase C ingest pipeline notes - TokenJuice ratio target 50% on emails.",
        source="aria-v12",
        domain="work/projects/aria-v12",
    )
    tree.add_leaf(
        "Tomorrow calendar: meeting with Pranay 4pm; gym 7am.",
        source="calendar",
        domain="personal/calendar",
    )


class TestBudget(unittest.TestCase):
    def test_zero_budget_returns_empty(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed_summaries(t)
            self.assertEqual(t.retrieve("anything", max_tokens=0), "")

    def test_respects_token_budget(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed_summaries(t)
            out = t.retrieve("v12 launch deadline", max_tokens=200)
            # ~200 tokens ≈ 800 chars upper bound on text length.
            self.assertLessEqual(len(out) // 4, 200)

    def test_includes_root_layer(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed_summaries(t)
            out = t.retrieve("v12 status", max_tokens=400)
            self.assertIn("ARIA v12", out)


class TestLayerOrdering(unittest.TestCase):
    def test_email_query_pulls_email_branch(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed_summaries(t)
            out = t.retrieve("Pranay email Friday", max_tokens=600)
            self.assertIn("Pranay", out)
            # Branch path should appear as an H2 in the output.
            self.assertIn("communications/email/work", out)

    def test_calendar_query_pulls_calendar_branch(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed_summaries(t)
            out = t.retrieve("calendar tomorrow", max_tokens=600)
            self.assertIn("personal/calendar", out)


class TestEmptyTree(unittest.TestCase):
    def test_empty_returns_empty_string(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            self.assertEqual(t.retrieve("anything", max_tokens=600), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
