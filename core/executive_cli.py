"""argparse front-end for ``aria executive …``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Optional

from core.executive import get_executive


def cmd_status(args: argparse.Namespace) -> int:
    e = get_executive()
    metrics = e.metrics()
    print("Executive layer")
    print(f"  enabled       : {metrics['enabled']}")
    print(f"  running       : {metrics['running']}")
    print(f"  tick_seconds  : {metrics['tick_seconds']}")
    print(f"  tick_count    : {metrics['tick_count']}")
    last = metrics.get("last_tick")
    if last:
        print("  last_tick     :")
        for line in json.dumps(last, indent=2).splitlines():
            print(f"    {line}")
    else:
        print("  last_tick     : (none)")
    return 0


def cmd_run_once(args: argparse.Namespace) -> int:
    e = get_executive()
    tick = asyncio.run(e.tick_once())
    print(json.dumps(tick.as_dict(), indent=2))
    return 0


def cmd_recent(args: argparse.Namespace) -> int:
    e = get_executive()
    rows = e.recent_ticks(limit=args.limit)
    if not rows:
        print("(no ticks recorded yet)")
        return 0
    for tick in rows:
        skip = f" SKIPPED({tick.skipped_reason})" if tick.skipped_reason else ""
        action = tick.decision.action if tick.decision else "(no decision)"
        skill = f" → {tick.dispatched_skill}" if tick.dispatched_skill else ""
        verified = "✓" if tick.verified else "·"
        print(
            f"  {tick.started_at.isoformat(timespec='seconds')}  "
            f"{verified} goal#{tick.goal_id}  {action}{skill}{skip}  "
            f"({tick.elapsed_ms} ms)"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria executive")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="show enabled/running/last-tick")
    p_status.set_defaults(func=cmd_status)

    p_run = sub.add_parser("run-once", help="force a single tick")
    p_run.set_defaults(func=cmd_run_once)

    p_recent = sub.add_parser("recent", help="last N ticks")
    p_recent.add_argument("--limit", type=int, default=5)
    p_recent.set_defaults(func=cmd_recent)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
