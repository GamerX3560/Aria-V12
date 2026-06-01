"""Tests for skills/ingest_document — Phase R."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _import_skill():
    if "ingest_skill" in sys.modules:
        del sys.modules["ingest_skill"]
    path = ROOT / "skills" / "ingest_document" / "skill.py"
    spec = importlib.util.spec_from_file_location("ingest_skill", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ingest_skill"] = module
    spec.loader.exec_module(module)
    return module


class _FakeTree:
    def __init__(self):
        self.saved = []

    def add_leaf(self, *, body, domain, source, kind, title=None, tags=None, evidence_links=None):
        path = Path(f"/tmp/_fake_ingest_{len(self.saved)}.md")
        self.saved.append({"body": body, "domain": domain, "path": path})
        return path


class DomainInferenceTests(unittest.TestCase):
    def test_resume(self):
        skill = _import_skill()
        self.assertEqual(skill.infer_domain("MyResume.pdf", "Software Engineer..."), "personal/career")

    def test_paper(self):
        skill = _import_skill()
        self.assertEqual(skill.infer_domain("paper.pdf", "Abstract: this paper proposes..."), "research/papers")

    def test_invoice(self):
        skill = _import_skill()
        self.assertEqual(skill.infer_domain("invoice_2026.pdf", "Tax Invoice"), "finance/receipts")

    def test_default_slug(self):
        skill = _import_skill()
        self.assertEqual(skill.infer_domain("Notes-On-Linux.txt", "random body"), "documents/notes_on_linux")


class ExtractTests(unittest.TestCase):
    def test_text_file(self):
        skill = _import_skill()
        with patch("pathlib.Path.read_text", return_value="hello world"):
            self.assertEqual(skill.extract(Path("/tmp/a.txt")), "hello world")


class FullPathTests(unittest.TestCase):
    def test_happy_path(self):
        skill = _import_skill()
        fake_tree = _FakeTree()
        # Use a real tmp file so the existence check passes
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("This is a research paper about local agents. Abstract follows.")
            tmp = Path(fh.name)
        try:
            with patch("core.memory_tree.get_tree", return_value=fake_tree), \
                 patch.object(
                     skill, "summarize",
                     return_value={"summary": "A short distillation.", "key_facts": ["a", "b"]},
                 ), \
                 patch.object(sys, "argv", ["s", "--file", str(tmp)]):
                buf = StringIO()
                with patch("sys.stdout", buf):
                    ec = skill.main()
            self.assertEqual(ec, 0)
            self.assertIn("ingested:", buf.getvalue())
            self.assertEqual(len(fake_tree.saved), 1)
            self.assertEqual(fake_tree.saved[0]["domain"], "research/papers")
            self.assertIn("A short distillation.", fake_tree.saved[0]["body"])
        finally:
            tmp.unlink(missing_ok=True)

    def test_missing_file(self):
        skill = _import_skill()
        with patch.object(sys, "argv", ["s", "--file", "/no/such/file.pdf"]):
            buf = StringIO()
            with patch("sys.stdout", buf):
                ec = skill.main()
        self.assertEqual(ec, 1)
        self.assertIn("[ERROR] ingest", buf.getvalue())

    def test_brain_failure_still_saves(self):
        skill = _import_skill()
        fake_tree = _FakeTree()
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("body content")
            tmp = Path(fh.name)
        try:
            with patch("core.memory_tree.get_tree", return_value=fake_tree), \
                 patch.object(skill, "summarize", return_value={"summary": "", "key_facts": []}), \
                 patch.object(sys, "argv", ["s", "--file", str(tmp)]):
                buf = StringIO()
                with patch("sys.stdout", buf):
                    ec = skill.main()
            self.assertEqual(ec, 0)
            self.assertEqual(len(fake_tree.saved), 1)
        finally:
            tmp.unlink(missing_ok=True)

    def test_domain_override(self):
        skill = _import_skill()
        fake_tree = _FakeTree()
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("body")
            tmp = Path(fh.name)
        try:
            with patch("core.memory_tree.get_tree", return_value=fake_tree), \
                 patch.object(skill, "summarize", return_value={"summary": "", "key_facts": []}), \
                 patch.object(sys, "argv", ["s", "--file", str(tmp), "--domain", "custom/x"]):
                buf = StringIO()
                with patch("sys.stdout", buf):
                    skill.main()
            self.assertEqual(fake_tree.saved[0]["domain"], "custom/x")
        finally:
            tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
