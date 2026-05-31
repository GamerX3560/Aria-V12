"""
ARIA v11 — Browser-agent unit tests (Phase 1.4)

Covers the parts that don't need a live Playwright session:

  * sensitive-action classifier: heuristic + LLM fallback paths
  * step verification: synchronous fake page produces a valid record
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class SensitiveActionsTest(unittest.TestCase):
    def test_heuristic_purchase(self):
        from core.browser.sensitive_actions import (
            SensitiveCategory,
            heuristic_classify,
        )

        d = heuristic_classify("Click 'Place Order' to complete purchase of $42.")
        self.assertIsNotNone(d)
        self.assertTrue(d.is_sensitive)
        self.assertEqual(d.category, SensitiveCategory.PURCHASE)

    def test_heuristic_benign_returns_none(self):
        """Ambiguous tasks should return None so the LLM is consulted."""
        from core.browser.sensitive_actions import heuristic_classify

        self.assertIsNone(heuristic_classify("Read the top headline on hacker news"))

    def test_classify_failure_fails_closed(self):
        """If structured output blows up, treat as sensitive."""
        from core.browser import sensitive_actions

        with patch.object(
            sensitive_actions,
            "heuristic_classify",
            return_value=None,
        ), patch(
            "core.structured_output.structured.extract",
            side_effect=RuntimeError("boom"),
        ):
            d = sensitive_actions.classify("do something weird and unprecedented")
        self.assertTrue(d.is_sensitive)
        self.assertIn("classifier", d.reason)


class StepVerificationTest(unittest.IsolatedAsyncioTestCase):
    async def test_capture_step_records_url_and_dom_hash(self):
        from core.browser import step_verification

        # Fake Playwright Page: synchronous .url, async screenshot, async evaluate.
        fake_page = MagicMock()
        fake_page.url = "https://example.com/login"

        async def fake_screenshot(path: str):
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)

        async def fake_evaluate(_):
            return "<html><body><h1>Hi</h1></body></html>"

        fake_page.screenshot = fake_screenshot
        fake_page.evaluate = fake_evaluate

        # Stub exec_history so we don't pollute real data during tests.
        with patch("core.exec_history.log_execution") as logged:
            rec = await step_verification.capture_step(
                fake_page, step_label="open_login_page"
            )
        self.assertEqual(rec.url, "https://example.com/login")
        self.assertTrue(rec.dom_hash)
        self.assertTrue(rec.screenshot)
        self.assertTrue(Path(rec.screenshot).is_file())
        self.assertGreater(Path(rec.screenshot).stat().st_size, 0)
        self.assertTrue(logged.called)


if __name__ == "__main__":
    unittest.main()
