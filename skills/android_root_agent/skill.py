"""
ARIA v9 — Android Root Agent Bridge

The ARIA-side WebSocket server that your phone's Magisk module connects to.

Architecture:
  Phone (Magisk Module)  ←──── WebSocket ────→  This Server (ARIA PC)
         ↑                                              ↑
  aria_agent (Go)               skills/android_root_agent.py (Python)
  runs as root                  ARIA uses this to call commands

Setup:
  1. Flash aria-android-agent.zip in Magisk
  2. Set your PC's IP in the module config or use Tailscale
  3. Start this bridge: python3 -m skills.android_root_agent
  4. The phone connects automatically on boot
"""

import asyncio
import json
import base64
import logging
import os
import time
from pathlib import Path
from typing import Optional, Dict

log = logging.getLogger("ARIA.android_agent")

# ─── Optional websockets import ──────────────────────────────
try:
    import websockets

    WEBSOCKETS_AVAILABLE = True
except ImportError:
    WEBSOCKETS_AVAILABLE = False
    log.warning("websockets not installed. Run: pip install websockets")

ARIA_DIR = Path.home() / "aria"
BRIDGE_STATE_PATH = ARIA_DIR / "memory" / "android_bridge.json"

AUTH_TOKEN = "aria_gamerx_root_2026"  # Must match config.json on the phone


