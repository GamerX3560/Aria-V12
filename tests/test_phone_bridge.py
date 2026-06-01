"""Tests for core/phone_bridge — Phase K IPC wrapper."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import phone_bridge as pb  # noqa: E402


class SocketDispatchTests(unittest.TestCase):
    def test_send_unreachable_returns_error_dict(self) -> None:
        # Use a definitely-non-existent path
        reply = pb._send({"type": "status"}, sock="/tmp/__no_such_aria_sock__", timeout=1)
        self.assertIn("error", reply)
        self.assertEqual(reply["error"], "bridge_not_running")

    def test_shell_unreachable_returns_error_string(self) -> None:
        bridge = pb.PhoneBridge(socket_path="/tmp/__no_such_aria_sock__")
        out = bridge.shell("echo hi", timeout=1)
        self.assertTrue(out.startswith("ERROR:"))


class BridgeBehaviourTests(unittest.TestCase):
    def test_status_failure_marks_disconnected(self) -> None:
        bridge = pb.PhoneBridge(socket_path="/tmp/__no_such_aria_sock__")
        with patch.object(pb, "_send", return_value={"error": "bridge_not_running"}):
            self.assertFalse(bridge.is_connected())

    def test_status_success_with_connected(self) -> None:
        bridge = pb.PhoneBridge()
        with patch.object(
            pb,
            "_send",
            return_value={"result": {"connected": True}},
        ):
            self.assertTrue(bridge.is_connected())

    def test_battery_level_parses_int(self) -> None:
        bridge = pb.PhoneBridge()
        with patch.object(bridge, "shell", return_value="87"):
            self.assertEqual(bridge.battery_level(), 87)

    def test_battery_level_returns_none_on_garbage(self) -> None:
        bridge = pb.PhoneBridge()
        with patch.object(bridge, "shell", return_value="ERROR: bridge_not_running"):
            self.assertIsNone(bridge.battery_level())

    def test_type_text_escapes_spaces(self) -> None:
        bridge = pb.PhoneBridge()
        captured: list[str] = []
        with patch.object(bridge, "shell", side_effect=lambda c, **k: captured.append(c) or "ok"):
            bridge.type_text("hello world")
        self.assertIn("hello%sworld", captured[0])

    def test_tap_passes_int_coords(self) -> None:
        bridge = pb.PhoneBridge()
        captured: list[str] = []
        with patch.object(bridge, "shell", side_effect=lambda c, **k: captured.append(c) or "ok"):
            bridge.tap(540, 1820)
        self.assertEqual(captured[0], "input tap 540 1820")


class SingletonTests(unittest.TestCase):
    def test_get_bridge_returns_same_instance(self) -> None:
        pb.reset_bridge()
        b1 = pb.get_bridge()
        b2 = pb.get_bridge()
        self.assertIs(b1, b2)

    def test_get_bridge_with_different_path_replaces(self) -> None:
        pb.reset_bridge()
        b1 = pb.get_bridge("/tmp/sock_a")
        b2 = pb.get_bridge("/tmp/sock_b")
        self.assertIsNot(b1, b2)
        self.assertEqual(b2.socket_path, "/tmp/sock_b")


if __name__ == "__main__":
    unittest.main()
