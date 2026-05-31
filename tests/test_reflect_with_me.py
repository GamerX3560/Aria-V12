"""Tests for skills/reflect_with_me — TALK skill (Phase F.3)."""

from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _import_skill():
    """Import the reflect_with_me/skill.py file as a uniquely-named module.

    Avoids cross-test collision with skills/resume_builder/skill.py (which
    is also called ``skill``).
    """
    if "reflect_skill" in sys.modules:
        del sys.modules["reflect_skill"]
    path = ROOT / "skills" / "reflect_with_me" / "skill.py"
    spec = importlib.util.spec_from_file_location("reflect_skill", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["reflect_skill"] = module
    spec.loader.exec_module(module)
    return module


class _FakeTree:
    """Minimal MemoryTree double for unit tests."""

    def __init__(self, *, leaves=None, save_raises=None):
        self._leaves = leaves or []
        self._saved = []
        self._save_raises = save_raises

    def list_leaves(self, *, since=None, limit=20):
        return list(self._leaves[:limit])

    def add_leaf(
        self,
        *,
        body,
        domain,
        source,
        kind="markdown",
        title=None,
        tags=None,
    ):
        if self._save_raises is not None:
            raise self._save_raises
        path = Path("/tmp/_fake_reflection.md")
        self._saved.append(
            {"body": body, "domain": domain, "source": source, "path": path}
        )
        return path


class ReflectHappyPathTests(unittest.TestCase):
    def test_three_questions_saves_leaf(self) -> None:
        skill = _import_skill()

        # 3 fixture leaves on disk
        leaves = []
        for i in range(3):
            tmp = Path(f"/tmp/_test_leaf_{i}.md")
            tmp.write_text(f"# Leaf {i}\n\nbody-{i}\n", encoding="utf-8")
            leaves.append({"path": str(tmp)})

        fake_tree = _FakeTree(leaves=leaves)

        brain_reply = {
            "questions": [
                "What's recurring in /tmp/_test_leaf_0.md?",
                "Did /tmp/_test_leaf_1.md surprise you?",
                "Where to next from /tmp/_test_leaf_2.md?",
            ],
            "themes_observed": ["focus", "shipping"],
        }

        with patch("core.memory_tree.get_tree", return_value=fake_tree), patch.object(
            skill,
            "ask_brain",
            return_value=brain_reply,
        ), patch.object(sys, "argv", ["skill.py"]):
            ec = skill.main()

        self.assertEqual(ec, 0)
        self.assertEqual(len(fake_tree._saved), 1)
        saved_body = fake_tree._saved[0]["body"]
        self.assertIn("Reflection —", saved_body)
        self.assertIn("themes observed", saved_body.lower())


class ReflectEmptyTreeTests(unittest.TestCase):
    def test_empty_tree_falls_back(self) -> None:
        skill = _import_skill()
        fake_tree = _FakeTree(leaves=[])

        with patch("core.memory_tree.get_tree", return_value=fake_tree), patch.object(
            sys,
            "argv",
            ["skill.py"],
        ):
            from io import StringIO
            buf = StringIO()
            with patch("sys.stdout", buf):
                ec = skill.main()

        self.assertEqual(ec, 0)
        self.assertIn("nothing filed", buf.getvalue())
        self.assertNotIn("reflection saved at", buf.getvalue())


class ReflectBrainUnavailableTests(unittest.TestCase):
    def test_brain_failure_does_not_crash(self) -> None:
        skill = _import_skill()

        leaves = [{"path": "/tmp/_fake_leaf.md"}]
        Path("/tmp/_fake_leaf.md").write_text("# x\nbody\n", encoding="utf-8")
        fake_tree = _FakeTree(leaves=leaves)

        with patch("core.memory_tree.get_tree", return_value=fake_tree), patch.object(
            skill,
            "ask_brain",
            return_value={"_error": "boom"},
        ), patch.object(sys, "argv", ["skill.py"]):
            from io import StringIO
            buf = StringIO()
            with patch("sys.stdout", buf):
                ec = skill.main()

        self.assertEqual(ec, 0)
        self.assertIn("brain unavailable", buf.getvalue())
        self.assertEqual(len(fake_tree._saved), 0)


class ReflectMalformedJSONTests(unittest.TestCase):
    def test_brain_non_json_treated_as_single_question(self) -> None:
        """ask_brain falls back to plain chat when chat_json returns None."""
        skill = _import_skill()
        with patch("core.ollama_client.ollama") as mock_ollama:
            # chat_json fails (returns None) → falls through to chat()
            mock_ollama.chat_json.return_value = None
            mock_ollama.chat.return_value = "Just a single line, not json"
            payload = skill.ask_brain("prompt")
        self.assertIn("questions", payload)
        self.assertEqual(len(payload["questions"]), 1)
        self.assertIn("Just a single line", payload["questions"][0])


class ReflectPrintOnlyTests(unittest.TestCase):
    def test_print_only_skips_save(self) -> None:
        skill = _import_skill()

        leaves = [{"path": "/tmp/_fake_leaf2.md"}]
        Path("/tmp/_fake_leaf2.md").write_text("# x\nbody\n", encoding="utf-8")
        fake_tree = _FakeTree(leaves=leaves)

        with patch("core.memory_tree.get_tree", return_value=fake_tree), patch.object(
            skill,
            "ask_brain",
            return_value={"questions": ["q1", "q2", "q3"], "themes_observed": []},
        ), patch.object(sys, "argv", ["skill.py", "--print-only"]):
            ec = skill.main()

        self.assertEqual(ec, 0)
        self.assertEqual(len(fake_tree._saved), 0)


class ReflectTokenBudgetTests(unittest.TestCase):
    def test_assemble_block_respects_budget(self) -> None:
        skill = _import_skill()

        # Build many huge leaves
        big = "x" * 16000
        leaves = []
        for i in range(50):
            tmp = Path(f"/tmp/_big_leaf_{i}.md")
            tmp.write_text(big, encoding="utf-8")
            leaves.append({"path": str(tmp)})

        block = skill.assemble_block(leaves, max_tokens=500)
        # 500 tokens × 4 chars/token ≈ 2000 chars budget
        self.assertLess(len(block), 4500)


if __name__ == "__main__":
    unittest.main()
