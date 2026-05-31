"""Tests for tiered FTS5 + vector search."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock

from core.memory_tree import MemoryTree, TreeConfig, _build_fts_query


def _tree(tmp: Path) -> MemoryTree:
    return MemoryTree(
        config=TreeConfig(
            vault_path=tmp / "tree",
            db_path=tmp / "memory_tree.db",
        )
    )


def _seed(tree: MemoryTree) -> None:
    """Plant 10 leaves across 5 domains for query routing tests."""

    cases = [
        ("communications/email/work",
         "Pranay sent an email about the v12 launch deadline. We should reply by Friday."),
        ("communications/email/work",
         "College mailing list weekly digest about ADYPU events and announcements."),
        ("work/projects/aria-v12",
         "Phase B-EXEC executive layer landed. Next task: Memory Tree."),
        ("work/projects/aria-v12",
         "Phase C ingest pipeline notes — TokenJuice ratio target 50% on emails."),
        ("reputation/github",
         "GitHub PR #142 still waiting for review three days now. Consider nudging."),
        ("reputation/github",
         "Pinned repo organisation needs a refresh; aria-v11 should lead."),
        ("personal/calendar",
         "Tomorrow's calendar: meeting with Pranay 4 pm; gym 7 am; dinner 9 pm."),
        ("personal/calendar",
         "Doctor appointment next Wednesday at 11 am. Don't forget paperwork."),
        ("learning/papers",
         "Read paper on agentic memory: Zettelkasten note linking improves recall."),
        ("learning/papers",
         "Voyager paper notes: skill library pattern with curriculum + reflection."),
    ]
    for domain, body in cases:
        tree.add_leaf(body, source=domain.replace("/", "-"), domain=domain)


class TestFtsBuilder(unittest.TestCase):
    def test_quotes_unsafe_terms(self) -> None:
        q = _build_fts_query("send email \"on Friday\"")
        # Must keep the quoted segment intact and escape unsafe chars.
        self.assertIn("send", q.lower())
        self.assertIn("email", q.lower())
        self.assertIn("Friday", q)

    def test_handles_punctuation(self) -> None:
        q = _build_fts_query("aria-v12 ! ?")
        # Should not crash; result is a valid FTS5 expression.
        self.assertTrue(q.strip())


class TestTieredSearch(unittest.TestCase):
    def test_email_query_finds_email_domain(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed(t)
            hits = t.search("Pranay email Friday", limit=3)
            self.assertGreaterEqual(len(hits), 1)
            self.assertTrue(hits[0].domain.startswith("communications/email"))

    def test_github_query_finds_reputation_domain(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed(t)
            hits = t.search("github PR review", limit=3)
            self.assertGreaterEqual(len(hits), 1)
            self.assertTrue(hits[0].domain.startswith("reputation/github"))

    def test_calendar_query_finds_personal_domain(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed(t)
            hits = t.search("calendar tomorrow meeting", limit=3)
            self.assertGreaterEqual(len(hits), 1)
            self.assertTrue(hits[0].domain.startswith("personal/calendar"))

    def test_filters_by_domain(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed(t)
            hits = t.search("project", domain="work/projects/aria-v12", limit=5)
            self.assertTrue(all(h.domain == "work/projects/aria-v12" for h in hits))

    def test_filters_by_source(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed(t)
            hits = t.search("Friday", source="communications-email-work", limit=5)
            self.assertTrue(
                all(h.source == "communications-email-work" for h in hits)
            )


class TestEmbedSkip(unittest.TestCase):
    def test_strong_fts_skips_embed(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed(t)

            # Inject a fake embedding provider that records calls.
            embed_fn = MagicMock()
            t._embedding_provider = embed_fn

            t.search("Pranay email Friday meeting", limit=3)
            # We have several leaves containing these tokens; tiered search
            # should NOT need to call the embed provider.
            embed_fn.assert_not_called()


class TestEmptyAndNoMatch(unittest.TestCase):
    def test_empty_query_returns_recent(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed(t)
            hits = t.search("", limit=3)
            self.assertEqual(len(hits), 3)

    def test_unknown_terms_returns_empty(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            _seed(t)
            hits = t.search("zzzzzfoobarunlikely", limit=5)
            self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