# ─── Bridge State ─────────────────────────────────────────────
class AndroidBridge:
    """
    Manages the persistent WebSocket connection between ARIA and the phone.

    Exposes a clean async API:
        bridge = AndroidBridge()
        # Start IPC server alongside WebSocket bridge
    await asyncio.gather(
        bridge.start_server(),
        _ipc_server(bridge),
    )

        result = await bridge.shell("pm list packages")
        screenshot = await bridge.screenshot()      # returns PNG bytes
        db = await bridge.pull_file("/data/data/com.whatsapp/databases/msgstore.db")
    """

    def __init__(self, host: str = "0.0.0.0", port: int = 9999):
        self.host = host
        self.port = port
        self._phone_ws = None  # Active websocket connection to phone
        self._pending: Dict[str, asyncio.Future] = {}
        self._msg_id = 0
        self._connected = False
        self._server = None

        # Try to load token from config
        global AUTH_TOKEN
        try:
            cfg_path = ARIA_DIR / "nexus_data" / "magisk" / "config.json.template"
            if cfg_path.exists():
                import json as _json

                cfg = _json.loads(cfg_path.read_text())
                if cfg.get("auth_token"):
                    AUTH_TOKEN = cfg["auth_token"]
        except Exception:
            pass

    async def start_server(self):
        """Start the WebSocket server."""
        if not WEBSOCKETS_AVAILABLE:
            log.error("Cannot start: pip install websockets")
            return

        from websockets.asyncio.server import serve as ws_serve

        self._server = await ws_serve(self._handle_phone, self.host, self.port)
        log.info(f"📱 Android Bridge listening on ws://{self.host}:{self.port}")
        print(f"📱 ARIA Android Bridge: ws://0.0.0.0:{self.port}")
        print("   Waiting for phone to connect...")
        await self._server.serve_forever()

    async def _handle_phone(self, websocket):
        """Handle new WebSocket connection from phone."""
        ip = websocket.remote_address[0] if websocket.remote_address else "?"

        # Auth check — websockets v14+ uses websocket.request.headers
        token = ""
        for attr in ["request", None]:
            try:
                if attr:
                    token = websocket.request.headers.get("X-Auth-Token", "")
                else:
                    token = websocket.request_headers.get("X-Auth-Token", "")
                break
            except AttributeError:
                continue
        if token != AUTH_TOKEN:
            log.warning(f"❌ Rejected connection from {ip} — bad auth token")
            await websocket.close(1008, "Unauthorized")
            return

        log.info(f"📱 Phone authenticated and connected from {ip}")
        print(f"📱 Phone connected! ({ip})")

        self._phone_ws = websocket
        self._connected = True
        self._save_state(
            {"connected": True, "phone_ip": ip, "connected_at": time.time()}
        )

        try:
            async for raw_msg in websocket:
                try:
                    msg = json.loads(raw_msg)
                    msg_id = msg.get("id")

                    if msg_id and msg_id in self._pending:
                        # This is a response to one of our commands
                        future = self._pending.pop(msg_id)
                        if not future.done():
                            future.set_result(msg)
                    else:
                        # Unsolicited message (telemetry, notifications)
                        await self._handle_telemetry(msg)

                except json.JSONDecodeError:
                    log.warning(f"Non-JSON from phone: {raw_msg[:100]}")

        except Exception as e:
            log.warning(f"Phone disconnected: {e}")
        finally:
            self._phone_ws = None
            self._connected = False
            self._save_state({"connected": False})
            print("📱 Phone disconnected. Waiting for reconnect...")

    async def _handle_telemetry(self, msg: dict):
        """Handle unsolicited events from phone (notifications, etc.)"""
        msg_type = msg.get("type", "")
        if msg_type == "notification":
            log.info(
                f"📳 Phone notification: {msg.get('app')} — {msg.get('text', '')[:80]}"
            )
        elif msg_type == "battery":
            level = msg.get("level", -1)
            if level < 20:
                log.warning(f"🔋 Phone battery low: {level}%")
        else:
            log.debug(f"Phone telemetry: {msg}")

    # ─── Command API ──────────────────────────────────────────

    async def _send_command(self, cmd_type: str, **kwargs) -> Optional[dict]:
        """Send a command to the phone and wait for response."""
        if not self._connected or not self._phone_ws:
            log.error("No phone connected.")
            return None

        self._msg_id += 1
        msg_id = str(self._msg_id)

        payload = {"id": msg_id, "type": cmd_type, **kwargs}

        future = asyncio.get_event_loop().create_future()
        self._pending[msg_id] = future

        try:
            await self._phone_ws.send(json.dumps(payload))

            # Wait up to 30 seconds for response
            result = await asyncio.wait_for(future, timeout=30)
            return result
        except asyncio.TimeoutError:
            self._pending.pop(msg_id, None)
            log.error(f"Command '{cmd_type}' timed out after 30s")
            return None
        except Exception as e:
            self._pending.pop(msg_id, None)
            log.error(f"Command '{cmd_type}' error: {e}")
            return None

    async def shell(self, command: str) -> str:
        """Run a root shell command on the phone. Returns stdout+stderr."""
        resp = await self._send_command("shell", cmd=command)
        if not resp:
            return "Error: No response"
        if resp.get("error"):
            return f"Error: {resp['error']}"
        return resp.get("data", "")

    async def screenshot(self) -> Optional[bytes]:
        """Take a screenshot of the phone. Returns PNG bytes."""
        resp = await self._send_command("screen")
        if not resp or resp.get("error"):
            log.error(f"Screenshot failed: {resp}")
            return None
        b64 = resp.get("data", "")
        if b64:
            return base64.b64decode(b64)
        return None

    async def save_screenshot(self, path: str = None) -> Optional[str]:
        """Take a screenshot and save to disk. Returns saved path."""
        data = await self.screenshot()
        if not data:
            return None
        out = path or str(ARIA_DIR / "memory" / f"phone_screen_{int(time.time())}.png")
        with open(out, "wb") as f:
            f.write(data)
        return out

    async def pull_file(self, remote_path: str) -> Optional[bytes]:
        """Pull any file from phone (root required for /data paths). Returns bytes."""
        resp = await self._send_command("pull_db", data=remote_path)
        if not resp or resp.get("error"):
            log.error(f"File pull failed: {resp}")
            return None
        b64 = resp.get("data", "")
        if b64:
            return base64.b64decode(b64)
        return None

    async def tap(self, x: int, y: int) -> bool:
        """Tap the phone screen at coordinates (x, y)."""
        result = await self.shell(f"input tap {x} {y}")
        return "Error" not in str(result)

    async def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> bool:
        """Swipe from (x1,y1) to (x2,y2)."""
        result = await self.shell(f"input swipe {x1} {y1} {x2} {y2} {ms}")
        return "Error" not in str(result)

    async def type_text(self, text: str) -> bool:
        """Type text into the focused field."""
        # Escape special chars for shell
        escaped = text.replace(" ", "%s").replace("'", "\\'")
        result = await self.shell(f"input text '{escaped}'")
        return "Error" not in str(result)

    async def start_app(self, package: str, activity: str = None) -> bool:
        """Launch an Android app."""
        if activity:
            cmd = f"am start -n {package}/{activity}"
        else:
            cmd = f"monkey -p {package} -c android.intent.category.LAUNCHER 1"
        result = await self.shell(cmd)
        return "Error" not in str(result)

    async def get_installed_apps(self) -> list:
        """List all user-installed apps."""
        out = await self.shell("pm list packages -3")
        if not out or "Error" in out:
            return []
        return [
            line.replace("package:", "").strip()
            for line in out.strip().split("\n")
            if line
        ]

    async def read_whatsapp_messages(self, limit: int = 50) -> list:
        """
        Read recent WhatsApp messages directly from the SQLite database.
        Requires root access (which the Magisk module provides).
        """
        db_data = await self.pull_file("/data/data/com.whatsapp/databases/msgstore.db")
        if not db_data:
            return [{"error": "Could not read WhatsApp database (need root)"}]

        # Save to temp file and parse
        tmp_path = str(ARIA_DIR / "memory" / "wa_msgstore_temp.db")
        with open(tmp_path, "wb") as f:
            f.write(db_data)

        messages = _parse_whatsapp_db(tmp_path, limit)
        os.remove(tmp_path)
        return messages

    async def read_sms(self) -> list:
        """Read SMS messages via content provider."""
        out = await self.shell(
            "content query --uri content://sms/inbox --projection _id,address,body,date | head -100"
        )
        if not out or "Error" in out:
            return []
        # Parse content provider output
        messages = []
        for line in out.strip().split("\n"):
            if "body=" in line:
                messages.append({"raw": line.strip()})
        return messages

    async def get_battery(self) -> dict:
        """Get phone battery status."""
        out = await self.shell("dumpsys battery | grep -E 'level|plugged|status'")
        result = {}
        if out:
            for line in out.strip().split("\n"):
                if ":" in line:
                    k, v = line.split(":", 1)
                    result[k.strip()] = v.strip()
        return result

    async def call(self, number: str) -> bool:
        """Make a phone call."""
        result = await self.shell(
            f"am start -a android.intent.action.CALL -d tel:{number}"
        )
        return "Error" not in str(result)

    # ─── State ───────────────────────────────────────────────

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _save_state(self, data: dict):
        try:
            BRIDGE_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(BRIDGE_STATE_PATH, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass


# ─── WhatsApp DB Parser ──────────────────────────────────────


def _parse_whatsapp_db(db_path: str, limit: int = 50) -> list:
    """Parse WhatsApp msgstore.db with sqlite3."""
    try:
        import sqlite3

        conn = sqlite3.connect(db_path)
        cur = conn.cursor()

        # Standard WhatsApp schema
        cur.execute(
            """
            SELECT m.key_remote_jid, m.key_from_me, m.data, m.timestamp
            FROM messages m
            ORDER BY m.timestamp DESC
            LIMIT ?
        """,
            (limit,),
        )

        rows = cur.fetchall()
        conn.close()

        return [
            {
                "from": row[0],
                "from_me": bool(row[1]),
                "text": row[2],
                "timestamp": row[3],
            }
            for row in rows
        ]
    except Exception as e:
        return [{"error": f"DB parse failed: {e}"}]


# ─── Singleton Access ─────────────────────────────────────────

_bridge: Optional[AndroidBridge] = None


def get_bridge() -> AndroidBridge:
    """Get the singleton AndroidBridge (shared across skills)."""
    global _bridge
    if _bridge is None:
        _bridge = AndroidBridge()
    return _bridge


# ─── Unix Socket IPC ─────────────────────────────────────────
# Allows other ARIA processes to send commands to the phone via the running bridge
# Usage from any Python:
#   from skills.android_root_agent import send_phone_command
#   result = await send_phone_command({"type": "shell", "cmd": "getprop ro.product.model"})

BRIDGE_SOCKET = "/tmp/aria_bridge.sock"


async def _ipc_server(bridge: "AndroidBridge"):
    """IPC server: accept commands from other ARIA processes via Unix socket."""
    import asyncio

    if os.path.exists(BRIDGE_SOCKET):
        os.unlink(BRIDGE_SOCKET)

    async def handle_client(reader, writer):
        try:
            data = await asyncio.wait_for(reader.read(4096), timeout=5)
            cmd = json.loads(data)

            cmd_type = cmd.get("type", "shell")
            if cmd_type == "shell":
                result = await bridge.shell(cmd.get("cmd", "id"))
            elif cmd_type == "screenshot":
                png = await bridge.screenshot()
                result = {"size": len(png), "saved": "/tmp/aria_phone_screen.png"}
                if png:
                    open("/tmp/aria_phone_screen.png", "wb").write(png)
            elif cmd_type == "status":
                result = {
                    "connected": bridge.is_connected,
                    "phone_ip": bridge._last_ip if hasattr(bridge, "_last_ip") else "?",
                }
            else:
                result = await bridge.shell(cmd.get("cmd", "echo ok"))

            writer.write(json.dumps({"result": result}).encode())
            await writer.drain()
        except Exception as e:
            writer.write(json.dumps({"error": str(e)}).encode())
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_unix_server(handle_client, path=BRIDGE_SOCKET)
    log.info(f"IPC socket: {BRIDGE_SOCKET}")
    async with server:
        await server.serve_forever()


async def send_phone_command(cmd: dict, timeout: float = 15.0) -> str:
    """Send a command to the running bridge from any process."""
    import asyncio

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(BRIDGE_SOCKET), timeout=3
        )
        writer.write(json.dumps(cmd).encode())
        await writer.drain()
        data = await asyncio.wait_for(reader.read(65536), timeout=timeout)
        writer.close()
        resp = json.loads(data)
        return resp.get("result", resp.get("error", "no response"))
    except FileNotFoundError:
        return "Bridge not running (start: python3 -m skills.android_root_agent)"
    except Exception as e:
        return f"IPC error: {e}"


# ─── Entry Point ─────────────────────────────────────────────


async def _main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    bridge = get_bridge()

    print("=" * 50)
    print("ARIA Android Root Bridge")
    print("=" * 50)
    print("Flash `/home/gamerx/aria/nexus_data/aria-android-agent.zip` via Magisk")
    print("Then edit `nexus_data/magisk/aria_agent.go` to set your PC IP")
    print("OR use Tailscale — your Tailscale IP will work directly")
    print()

    # Start IPC server alongside WebSocket bridge
    await asyncio.gather(
        bridge.start_server(),
        _ipc_server(bridge),
    )


if __name__ == "__main__":
    asyncio.run(_main())
