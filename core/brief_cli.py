"""argparse front-end for ``aria brief …`` — Phase P."""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent


def _load_brief_skill():
    path = ROOT / "skills" / "daily_briefing" / "skill.py"
    spec = importlib.util.spec_from_file_location("daily_briefing_skill", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cmd_now(args: argparse.Namespace) -> int:
    skill = _load_brief_skill()
    text = skill.build_briefing(location=args.location, max_chars=args.max_chars)
    print(text)
    try:
        path = skill.save_leaf(text)
        print(f"briefing saved at {path}")
    except Exception as exc:
        print(f"[ERROR] briefing save failed: {exc}")
        return 1
    if args.speak:
        skill.maybe_speak(text)
    return 0


def cmd_schedule(args: argparse.Namespace) -> int:
    """Run the briefing in a loop, firing at the configured local HH:MM."""
    import datetime as _dt
    import time

    try:
        hh, mm = args.at.split(":")
        target_h, target_m = int(hh), int(mm)
    except Exception:
        print("usage: aria brief schedule --at HH:MM")
        return 2

    skill = _load_brief_skill()
    print(
        f"briefing scheduled for {target_h:02d}:{target_m:02d} local — Ctrl-C to stop"
    )
    last_fired_date: Optional[_dt.date] = None
    while True:
        now = _dt.datetime.now()
        if (
            now.hour == target_h
            and now.minute == target_m
            and last_fired_date != now.date()
        ):
            text = skill.build_briefing(
                location=args.location, max_chars=args.max_chars
            )
            print(text)
            try:
                path = skill.save_leaf(text)
                print(f"briefing saved at {path}")
            except Exception as exc:
                print(f"[ERROR] briefing save failed: {exc}")
            if args.speak:
                skill.maybe_speak(text)
            last_fired_date = now.date()
        time.sleep(20)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria brief")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_n = sub.add_parser("now", help="run a briefing immediately")
    p_n.add_argument("--speak", action="store_true")
    p_n.add_argument("--max-chars", type=int, default=800)
    p_n.add_argument("--location", default="Pune")
    p_n.set_defaults(func=cmd_now)

    p_s = sub.add_parser("schedule", help="run daily at HH:MM (foreground)")
    p_s.add_argument("--at", required=True, help="HH:MM (local)")
    p_s.add_argument("--speak", action="store_true")
    p_s.add_argument("--max-chars", type=int, default=800)
    p_s.add_argument("--location", default="Pune")
    p_s.set_defaults(func=cmd_schedule)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
