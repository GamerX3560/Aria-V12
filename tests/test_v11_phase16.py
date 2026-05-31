"""
ARIA v11 — Phase 1.6 follow-up tests.

Covers:
  * services/skill_discovery.py  — frontmatter parser, scorer, end-to-end run
  * core/browser/tracing.py      — TraceRecorder lifecycle (no Playwright)
  * bin/aria                     — CLI dispatch (`aria help`, `aria diagnostics`)
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ─── services/skill_discovery.py ────────────────────────────────────────────


class SkillDiscoveryParseTest(unittest.TestCase):
    def test_frontmatter_parser_handles_simple_block(self):
        from services.skill_discovery import _parse_frontmatter

        text = "---\nname: file-organizer\ndescription: Tidies files.\n---\n# Body\n"
        meta = _parse_frontmatter(text)
        self.assertEqual(meta["name"], "file-organizer")
        self.assertEqual(meta["description"], "Tidies files.")

    def test_frontmatter_parser_no_block(self):
        from services.skill_discovery import _parse_frontmatter

        self.assertEqual(_parse_frontmatter("# Just a heading"), {})

    def test_first_paragraph_extractor(self):
        from services.skill_discovery import _extract_first_paragraph

        text = "---\nname: x\n---\n# Title\n\nThe body paragraph.\n\nAnother."
        out = _extract_first_paragraph(text)
        self.assertEqual(out, "The body paragraph.")


class SkillDiscoveryScorerTest(unittest.TestCase):
    def test_scoring_prefers_keyword_matches_and_installed_tools(self):
        from services.skill_discovery import SkillCandidate, score

        cand_a = SkillCandidate(
            name="email-helper",
            description="Send emails via gmail and update github issues.",
            source_repo="awesome-codex-skills",
            source_path="x",
        )
        cand_b = SkillCandidate(
            name="paid-thing",
            description="Use the openai api for cloud-only inference (subscription).",
            source_repo="x",
            source_path="x",
        )

        scored = score(
            [cand_a, cand_b],
            exec_keywords={"emails", "github"},
            installed={"git"},
            existing=set(),
        )
        self.assertEqual(scored[0].name, "email-helper")
        self.assertGreater(scored[0].score, scored[1].score)
        self.assertTrue(scored[1].paid_flagged)

    def test_name_collision_penalty(self):
        from services.skill_discovery import SkillCandidate, score

        cand = SkillCandidate(
            name="email-agent",
            description="Send emails.",
            source_repo="x",
            source_path="x",
        )
        scored = score(
            [cand],
            exec_keywords=set(),
            installed=set(),
            existing={"email_agent"},
        )
        self.assertTrue(scored[0].name_collision)

    def test_run_discovery_writes_report(self):
        """End-to-end: scan reference_repos and verify both files exist."""
        from services import skill_discovery

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(skill_discovery, "OUT_DIR", Path(tmp)):
                out = skill_discovery.run_discovery(top_n=5)
            # Assertions must run while tmp dir is still alive.
            self.assertIn(out["status"], ("ok", "empty"))
            if out["status"] == "ok":
                self.assertTrue(Path(out["json"]).is_file())
                self.assertTrue(Path(out["md"]).is_file())


# ─── core/browser/tracing.py ────────────────────────────────────────────────


class TraceRecorderTest(unittest.IsolatedAsyncioTestCase):
    async def test_start_returns_false_when_context_lacks_tracing(self):
        from core.browser.tracing import TraceRecorder

        # Bare object — no tracing attribute.
        rec = TraceRecorder(label="x")
        ok = await rec.start(object())
        self.assertFalse(ok)
        self.assertIsNotNone(rec.error)

    async def test_full_lifecycle_with_fake_tracing(self):
        from core.browser import tracing as trc

        # Build a fake Playwright context exposing async tracing.start/stop.
        fake_tracing = MagicMock()
        fake_tracing.start = AsyncMock()
        fake_tracing.stop = AsyncMock(
            side_effect=lambda path: Path(path).write_bytes(b"PK\x03\x04")
        )
        fake_ctx = MagicMock()
        fake_ctx.tracing = fake_tracing

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(trc, "TRACE_DIR", Path(tmp)):
                rec = trc.TraceRecorder(label="search")
                ok = await rec.start(fake_ctx)
                self.assertTrue(ok)
                path = await rec.stop()
                self.assertIsNotNone(path)
                self.assertTrue(path.is_file())
                self.assertEqual(path.suffix, ".zip")

        fake_tracing.start.assert_awaited_once()
        fake_tracing.stop.assert_awaited_once()

    async def test_attach_to_history_uses_exec_history(self):
        from core.browser.tracing import TraceRecorder

        rec = TraceRecorder(label="task")
        rec._started_at = 100.0
        rec._stopped_at = 102.5
        rec._path = Path("/tmp/fake.zip")

        with patch("core.exec_history.log_execution") as logged:
            rec.attach_to_history()
        self.assertTrue(logged.called)
        kwargs = logged.call_args.kwargs
        self.assertEqual(kwargs.get("context"), "browser_trace")
        self.assertTrue(kwargs.get("success"))


# ─── bin/aria CLI ───────────────────────────────────────────────────────────


class AriaCLITest(unittest.TestCase):
    BIN = ROOT / "bin" / "aria"

    def test_cli_help_prints_usage(self):
        self.assertTrue(self.BIN.is_file())
        proc = subprocess.run(
            [str(self.BIN), "help"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0)
        # The first line of usage must mention 'ARIA'.
        self.assertIn("ARIA", proc.stdout)
        self.assertIn("diagnostics", proc.stdout)
        self.assertIn("rollback", proc.stdout)

    def test_cli_unknown_command_exits_2(self):
        proc = subprocess.run(
            [str(self.BIN), "definitely-not-a-real-cmd"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown command", proc.stderr)

    def test_cli_rollback_requires_argument(self):
        proc = subprocess.run(
            [str(self.BIN), "rollback"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
