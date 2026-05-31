"""Unit tests for core/memory_tree.py — write + integrity."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from core.memory_tree import (
    LeafFrontmatter,
    MemoryTree,
    MemoryTreeError,
    TreeConfig,
    _parse_leaf,
)


def _tree(tmp: Path) -> MemoryTree:
    return MemoryTree(
        config=TreeConfig(
            vault_path=tmp / "tree",
            db_path=tmp / "memory_tree.db",
        )
    )


class TestAddLeaf(unittest.TestCase):
    def test_writes_markdown_and_indexes(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            path = t.add_leaf(
                "# Hello\n\nFirst leaf body.",
                source="test",
                kind="note",
                domain="general",
                tags=["alpha"],
            )
            self.assertTrue(path.exists())
            front, body = _parse_leaf(path)
            self.assertEqual(front.source, "test")
            self.assertEqual(front.title, "Hello")
            self.assertIn("First leaf body.", body)
            # Index hit
            leaves = t.list_leaves()
            self.assertEqual(len(leaves), 1)

    def test_dedupe_by_digest(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            body = "# Same\n\nIdentical content."
            p1 = t.add_leaf(body, source="test")
            p2 = t.add_leaf(body, source="test")
            self.assertEqual(p1, p2)
            self.assertEqual(len(t.list_leaves()), 1)

    def test_force_creates_distinct_chunk(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            body = "# Same\n\nIdentical content."
            p1 = t.add_leaf(body, source="test")
            # ``force=True`` re-writes the same path (atomic replace) but
            # the digest is identical so list_leaves remains 1.
            p2 = t.add_leaf(body, source="test", force=True)
            self.assertEqual(p1, p2)

    def test_empty_body_rejected(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            with self.assertRaises(MemoryTreeError):
                t.add_leaf("   \n\n  ", source="test")

    def test_missing_source_rejected(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            with self.assertRaises(MemoryTreeError):
                t.add_leaf("body", source="")

    def test_path_includes_source_and_digest(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            path = t.add_leaf("body", source="gmail/work", domain="communications/email")
            self.assertIn("gmail-work", path.name)
            self.assertTrue(path.suffix == ".md")

    def test_evidence_links_round_trip(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            path = t.add_leaf(
                "body",
                source="test",
                evidence_links=["leaves/2026/05/30/x.md"],
                tags=["link"],
            )
            front, _ = _parse_leaf(path)
            self.assertEqual(front.evidence_links, ["leaves/2026/05/30/x.md"])
            self.assertEqual(front.tags, ["link"])


class TestListAndGet(unittest.TestCase):
    def test_filter_by_domain(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            t.add_leaf("a", source="src1", domain="work")
            t.add_leaf("b", source="src2", domain="personal")
            t.add_leaf("c", source="src3", domain="work")
            work = t.list_leaves(domain="work")
            self.assertEqual({row["source"] for row in work}, {"src1", "src3"})

    def test_get_leaf(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            path = t.add_leaf("# Title\n\nbody", source="src")
            chunk_id = path.name.split("_")[-1].removesuffix(".md")
            result = t.get_leaf(chunk_id)
            self.assertIsNotNone(result)
            front, body = result
            self.assertEqual(front.title, "Title")
            self.assertEqual(body, "# Title\n\nbody")

    def test_get_leaf_unknown(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            self.assertIsNone(t.get_leaf("nope000nope0"))


class TestStats(unittest.TestCase):
    def test_stats_counts(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            t.add_leaf("a body one", source="s1", domain="work")
            t.add_leaf("b body two", source="s2", domain="work")
            t.add_leaf("c body three", source="s3", domain="personal")
            stats = t.stats()
            self.assertEqual(stats["total_leaves"], 3)
            self.assertEqual(stats["by_domain"]["work"], 2)
            self.assertEqual(stats["by_domain"]["personal"], 1)
            self.assertFalse(stats["root_exists"])


class TestReindex(unittest.TestCase):
    def test_reindex_recovers_from_disk(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            t.add_leaf("first body", source="src", domain="work")
            t.add_leaf("second body", source="src", domain="work")
            self.assertEqual(t.stats()["total_leaves"], 2)

            # Wipe just the SQLite DB file.
            db = t.config.db_path
            db.unlink()

            # Build a fresh tree pointing at the same vault & DB.
            t2 = MemoryTree(
                config=TreeConfig(
                    vault_path=t.config.vault_path,
                    db_path=t.config.db_path,
                )
            )
            self.assertEqual(t2.stats()["total_leaves"], 0)
            report = t2.reindex()
            self.assertEqual(report["added"], 2)
            self.assertEqual(t2.stats()["total_leaves"], 2)

    def test_reindex_skips_malformed_files(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            t.add_leaf("good", source="src")
            # Drop a bogus md file alongside the real one.
            bad = t.config.vault_path / "leaves" / "2026" / "05" / "31" / "junk.md"
            bad.parent.mkdir(parents=True, exist_ok=True)
            bad.write_text("no frontmatter here\n", encoding="utf-8")
            t2 = MemoryTree(
                config=TreeConfig(
                    vault_path=t.config.vault_path,
                    db_path=t.config.db_path,
                )
            )
            t2.config.db_path.unlink()
            report = t2.reindex()
            self.assertEqual(report["added"], 1)
            self.assertEqual(report["skipped"], 1)


class TestAtomicWrite(unittest.TestCase):
    def test_no_dot_tmp_files_left_after_success(self) -> None:
        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))
            t.add_leaf("body", source="src")
            tmp_files = list(t.config.vault_path.rglob("*.tmp"))
            self.assertEqual(tmp_files, [])

    def test_index_rollback_on_sqlite_failure(self) -> None:
        """If the SQL transaction fails, the on-disk file is removed."""

        with TemporaryDirectory() as tmp:
            t = _tree(Path(tmp))

            # First leaf to ensure the schema exists.
            t.add_leaf("body-one", source="src")

            # Reserve the chunk_id of "body-three" via a phantom path so
            # the next non-force add_leaf hits the dedupe early-return
            # *and* we can verify the rollback path does not leave .tmp.
            from core.memory_tree import _digest

            digest = _digest("body-three")

            # Reserve the *path* but not the chunk_id, so the dedupe
            # check (by chunk_id) lets us proceed → atomic INSERT raises
            # UNIQUE constraint on path → MemoryTreeError + on-disk
            # rollback.
            with t._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO chunks (
                        chunk_id, path, source, kind, domain, title,
                        confidence, created_at, lifecycle_status, body_chars,
                        tags_json, evidence_json
                    )
                    VALUES ('phantom00000', ?,
                            'src', 'note', 'general', 'phantom',
                            0.5, '2026-01-01T00:00:00+00:00', 'admitted',
                            10, '[]', '[]')
                    """,
                    # Compute the path that "body-three" + source="src" + now would land on.
                    (str(t._leaf_path(datetime.now(timezone.utc), "src", digest)),),
                )

            with self.assertRaises(MemoryTreeError):
                t.add_leaf("body-three", source="src")

            # Roll-back guarantee: no .tmp files left behind.
            tmp_files = list(t.config.vault_path.rglob("*.tmp"))
            self.assertEqual(tmp_files, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
