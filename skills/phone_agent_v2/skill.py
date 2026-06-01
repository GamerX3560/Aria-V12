#!/usr/bin/env python3
"""ARIA phone_agent_v2 — composable agentic phone control.

Wraps ``core/phone_bridge.py`` (IPC to the on-phone daemon) +
``core/phone_ocr.py`` (find UI elements by text) into one
verifier-aware skill the brain can dispatch.

Every successful path prints exactly one line beginning with
``phone:`` so the verifier rule passes. Failures print ``[ERROR] phone:``
so the brain narrates the truth.

Verbs: status / open / close / screenshot / tap / type / scroll /
find / battery.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ─────────────────────────────────────────────────────────────────────
#  Friendly app-name → package map (lifted from ~/aria/phone_skill)
# ─────────────────────────────────────────────────────────────────────


APPS = {
    "instagram": "com.instagram.android",
    "youtube": "com.google.android.youtube",
    "whatsapp": "com.whatsapp",
    "telegram": "org.telegram.messenger",
    "chrome": "com.android.chrome",
    "camera": "com.xiaomi.camera",
    "gallery": "com.google.android.apps.photos",
    "photos": "com.google.android.apps.photos",
    "maps": "com.google.android.apps.maps",
    "gmail": "com.google.android.gm",
    "spotify": "com.spotify.music",
    "twitter": "com.twitter.android",
    "x": "com.twitter.android",
    "snapchat": "com.snapchat.android",
    "discord": "com.discord",
    "reddit": "com.reddit.frontpage",
    "paytm": "net.one97.paytm",
    "phonepe": "com.phonepe.app",
    "gpay": "com.google.android.apps.nbu.paisa.user",
    "googlepay": "com.google.android.apps.nbu.paisa.user",
    "settings": "com.android.settings",
    "phone": "com.google.android.dialer",
    "dialer": "com.google.android.dialer",
    "messages": "com.google.android.apps.messaging",
    "playstore": "com.android.vending",
    "drive": "com.google.android.apps.docs",
    "meet": "com.google.android.apps.tachyon",
    "music": "com.miui.player",
}


def _resolve_package(app_name: str) -> Optional[str]:
    name = (app_name or "").lower().strip()
    if not name:
        return None
    if name in APPS:
        return APPS[name]
    # Fallback: ask the device
    from core.phone_bridge import get_bridge

    bridge = get_bridge()
    result = bridge.shell(f"pm list packages | grep -i '{name}' | head -1")
    if result.startswith("package:"):
        return result.replace("package:", "").strip()
    return None


# ─────────────────────────────────────────────────────────────────────
#  Verbs
# ─────────────────────────────────────────────────────────────────────


def cmd_status(args: argparse.Namespace) -> int:
    from core.phone_bridge import get_bridge

    bridge = get_bridge()
    if not bridge.is_connected():
        print("[ERROR] phone: bridge unreachable or phone disconnected")
        return 1
    level = bridge.battery_level()
    print(
        f"phone: connected — battery {level}%"
        if level is not None
        else "phone: connected"
    )
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    pkg = _resolve_package(args.app)
    if not pkg:
        print(f"[ERROR] phone: app {args.app!r} not found")
        return 1
    from core.phone_bridge import get_bridge

    bridge = get_bridge()
    out = bridge.launch(pkg)
    if "Events injected: 1" in out:
        print(f"phone: opened {args.app} ({pkg})")
        return 0
    # Fallback path
    out2 = bridge.shell(
        f"am start -a android.intent.action.MAIN "
        f"-c android.intent.category.LAUNCHER {pkg}"
    )
    if out2.startswith("ERROR:"):
        print(f"[ERROR] phone: launch failed: {out2}")
        return 1
    print(f"phone: opened {args.app} ({pkg})")
    return 0


def cmd_close(args: argparse.Namespace) -> int:
    pkg = _resolve_package(args.app)
    if not pkg:
        print(f"[ERROR] phone: app {args.app!r} not found")
        return 1
    from core.phone_bridge import get_bridge

    out = get_bridge().force_stop(pkg)
    if out.startswith("ERROR:"):
        print(f"[ERROR] phone: force-stop failed: {out}")
        return 1
    print(f"phone: closed {args.app} ({pkg})")
    return 0


def cmd_screenshot(args: argparse.Namespace) -> int:
    from core.phone_bridge import get_bridge

    path = get_bridge().screenshot()
    if path.startswith("ERROR:"):
        print(f"[ERROR] phone: screenshot failed: {path}")
        return 1
    print(f"phone: screenshot saved at {path}")
    return 0


def cmd_tap(args: argparse.Namespace) -> int:
    from core.phone_bridge import get_bridge
    from core.phone_ocr import find_first

    bridge = get_bridge()
    img_path = bridge.screenshot()
    if img_path.startswith("ERROR:"):
        print(f"[ERROR] phone: screenshot for tap failed: {img_path}")
        return 1

    match = find_first(img_path, args.target, min_confidence=args.min_confidence)
    if match is None:
        print(
            f"[ERROR] phone: no UI text matched {args.target!r} "
            f"(min_confidence={args.min_confidence})"
        )
        return 1

    out = bridge.tap(match.x, match.y)
    if out.startswith("ERROR:"):
        print(f"[ERROR] phone: tap failed: {out}")
        return 1

    print(
        f"phone: tapped {match.text!r} at ({match.x}, {match.y}) "
        f"confidence={match.confidence:.2f}"
    )
    return 0


def cmd_type(args: argparse.Namespace) -> int:
    from core.phone_bridge import get_bridge

    out = get_bridge().type_text(args.text)
    if out.startswith("ERROR:"):
        print(f"[ERROR] phone: type failed: {out}")
        return 1
    print(f"phone: typed {args.text!r}")
    return 0


def cmd_scroll(args: argparse.Namespace) -> int:
    from core.phone_bridge import get_bridge

    bridge = get_bridge()
    # Use canonical mid-screen swipe coordinates (works on most 1080p Android)
    if args.direction == "up":
        out = bridge.swipe(540, 1400, 540, 400, ms=300)
    elif args.direction == "down":
        out = bridge.swipe(540, 400, 540, 1400, ms=300)
    elif args.direction == "left":
        out = bridge.swipe(900, 1000, 200, 1000, ms=300)
    elif args.direction == "right":
        out = bridge.swipe(200, 1000, 900, 1000, ms=300)
    else:
        print(f"[ERROR] phone: unknown scroll direction {args.direction!r}")
        return 1

    if out.startswith("ERROR:"):
        print(f"[ERROR] phone: scroll failed: {out}")
        return 1
    print(f"phone: scrolled {args.direction}")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    """Preview mode: OCR the screen, return top-3 matches as JSON. No tap."""
    from core.phone_bridge import get_bridge
    from core.phone_ocr import find_text

    bridge = get_bridge()
    img_path = bridge.screenshot()
    if img_path.startswith("ERROR:"):
        print(f"[ERROR] phone: screenshot for find failed: {img_path}")
        return 1

    matches = find_text(img_path, args.query, min_confidence=args.min_confidence)
    payload = {
        "query": args.query,
        "image": img_path,
        "matches": [m.as_dict() for m in matches[: args.limit]],
    }
    if not matches:
        print(f"[ERROR] phone: no match for {args.query!r}")
        print(json.dumps(payload, indent=2))
        return 1

    print(f"phone: found {len(matches)} matches for {args.query!r}")
    print(json.dumps(payload, indent=2))
    return 0


def cmd_battery(args: argparse.Namespace) -> int:
    from core.phone_bridge import get_bridge

    bridge = get_bridge()
    level = bridge.battery_level()
    status = bridge.battery_status()
    if level is None:
        print(f"[ERROR] phone: battery read failed: {status}")
        return 1
    print(f"phone: battery {level}% {status}")
    return 0


# ─────────────────────────────────────────────────────────────────────
#  argparse plumbing
# ─────────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="phone_agent_v2")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="bridge + battery health").set_defaults(
        func=cmd_status
    )

    p_open = sub.add_parser("open", help="launch an app by friendly name")
    p_open.add_argument("app")
    p_open.set_defaults(func=cmd_open)

    p_close = sub.add_parser("close", help="force-stop an app")
    p_close.add_argument("app")
    p_close.set_defaults(func=cmd_close)

    sub.add_parser(
        "screenshot", help="capture screen → /tmp/phone_screen.png"
    ).set_defaults(func=cmd_screenshot)

    p_tap = sub.add_parser("tap", help="OCR + tap by text label")
    p_tap.add_argument("target")
    p_tap.add_argument("--min-confidence", type=float, default=0.3)
    p_tap.set_defaults(func=cmd_tap)

    p_type = sub.add_parser("type", help="type text into the focused field")
    p_type.add_argument("text")
    p_type.set_defaults(func=cmd_type)

    p_scroll = sub.add_parser("scroll", help="vertical or horizontal swipe")
    p_scroll.add_argument("direction", choices=["up", "down", "left", "right"])
    p_scroll.set_defaults(func=cmd_scroll)

    p_find = sub.add_parser("find", help="OCR preview — top matches without tapping")
    p_find.add_argument("query")
    p_find.add_argument("--min-confidence", type=float, default=0.3)
    p_find.add_argument("--limit", type=int, default=3)
    p_find.set_defaults(func=cmd_find)

    sub.add_parser("battery", help="battery level + charge state").set_defaults(
        func=cmd_battery
    )

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
