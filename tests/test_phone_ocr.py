"""Tests for core/phone_ocr — Phase K UI element finder."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import phone_ocr as po  # noqa: E402


def _make_bbox(x_min, y_min, x_max, y_max):
    """EasyOCR returns 4 corner points clockwise from top-left."""
    return [
        (x_min, y_min),
        (x_max, y_min),
        (x_max, y_max),
        (x_min, y_max),
    ]


def _fake_reader_with(results):
    reader = MagicMock()
    reader.readtext = MagicMock(return_value=results)
    return reader


class FindTextTests(unittest.TestCase):
    def setUp(self) -> None:
        po._reader = None  # reset cache

    def test_no_matches_returns_empty(self) -> None:
        reader = _fake_reader_with(
            [
                (_make_bbox(10, 10, 100, 50), "Cancel", 0.95),
                (_make_bbox(10, 60, 100, 100), "Save", 0.92),
            ]
        )
        with patch.object(po, "_get_reader", return_value=reader), patch(
            "pathlib.Path.exists", return_value=True
        ):
            matches = po.find_text("/tmp/dummy.png", "Send")
        self.assertEqual(matches, [])

    def test_substring_match_top_score(self) -> None:
        reader = _fake_reader_with(
            [
                (_make_bbox(0, 0, 100, 50), "Send Message", 0.95),
                (_make_bbox(0, 60, 100, 100), "Cancel", 0.90),
            ]
        )
        with patch.object(po, "_get_reader", return_value=reader), patch(
            "pathlib.Path.exists", return_value=True
        ):
            matches = po.find_text("/tmp/dummy.png", "Send")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].text, "Send Message")
        # Centre of bbox(0,0,100,50)
        self.assertEqual(matches[0].x, 50)
        self.assertEqual(matches[0].y, 25)

    def test_case_insensitive_default(self) -> None:
        reader = _fake_reader_with(
            [(_make_bbox(0, 0, 100, 50), "SEND", 0.95)]
        )
        with patch.object(po, "_get_reader", return_value=reader), patch(
            "pathlib.Path.exists", return_value=True
        ):
            matches = po.find_text("/tmp/dummy.png", "send")
        self.assertEqual(len(matches), 1)

    def test_case_sensitive_off_match(self) -> None:
        reader = _fake_reader_with(
            [(_make_bbox(0, 0, 100, 50), "send", 0.95)]
        )
        with patch.object(po, "_get_reader", return_value=reader), patch(
            "pathlib.Path.exists", return_value=True
        ):
            matches = po.find_text(
                "/tmp/dummy.png", "SEND", case_sensitive=True
            )
        self.assertEqual(matches, [])

    def test_min_confidence_filter(self) -> None:
        reader = _fake_reader_with(
            [
                (_make_bbox(0, 0, 100, 50), "Send", 0.99),
                (_make_bbox(0, 60, 100, 100), "Send", 0.20),  # below floor
            ]
        )
        with patch.object(po, "_get_reader", return_value=reader), patch(
            "pathlib.Path.exists", return_value=True
        ):
            matches = po.find_text("/tmp/dummy.png", "Send", min_confidence=0.5)
        self.assertEqual(len(matches), 1)
        self.assertGreater(matches[0].confidence, 0.9)

    def test_results_sorted_by_score(self) -> None:
        reader = _fake_reader_with(
            [
                (_make_bbox(0, 0, 100, 50), "Send Now", 0.70),
                (_make_bbox(0, 60, 100, 100), "Send", 0.99),
            ]
        )
        with patch.object(po, "_get_reader", return_value=reader), patch(
            "pathlib.Path.exists", return_value=True
        ):
            matches = po.find_text("/tmp/dummy.png", "Send")
        self.assertEqual(matches[0].confidence, 0.99)

    def test_missing_image_returns_empty(self) -> None:
        with patch.object(po, "_get_reader", return_value=_fake_reader_with([])):
            matches = po.find_text("/tmp/__no_such_image.png", "anything")
        self.assertEqual(matches, [])

    def test_no_easyocr_returns_empty(self) -> None:
        with patch.object(po, "_get_reader", return_value=None), patch(
            "pathlib.Path.exists", return_value=True
        ):
            matches = po.find_text("/tmp/dummy.png", "anything")
        self.assertEqual(matches, [])

    def test_empty_query_returns_empty(self) -> None:
        with patch("pathlib.Path.exists", return_value=True):
            self.assertEqual(po.find_text("/tmp/dummy.png", ""), [])
            self.assertEqual(po.find_text("/tmp/dummy.png", "   "), [])


class FindFirstTests(unittest.TestCase):
    def test_returns_top_match(self) -> None:
        po._reader = None
        reader = _fake_reader_with(
            [
                (_make_bbox(0, 0, 100, 50), "Send", 0.99),
                (_make_bbox(0, 60, 100, 100), "Send More", 0.80),
            ]
        )
        with patch.object(po, "_get_reader", return_value=reader), patch(
            "pathlib.Path.exists", return_value=True
        ):
            best = po.find_first("/tmp/dummy.png", "Send")
        self.assertIsNotNone(best)
        assert best is not None
        self.assertEqual(best.confidence, 0.99)

    def test_returns_none_when_no_match(self) -> None:
        po._reader = None
        reader = _fake_reader_with([])
        with patch.object(po, "_get_reader", return_value=reader), patch(
            "pathlib.Path.exists", return_value=True
        ):
            best = po.find_first("/tmp/dummy.png", "anything")
        self.assertIsNone(best)


if __name__ == "__main__":
    unittest.main()
