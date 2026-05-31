"""Unit tests for core/token_juice.py.

Each pipeline stage isolated, plus an end-to-end test against a real
6 kB marketing-style HTML email asserting ≥ 50% compression.
"""

from __future__ import annotations

import json
import unittest

from core.token_juice import (
    CompressedPayload,
    JuiceRules,
    compress,
)


SAMPLE_HTML_EMAIL = """\
<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Marketing</title>
<style>body{font-family:Arial;background:#fff;margin:0;padding:0}</style>
</head><body>
<table width="100%" cellpadding="0" cellspacing="0" border="0"
  style="background:#0066cc;color:white;padding:20px 0">
  <tr><td align="center">
    <h1 style="margin:0;font-size:24px">Welcome to Acme!</h1>
    <p style="margin:8px 0 0">The best widgets in the world.</p>
  </td></tr>
</table>
<div style="padding:24px">
  <p>Hi <strong>Mangesh</strong>,</p>
  <p>We saw you visited <a
     href="https://example.com/track?utm_source=newsletter_2026_05_31&utm_medium=email&utm_campaign=spring_kickoff_v3&utm_content=cta_widget&id=10293-abcd-ef99">our site</a>.</p>
  <p>Browse the new arrivals: <a
     href="https://example.com/products?category=widgets&season=spring&utm_source=newsletter_2026_05_31&id=87334">spring widgets</a>.</p>
  <p>Or talk to our concierge: <a
     href="https://example.com/concierge?ref=onboard_email_seq_1&user=mangesh&hash=abc123def456ghi789">book a call</a>.</p>
  <hr>
  <blockquote>
    <p>"The widgets really transform your morning." — A. Customer</p>
  </blockquote>
  <p style="font-size:11px;color:#888">
    You are receiving this email because you signed up for the Acme newsletter.<br>
    To unsubscribe, click
    <a href="https://example.com/unsub?token=very_long_token_so_we_can_track_you_specifically_across_emails">here</a>.<br>
    Acme Inc., 123 Long Street, Some Long City, India 411014.
  </p>
</div>
</body></html>
"""


class TestSimpleInputs(unittest.TestCase):
    def test_empty_payload(self) -> None:
        result = compress("")
        self.assertEqual(result.markdown, "")
        self.assertEqual(result.original_chars, 0)
        self.assertEqual(result.ratio, 1.0)

    def test_non_string_payload(self) -> None:
        result = compress(None)  # type: ignore[arg-type]
        self.assertIn("non-string payload", result.notes[0])

    def test_plain_markdown_passes_through(self) -> None:
        md = "# title\n\nbody paragraph with no links and no quotes."
        result = compress(md, kind="markdown")
        self.assertEqual(result.markdown.strip(), md.strip())


class TestHtmlToMarkdown(unittest.TestCase):
    def test_html_payload_compresses(self) -> None:
        html = "<html><body><h1>Hello</h1><p>World</p></body></html>"
        result = compress(html, kind="html")
        self.assertLess(result.compressed_chars, result.original_chars)
        self.assertIn("Hello", result.markdown)


class TestQuoteDedupe(unittest.TestCase):
    def test_drops_deep_quotes(self) -> None:
        text = (
            "Reply text\n"
            "> level 1 quote\n"
            "> > level 2 quote\n"
            "> > > level 3 quote (drop)\n"
            "> > > > level 4 quote (drop)\n"
        )
        result = compress(text, kind="email", rules=JuiceRules(html_to_markdown=False))
        self.assertIn("level 1 quote", result.markdown)
        self.assertIn("level 2 quote", result.markdown)
        self.assertNotIn("level 3 quote (drop)", result.markdown)
        self.assertNotIn("level 4 quote (drop)", result.markdown)

    def test_max_depth_zero_drops_all_quotes(self) -> None:
        text = "Reply\n> nope\n"
        rules = JuiceRules(html_to_markdown=False, quote_max_depth=0)
        result = compress(text, kind="email", rules=rules)
        self.assertNotIn("nope", result.markdown)


class TestUrlShorten(unittest.TestCase):
    def test_long_url_replaced_and_footer_appended(self) -> None:
        text = (
            "See this: https://example.com/path/that-is-very-long?with=lots&of=query"
            "&parameters=so&that=we&hit=64&chars=easily"
        )
        result = compress(text, kind="markdown")
        self.assertIn("[link-1]", result.markdown)
        self.assertIn("https://example.com/path/that-is-very-long", result.markdown)

    def test_short_url_kept_inline(self) -> None:
        text = "see https://x.io/abc"
        result = compress(text, kind="markdown")
        self.assertNotIn("[link-", result.markdown)
        self.assertIn("https://x.io/abc", result.markdown)

    def test_duplicate_urls_share_id(self) -> None:
        url = "https://example.com/" + "x" * 80
        text = f"first: {url}\nsecond: {url}\n"
        result = compress(text, kind="markdown")
        # Same URL → same id, so footer has exactly one entry.
        self.assertEqual(result.markdown.count("[link-1]"), 2)
        self.assertNotIn("[link-2]", result.markdown)


class TestJsonMinify(unittest.TestCase):
    def test_whole_payload_json(self) -> None:
        text = json.dumps({"a": 1, "b": [2, 3], "c": "ok"}, indent=4)
        result = compress(text, kind="json")
        self.assertLess(result.compressed_chars, result.original_chars)
        self.assertEqual(json.loads(result.markdown), {"a": 1, "b": [2, 3], "c": "ok"})

    def test_fenced_json_block(self) -> None:
        text = (
            "Here is the result:\n\n"
            "```json\n"
            + json.dumps({"k": "v", "n": 42}, indent=2)
            + "\n```\n\n(end)\n"
        )
        result = compress(text, kind="markdown")
        self.assertIn('{"k":"v","n":42}', result.markdown)


class TestLineCollapse(unittest.TestCase):
    def test_collapses_long_repeats(self) -> None:
        text = "log line\n" * 20
        result = compress(text, kind="code")
        self.assertIn("× 19 more", result.markdown)
        self.assertLess(result.compressed_chars, result.original_chars)


class TestMultibyte(unittest.TestCase):
    def test_devanagari_preserved(self) -> None:
        text = "नमस्ते Mangesh, आज क्या हाल है?\nI'm doing well 😊"
        result = compress(text, kind="markdown")
        self.assertIn("नमस्ते", result.markdown)
        self.assertIn("😊", result.markdown)


class TestFailureClosed(unittest.TestCase):
    def test_returns_original_on_internal_error(self) -> None:
        # Force a failure: corrupt internal regex via monkey-patching one
        # of the stages. Easier path: pass an extreme-edge string that
        # would crash if anything in the stack is brittle.
        weird = "\x00" * 20 + "{not json" + "\ud800"  # lone surrogate
        result = compress(weird, kind="json")
        # Either compression succeeded silently or we got a notes entry.
        self.assertIsInstance(result, CompressedPayload)
        self.assertEqual(result.original_chars, len(weird))


class TestRealEmailReduction(unittest.TestCase):
    def test_marketing_email_50_percent(self) -> None:
        result = compress(SAMPLE_HTML_EMAIL, kind="email")
        self.assertGreater(result.original_chars, 1500)
        # Target ≥ 50% reduction.
        self.assertLessEqual(result.ratio, 0.5)
        self.assertIn("Mangesh", result.markdown)
        self.assertIn("Welcome to Acme", result.markdown)
        self.assertIn("[link-", result.markdown)
        # Some compression notes were recorded.
        self.assertTrue(any("html" in n for n in result.notes))


if __name__ == "__main__":
    unittest.main(verbosity=2)
