"""Tests for skills/email_triage — Phase L."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _import_skill():
    if "triage_skill" in sys.modules:
        del sys.modules["triage_skill"]
    path = ROOT / "skills" / "email_triage" / "skill.py"
    spec = importlib.util.spec_from_file_location("triage_skill", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["triage_skill"] = module
    spec.loader.exec_module(module)
    return module


class _FakeTree:
    def __init__(self, *, leaves=None):
        self._leaves = leaves or []
        self.saved = []

    def list_leaves(self, *, since=None, source=None, limit=50):
        return list(self._leaves[:limit])

    def add_leaf(self, *, body, domain, source, kind, title=None, tags=None):
        path = Path(f"/tmp/_fake_triage_{len(self.saved)}.md")
        self.saved.append({"body": body, "path": path, "domain": domain})
        return path


def _email_leaf(idx: int, body: str = None) -> dict:
    """Build a fake leaf row matching tree.list_leaves output."""
    if body is None:
        body = f"Body of email {idx}"
    tmp = Path(f"/tmp/_test_email_leaf_{idx}.md")
    tmp.write_text(body, encoding="utf-8")
    return {
        "kind": "email",
        "title": f"Subject {idx}",
        "account": "alice@example.com",
        "created_at": "2026-05-31T08:00:00",
        "domain": "email/alice_example_com",
        "path": str(tmp),
    }


# ─────────────────────────────────────────────────────────────────────


class GatherTests(unittest.TestCase):
    def test_filter_by_account(self) -> None:
        skill = _import_skill()
        leaf_a = _email_leaf(1)
        leaf_b = _email_leaf(2)
        leaf_b["account"] = "bob@example.com"
        fake_tree = _FakeTree(leaves=[leaf_a, leaf_b])

        with patch("core.memory_tree.get_tree", return_value=fake_tree):
            out = skill.gather_emails(
                since_hours=24, max_emails=10, account="alice@example.com"
            )

        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["account"], "alice@example.com")

    def test_skips_non_email_leaves(self) -> None:
        skill = _import_skill()
        leaf = _email_leaf(1)
        leaf["kind"] = "markdown"  # not an email
        fake_tree = _FakeTree(leaves=[leaf])
        with patch("core.memory_tree.get_tree", return_value=fake_tree):
            out = skill.gather_emails(since_hours=24, max_emails=10)
        self.assertEqual(out, [])


class ClassifyTests(unittest.TestCase):
    def test_valid_classification_passes(self) -> None:
        skill = _import_skill()
        with patch("core.ollama_client.ollama") as mock_ollama:
            mock_ollama.chat_json.return_value = {
                "category": "URGENT",
                "reason": "deadline tomorrow",
                "proposed_action": "reply by EOD",
                "confidence": 0.9,
            }
            out = skill.classify(
                {"title": "x", "account": "a@b.com", "body": "deadline tomorrow"}
            )
        self.assertEqual(out["category"], "URGENT")

    def test_unknown_category_returns_none(self) -> None:
        skill = _import_skill()
        with patch("core.ollama_client.ollama") as mock_ollama:
            mock_ollama.chat_json.return_value = {
                "category": "WHATEVER",  # invalid
                "reason": "x",
                "proposed_action": "y",
                "confidence": 0.5,
            }
            out = skill.classify(
                {"title": "x", "account": "a@b.com", "body": "x"}
            )
        self.assertIsNone(out)

    def test_brain_failure_returns_none(self) -> None:
        skill = _import_skill()
        with patch("core.ollama_client.ollama") as mock_ollama:
            mock_ollama.chat_json.side_effect = RuntimeError("boom")
            out = skill.classify(
                {"title": "x", "account": "a@b.com", "body": "x"}
            )
        self.assertIsNone(out)


class FullPathTests(unittest.TestCase):
    def test_empty_tree_falls_back(self) -> None:
        skill = _import_skill()
        with patch("core.memory_tree.get_tree", return_value=_FakeTree(leaves=[])), patch.object(
            sys, "argv", ["skill.py"]
        ):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("no email leaves filed", buf.getvalue())
        self.assertNotIn("triage saved at", buf.getvalue())

    def test_happy_path_saves_report(self) -> None:
        skill = _import_skill()
        leaves = [_email_leaf(i) for i in range(3)]
        fake_tree = _FakeTree(leaves=leaves)

        with patch("core.memory_tree.get_tree", return_value=fake_tree), patch.object(
            skill,
            "classify",
            return_value={
                "category": "INFORMATIONAL",
                "reason": "blog update",
                "proposed_action": "no action",
                "confidence": 0.7,
            },
        ), patch.object(sys, "argv", ["skill.py"]):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf):
                ec = skill.main()

        self.assertEqual(ec, 0)
        self.assertIn("triage saved at", buf.getvalue())
        self.assertEqual(len(fake_tree.saved), 1)
        body = fake_tree.saved[0]["body"]
        self.assertIn("Counts by category", body)
        self.assertIn("INFORMATIONAL", body)


if __name__ == "__main__":
    unittest.main()
