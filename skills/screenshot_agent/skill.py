#!/usr/bin/env python3
"""ARIA screenshot_agent — Wayland screenshot via grim/slurp.

Single-line, deterministic output so the brain can be bound by the
SKILL.md ``output_matches: ^saved: `` verifier.

Usage:
    screenshot_agent.py                            # full screen → /tmp/aria_screenshot.png
    screenshot_agent.py /tmp/foo.png               # full screen → custom path
    screenshot_agent.py /tmp/foo.png --region      # interactive region (slurp)
    screenshot_agent.py /tmp/foo.png --window      # focused window (Hyprland)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def _wayland_env() -> dict[str, str]:
    return {
        **os.environ,
        "XDG_RUNTIME_DIR": os.environ.get(
            "XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"
        ),
        "WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY", "wayland-1"),
    }


def _hyprland_focused_geom() -> str | None:
    """Return ``X,Y WxH`` for the focused window via hyprctl."""
    if shutil.which("hyprctl") is None:
        return None
    try:
        out = subprocess.run(
            ["hyprctl", "activewindow", "-j"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if out.returncode != 0:
            return None
        import json

        data = json.loads(out.stdout)
        x, y = data.get("at", [0, 0])
        w, h = data.get("size", [0, 0])
        if w <= 0 or h <= 0:
            return None
        return f"{x},{y} {w}x{h}"
    except Exception:
        return None


def take_screenshot(
    path: Path,
    *,
    region: bool = False,
    window: bool = False,
    timeout: int = 15,
) -> int:
    if shutil.which("grim") is None:
        print("ERROR: grim is not installed (Wayland screenshot tool)", file=sys.stderr)
        return 1

    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    cmd = ["grim"]
    if region:
        if shutil.which("slurp") is None:
            print("ERROR: slurp not installed (needed for --region)", file=sys.stderr)
            return 1
        slurp = subprocess.run(
            ["slurp"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_wayland_env(),
        )
        if slurp.returncode != 0:
            print(f"ERROR: slurp aborted: {slurp.stderr.strip()}", file=sys.stderr)
            return 1
        cmd.extend(["-g", slurp.stdout.strip()])
    elif window:
        geom = _hyprland_focused_geom()
        if not geom:
            print(
                "ERROR: could not determine focused-window geometry "
                "(hyprctl missing or no focused window)",
                file=sys.stderr,
            )
            return 1
        cmd.extend(["-g", geom])

    cmd.append(str(path))
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_wayland_env(),
        )
    except subprocess.TimeoutExpired:
        print(f"ERROR: grim timed out after {timeout}s", file=sys.stderr)
        return 1

    if result.returncode != 0:
        print(f"ERROR: grim failed: {result.stderr.strip()}", file=sys.stderr)
        return result.returncode or 1

    if not path.exists() or path.stat().st_size == 0:
        print(
            f"ERROR: grim returned ok but {path} is missing or empty", file=sys.stderr
        )
        return 1

    print(f"saved: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="screenshot_agent")
    parser.add_argument(
        "path",
        nargs="?",
        default="/tmp/aria_screenshot.png",
        help="Output path (default: /tmp/aria_screenshot.png)",
    )
    mx = parser.add_mutually_exclusive_group()
    mx.add_argument("--region", action="store_true", help="Pick a region via slurp")
    mx.add_argument("--window", action="store_true", help="Capture the focused window")
    parser.add_argument("--timeout", type=int, default=15)

    args = parser.parse_args(argv)
    return take_screenshot(
        Path(args.path),
        region=args.region,
        window=args.window,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    sys.exit(main())
