"""ARIA v12 Phase K — Phone bridge client.

Thin Python wrapper around the existing IPC bridge at
``/tmp/aria_bridge.sock``. The bridge already speaks the protocol used
by the standalone ``~/aria/phone_skill`` CLI; this module exposes the
same verbs as a programmatic API so the verifier-aware
``phone_agent_v2`` skill can compose multi-step actions (open app →
OCR screen → tap by text → type → screenshot → verify).

Failure-closed: every method swallows network errors and returns a
sentinel string starting with ``ERROR:``. The skill body checks for
that prefix when deciding whether to abort.

The bridge daemon itself (``android_root_agent.py``) handles the
Tailscale WebSocket back to the phone. Operator-side: start the bridge
via the existing systemd-user unit before invoking the skill.
"""

from __future__ import annotations

import json
import logging
import socket
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger("ARIA.phone_bridge")

DEFAULT_SOCKET = "/tmp/aria_bridge.sock"
DEFAULT_TIMEOUT = 15
SCREENSHOT_TIMEOUT = 30


# ─────────────────────────────────────────────────────────────────────
#  Low-level IPC
# ─────────────────────────────────────────────────────────────────────


def _send(
    payload: dict, *, sock: str = DEFAULT_SOCKET, timeout: int = DEFAULT_TIMEOUT
) -> dict:
    """Blocking JSON-over-Unix-socket request. Returns parsed reply or
    a dict with ``error`` set."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(sock)
        s.sendall(json.dumps(payload).encode("utf-8"))
        data = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
            if len(chunk) < 65536:
                break
        s.close()
        return json.loads(data) if data else {"error": "empty reply"}
    except FileNotFoundError:
        return {"error": "bridge_not_running", "detail": f"socket {sock} missing"}
    except ConnectionRefusedError:
        return {"error": "bridge_refused", "detail": "phone may be disconnected"}
    except (socket.timeout, TimeoutError):
        return {"error": "bridge_timeout", "detail": f"timeout {timeout}s"}
    except Exception as exc:  # pragma: no cover — defensive
        return {"error": "bridge_unknown", "detail": str(exc)}


# ─────────────────────────────────────────────────────────────────────
#  Public primitives — mirror phone_skill CLI 1:1
# ─────────────────────────────────────────────────────────────────────


@dataclass
class PhoneBridge:
    """Programmatic wrapper around ``/tmp/aria_bridge.sock``."""

    socket_path: str = DEFAULT_SOCKET

    # ── status / health ─────────────────────────────────────────────

    def status(self) -> dict:
        return _send({"type": "status"}, sock=self.socket_path, timeout=3)

    def is_connected(self) -> bool:
        s = self.status()
        if s.get("error"):
            return False
        result = s.get("result", {})
        return isinstance(result, dict) and bool(result.get("connected"))

    # ── shell passthrough ───────────────────────────────────────────

    def shell(self, cmd: str, *, timeout: int = DEFAULT_TIMEOUT) -> str:
        reply = _send(
            {"type": "shell", "cmd": cmd},
            sock=self.socket_path,
            timeout=timeout,
        )
        if reply.get("error"):
            return f"ERROR: {reply['error']}: {reply.get('detail', '')}"
        return str(reply.get("result", "")).strip()

    # ── screen ─────────────────────────────────────────────────────

    def screenshot(self) -> str:
        """Returns the path to the saved screenshot or 'ERROR: ...' string."""
        reply = _send(
            {"type": "screenshot"},
            sock=self.socket_path,
            timeout=SCREENSHOT_TIMEOUT,
        )
        if reply.get("error"):
            return f"ERROR: {reply['error']}: {reply.get('detail', '')}"
        result = reply.get("result")
        if isinstance(result, dict):
            return result.get("saved") or "/tmp/phone_screen.png"
        return str(result or "/tmp/phone_screen.png")

    # ── input ──────────────────────────────────────────────────────

    def tap(self, x: int, y: int) -> str:
        return self.shell(f"input tap {int(x)} {int(y)}")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, *, ms: int = 300) -> str:
        return self.shell(
            f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}"
        )

    def type_text(self, text: str) -> str:
        # ADB input text doesn't accept spaces directly — escape with %s
        escaped = text.replace(" ", "%s").replace("'", "")
        return self.shell(f"input text '{escaped}'")

    def keyevent(self, code: int | str) -> str:
        return self.shell(f"input keyevent {code}")

    # ── navigation shortcuts ───────────────────────────────────────

    def home(self) -> str:
        return self.keyevent(3)

    def back(self) -> str:
        return self.keyevent(4)

    def recents(self) -> str:
        return self.keyevent(187)

    # ── apps ───────────────────────────────────────────────────────

    def launch(self, package: str) -> str:
        return self.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1")

    def force_stop(self, package: str) -> str:
        return self.shell(f"am force-stop {package}")

    # ── battery ────────────────────────────────────────────────────

    def battery_level(self) -> Optional[int]:
        result = self.shell("cat /sys/class/power_supply/battery/capacity")
        if result.startswith("ERROR:"):
            return None
        try:
            return int(result.strip())
        except ValueError:
            return None

    def battery_status(self) -> str:
        return self.shell("cat /sys/class/power_supply/battery/status")


# ─────────────────────────────────────────────────────────────────────
#  Singleton
# ─────────────────────────────────────────────────────────────────────


_bridge: Optional[PhoneBridge] = None


def get_bridge(socket_path: str = DEFAULT_SOCKET) -> PhoneBridge:
    global _bridge
    if _bridge is None or _bridge.socket_path != socket_path:
        _bridge = PhoneBridge(socket_path=socket_path)
    return _bridge


def reset_bridge() -> None:
    """Test helper — drop the singleton."""
    global _bridge
    _bridge = None
