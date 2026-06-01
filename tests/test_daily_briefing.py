"""Tests for skills/daily_briefing — Phase P."""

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
    if "brief_skill" in sys.modules:
        del sys.modules["brief_skill"]
    path = ROOT / "skills" / "daily_briefing" / "skill.py"
    spec = importlib.util.spec_from_file_location("brief_skill", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["brief_skill"] = module
    spec.loader.exec_module(module)
    return module


class _FakeTree:
    def __init__(self):
        self.saved = []

    def list_leaves(self, **kw):
        return []

    def add_leaf(self, *, body, domain, source, kind, title=None, tags=None):
        path = Path(f"/tmp/_fake_brief_{len(self.saved)}.md")
        self.saved.append({"body": body, "domain": domain, "path": path})
        return path


class BuildTests(unittest.TestCase):
    def test_all_sections_failure_closed(self):
        skill = _import_skill()
        with patch.object(skill, "fetch_weather", return_value=""), \
             patch.object(skill, "fetch_calendar_today", return_value=[]), \
             patch.object(skill, "fetch_email_summary", return_value=""), \
             patch.object(skill, "fetch_goals", return_value=[]), \
             patch.object(skill, "fetch_github_recent", return_value=[]):
            text = skill.build_briefing()
        # Always emits at least the header + close
        self.assertTrue(len(text) > 10)
        self.assertIn("good morning", text.lower())

    def test_with_weather_and_goals(self):
        skill = _import_skill()
        with patch.object(skill, "fetch_weather", return_value="Pune: Sunny 28C"), \
             patch.object(skill, "fetch_calendar_today", return_value=[]), \
             patch.object(skill, "fetch_email_summary", return_value=""), \
             patch.object(skill, "fetch_goals", return_value=["Ship v12", "Grow GitHub"]), \
             patch.object(skill, "fetch_github_recent", return_value=[]):
            text = skill.build_briefing()
        self.assertIn("Sunny 28C", text)
        self.assertIn("Ship v12", text)

    def test_max_chars_truncates(self):
        skill = _import_skill()
        long_goals = [f"goal-{i}" * 20 for i in range(20)]
        with patch.object(skill, "fetch_weather", return_value=""), \
             patch.object(skill, "fetch_calendar_today", return_value=[]), \
             patch.object(skill, "fetch_email_summary", return_value=""), \
             patch.object(skill, "fetch_goals", return_value=long_goals), \
             patch.object(skill, "fetch_github_recent", return_value=[]):
            text = skill.build_briefing(max_chars=200)
        self.assertLessEqual(len(text), 200)


class WeatherFetchTests(unittest.TestCase):
    def test_failure_returns_empty(self):
        skill = _import_skill()
        with patch("urllib.request.urlopen", side_effect=Exception("no net")):
            self.assertEqual(skill.fetch_weather("Pune"), "")


class FullPathTests(unittest.TestCase):
    def test_main_saves_leaf(self):
        skill = _import_skill()
        fake_tree = _FakeTree()
        with patch("core.memory_tree.get_tree", return_value=fake_tree), \
             patch.object(skill, "build_briefing", return_value="Sample briefing text."), \
             patch.object(sys, "argv", ["s"]):
            buf = StringIO()
            with patch("sys.stdout", buf):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("briefing saved at", buf.getvalue())
        self.assertEqual(len(fake_tree.saved), 1)

    def test_speak_called_when_flag(self):
        skill = _import_skill()
        fake_tree = _FakeTree()
        called = []
        with patch("core.memory_tree.get_tree", return_value=fake_tree), \
             patch.object(skill, "build_briefing", return_value="hi"), \
             patch.object(skill, "maybe_speak", side_effect=lambda t: called.append(t)), \
             patch.object(sys, "argv", ["s", "--speak"]):
            buf = StringIO()
            with patch("sys.stdout", buf):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertEqual(called, ["hi"])

    def test_speak_skipped_default(self):
        skill = _import_skill()
        fake_tree = _FakeTree()
        called = []
        with patch("core.memory_tree.get_tree", return_value=fake_tree), \
             patch.object(skill, "build_briefing", return_value="hi"), \
             patch.object(skill, "maybe_speak", side_effect=lambda t: called.append(t)), \
             patch.object(sys, "argv", ["s"]):
            buf = StringIO()
            with patch("sys.stdout", buf):
                skill.main()
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
