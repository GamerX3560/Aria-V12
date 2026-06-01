"""Tests for skills/phone_agent_v2 — Phase K (composable phone agent)."""

from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _import_skill():
    if "phone_skill_mod" in sys.modules:
        del sys.modules["phone_skill_mod"]
    path = ROOT / "skills" / "phone_agent_v2" / "skill.py"
    spec = importlib.util.spec_from_file_location("phone_skill_mod", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["phone_skill_mod"] = module
    spec.loader.exec_module(module)
    return module


class _FakeBridge:
    """Drop-in replacement for core.phone_bridge.PhoneBridge."""

    def __init__(self, *, connected=True, battery=87, screenshot_path="/tmp/phone_screen.png"):
        self._connected = connected
        self._battery = battery
        self._screenshot = screenshot_path
        self.calls: list[tuple[str, tuple]] = []

    def is_connected(self) -> bool:
        return self._connected

    def battery_level(self):
        return self._battery

    def battery_status(self):
        return "Charging"

    def shell(self, cmd: str, *, timeout: int = 15):
        self.calls.append(("shell", (cmd,)))
        if cmd.startswith("pm list packages"):
            return ""
        return "Events injected: 1" if "monkey" in cmd else "ok"

    def launch(self, package: str):
        self.calls.append(("launch", (package,)))
        return "Events injected: 1"

    def force_stop(self, package: str):
        self.calls.append(("force_stop", (package,)))
        return "ok"

    def screenshot(self) -> str:
        self.calls.append(("screenshot", ()))
        return self._screenshot

    def tap(self, x: int, y: int) -> str:
        self.calls.append(("tap", (x, y)))
        return "ok"

    def swipe(self, x1, y1, x2, y2, *, ms=300):
        self.calls.append(("swipe", (x1, y1, x2, y2)))
        return "ok"

    def type_text(self, text: str) -> str:
        self.calls.append(("type", (text,)))
        return "ok"


# ─────────────────────────────────────────────────────────────────────


class StatusTests(unittest.TestCase):
    def test_connected(self) -> None:
        skill = _import_skill()
        with patch("core.phone_bridge.get_bridge", return_value=_FakeBridge()):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(sys, "argv", ["s", "status"]):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("phone:", buf.getvalue())
        self.assertIn("87", buf.getvalue())

    def test_disconnected_returns_1(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge(connected=False)
        with patch("core.phone_bridge.get_bridge", return_value=bridge):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(sys, "argv", ["s", "status"]):
                ec = skill.main()
        self.assertEqual(ec, 1)
        self.assertIn("[ERROR]", buf.getvalue())


class OpenCloseTests(unittest.TestCase):
    def test_open_known_app(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge()
        with patch("core.phone_bridge.get_bridge", return_value=bridge):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "open", "whatsapp"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("opened whatsapp", buf.getvalue())
        self.assertIn("com.whatsapp", buf.getvalue())

    def test_unknown_app_errors(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge()
        with patch("core.phone_bridge.get_bridge", return_value=bridge):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "open", "doesnotexist"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 1)
        self.assertIn("[ERROR]", buf.getvalue())

    def test_close_known_app(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge()
        with patch("core.phone_bridge.get_bridge", return_value=bridge):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "close", "youtube"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("closed youtube", buf.getvalue())


class ScreenshotTests(unittest.TestCase):
    def test_happy_path(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge(screenshot_path="/tmp/phone_screen.png")
        with patch("core.phone_bridge.get_bridge", return_value=bridge):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "screenshot"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("screenshot saved at /tmp/phone_screen.png", buf.getvalue())


class TapTests(unittest.TestCase):
    def test_tap_with_match(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge()
        from core.phone_ocr import Match

        match = Match(
            text="Send",
            x=540,
            y=1820,
            width=180,
            height=72,
            confidence=0.92,
        )
        with patch("core.phone_bridge.get_bridge", return_value=bridge), patch(
            "core.phone_ocr.find_first", return_value=match
        ):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "tap", "Send"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("tapped 'Send' at (540, 1820)", buf.getvalue())
        self.assertIn(("tap", (540, 1820)), bridge.calls)

    def test_tap_no_match(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge()
        with patch("core.phone_bridge.get_bridge", return_value=bridge), patch(
            "core.phone_ocr.find_first", return_value=None
        ):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "tap", "GhostButton"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 1)
        self.assertIn("[ERROR]", buf.getvalue())
        self.assertIn("no UI text matched", buf.getvalue())


class FindTests(unittest.TestCase):
    def test_find_returns_top3(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge()
        from core.phone_ocr import Match

        matches = [
            Match(text=f"Item {i}", x=100 + i * 50, y=200, width=80, height=40, confidence=0.9 - i * 0.1)
            for i in range(5)
        ]
        with patch("core.phone_bridge.get_bridge", return_value=bridge), patch(
            "core.phone_ocr.find_text", return_value=matches
        ):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "find", "Item"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 0)
        out = buf.getvalue()
        self.assertIn("found 5 matches", out)
        # JSON portion should contain only top-3
        json_start = out.index("{")
        payload = json.loads(out[json_start:])
        self.assertEqual(len(payload["matches"]), 3)


class TypeAndScrollTests(unittest.TestCase):
    def test_type(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge()
        with patch("core.phone_bridge.get_bridge", return_value=bridge):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "type", "running late"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("typed 'running late'", buf.getvalue())
        self.assertIn(("type", ("running late",)), bridge.calls)

    def test_scroll_down(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge()
        with patch("core.phone_bridge.get_bridge", return_value=bridge):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "scroll", "down"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("scrolled down", buf.getvalue())


class BatteryTests(unittest.TestCase):
    def test_battery_returns_level(self) -> None:
        skill = _import_skill()
        bridge = _FakeBridge(battery=42)
        with patch("core.phone_bridge.get_bridge", return_value=bridge):
            from io import StringIO

            buf = StringIO()
            with patch("sys.stdout", buf), patch.object(
                sys, "argv", ["s", "battery"]
            ):
                ec = skill.main()
        self.assertEqual(ec, 0)
        self.assertIn("battery 42%", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
