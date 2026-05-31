"""Auto-fetch daemon tests — adapter loop, quiet hours, failure isolation."""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import dataclass
from datetime import datetime, time as dt_time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import List, Optional

from core.memory_tree import MemoryTree, TreeConfig
from services.auto_fetch import (
    AutoFetcher,
    AutoFetchConfig,
    FetchedItem,
    LocalDirectoryAdapter,
)


def _tree(tmp: Path) -> MemoryTree:
    return MemoryTree(
        config=TreeConfig(
            vault_path=tmp / "tree",
            db_path=tmp / "memory_tree.db",
        )
    )


@dataclass
class StubAdapter:
    name: str = "stub"
    domain: str = "communications/test"
    cadence_minutes: int = 20
    juice_kind: str = "markdown"
    items: List[FetchedItem] = None
    fail_with: Optional[Exception] = None
    fetch_calls: int = 0

    async def fetch(self, watermark: Optional[str]):  # noqa: D401
        self.fetch_calls += 1
        if self.fail_with is not None:
            raise self.fail_with
        # Return a fresh list so the daemon's iteration isn't repeatable on retries.
        return list(self.items or [])


class TestRunOnce(unittest.TestCase):
    def test_ingests_items(self) -> None:
        with TemporaryDirectory() as tmp:
            tree = _tree(Path(tmp))
            f = AutoFetcher(
                config=AutoFetchConfig(
                    enabled=True,
                    watermark_path=Path(tmp) / "wm.json",
                    quiet_hours=("00:00", "00:00"),  # never quiet
                ),
                tree=tree,
            )
            adapter = StubAdapter(
                items=[
                    FetchedItem(
                        title="hello",
                        body="# hi\n\nbody one",
                        kind="note",
                        domain="communications/test",
                        new_watermark="2026-05-31T01:00:00Z",
                    ),
                    FetchedItem(
                        title="hi2",
                        body="# hi2\n\nbody two",
                        kind="note",
                        domain="communications/test",
                        new_watermark="2026-05-31T02:00:00Z",
                    ),
                ]
            )
            f.register(adapter)
            report = asyncio.run(f.run_once())
            self.assertEqual(report.leaves_added, 2)
            self.assertEqual(report.sources_attempted, 1)
            self.assertEqual(report.watermarks_advanced, 1)
            self.assertEqual(report.failures, [])
            self.assertEqual(tree.stats()["total_leaves"], 2)

    def test_failure_isolated_per_source(self) -> None:
        with TemporaryDirectory() as tmp:
            tree = _tree(Path(tmp))
            f = AutoFetcher(
                config=AutoFetchConfig(
                    enabled=True,
                    watermark_path=Path(tmp) / "wm.json",
                    quiet_hours=("00:00", "00:00"),
                ),
                tree=tree,
            )
            f.register(
                StubAdapter(
                    name="bad",
                    domain="x",
                    fail_with=RuntimeError("auth: 401 Unauthorized"),
                )
            )
            f.register(
                StubAdapter(
                    name="good",
                    domain="y",
                    items=[
                        FetchedItem(
                            body="# good\n\nbody",
                            kind="note",
                            domain="y",
                            new_watermark="ok",
                        )
                    ],
                )
            )
            report = asyncio.run(f.run_once())
            self.assertEqual(report.sources_attempted, 2)
            self.assertEqual(report.leaves_added, 1)
            self.assertEqual(len(report.failures), 1)
            self.assertEqual(report.failures[0]["source"], "bad")
            self.assertEqual(report.failures[0]["failure_tag"], "auth")
            self.assertEqual(tree.stats()["total_leaves"], 1)

    def test_quiet_hours_skips(self) -> None:
        with TemporaryDirectory() as tmp:
            tree = _tree(Path(tmp))
            f = AutoFetcher(
                config=AutoFetchConfig(
                    enabled=True,
                    watermark_path=Path(tmp) / "wm.json",
                    # Always quiet (1-second window covering current second).
                    quiet_hours=("00:00", "23:59"),
                ),
                tree=tree,
                clock_now=lambda: datetime.combine(datetime.now().date(), dt_time(3, 0)),
            )
            f.register(StubAdapter(items=[FetchedItem(body="anything")]))
            report = asyncio.run(f.run_once())
            self.assertTrue(report.skipped_quiet_hours)
            self.assertEqual(report.leaves_added, 0)


class TestLeafCallback(unittest.TestCase):
    def test_callback_fires_per_leaf(self) -> None:
        with TemporaryDirectory() as tmp:
            tree = _tree(Path(tmp))
            calls: list[tuple[Path, str]] = []

            async def cb(path, domain):
                calls.append((path, domain))

            f = AutoFetcher(
                config=AutoFetchConfig(
                    enabled=True,
                    watermark_path=Path(tmp) / "wm.json",
                    quiet_hours=("00:00", "00:00"),
                ),
                tree=tree,
                leaf_callback=cb,
            )
            f.register(
                StubAdapter(
                    items=[
                        FetchedItem(body="# a", domain="x"),
                        FetchedItem(body="# b", domain="x"),
                    ]
                )
            )
            asyncio.run(f.run_once())
            self.assertEqual(len(calls), 2)
            self.assertTrue(all(d == "x" for _, d in calls))


class TestLocalDirectoryAdapter(unittest.TestCase):
    def test_inbox_round_trip(self) -> None:
        with TemporaryDirectory() as tmp:
            tree = _tree(Path(tmp))
            inbox = Path(tmp) / "inbox"
            inbox.mkdir()
            (inbox / "first.md").write_text("# first\n\nleaf one body", encoding="utf-8")
            (inbox / "second.txt").write_text("plain text leaf", encoding="utf-8")

            adapter = LocalDirectoryAdapter(inbox=inbox)
            f = AutoFetcher(
                config=AutoFetchConfig(
                    enabled=True,
                    watermark_path=Path(tmp) / "wm.json",
                    quiet_hours=("00:00", "00:00"),
                ),
                tree=tree,
            )
            f.register(adapter)
            report = asyncio.run(f.run_once())
            self.assertEqual(report.leaves_added, 2)
            # Source files were archived.
            self.assertFalse((inbox / "first.md").exists())
            archived = list((inbox / "_archived").rglob("*"))
            self.assertTrue(any(p.name == "first.md" for p in archived))


class TestStatus(unittest.TestCase):
    def test_status_reports_registered_adapters(self) -> None:
        with TemporaryDirectory() as tmp:
            tree = _tree(Path(tmp))
            f = AutoFetcher(
                config=AutoFetchConfig(
                    enabled=True,
                    watermark_path=Path(tmp) / "wm.json",
                ),
                tree=tree,
            )
            f.register(StubAdapter(name="x", domain="d"))
            status = f.status()
            self.assertTrue(status["enabled"])
            self.assertEqual(len(status["registered_sources"]), 1)
            self.assertEqual(status["registered_sources"][0]["name"], "x")


if __name__ == "__main__":
    unittest.main(verbosity=2)
