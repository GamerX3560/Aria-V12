"""argparse front-end for ``aria improve …`` — Phase E."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

QUEUE_PATH = Path.home() / "aria" / "memory" / "improvement_queue.jsonl"


def cmd_status(args: argparse.Namespace) -> int:
    from services.self_improvement_daemon import get_daemon

    daemon = get_daemon()
    summary: dict = {
        "config": daemon.status(),
        "queue": _queue_summary(QUEUE_PATH, hours=24),
    }
    print(json.dumps(summary, indent=2))
    return 0


def cmd_run_once(args: argparse.Namespace) -> int:
    from services.self_improvement_daemon import get_daemon

    daemon = get_daemon()
    report = daemon.run_once()
    print(json.dumps(report.as_dict(), indent=2))
    return 0


def cmd_queue(args: argparse.Namespace) -> int:
    """Tail the improvement queue."""
    if not QUEUE_PATH.exists():
        print("(queue empty)")
        return 0
    lines = QUEUE_PATH.read_text(encoding="utf-8").strip().splitlines()
    tail = lines[-args.n :] if lines else []
    for raw in tail:
        try:
            print(raw)
        except Exception:
            continue
    return 0


def _queue_summary(path: Path, *, hours: int) -> dict:
    if not path.exists():
        return {
            "path": str(path),
            "exists": False,
            "by_lane": {},
            "by_skill": {},
            "rollbacks": 0,
        }
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    by_lane: Counter[str] = Counter()
    by_skill: Counter[str] = Counter()
    rollbacks = 0
    last_ts: Optional[str] = None
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except Exception:
                    continue
                ts_str = record.get("ts") or ""
                try:
                    if datetime.fromisoformat(ts_str) < cutoff:
                        continue
                except Exception:
                    continue
                last_ts = ts_str
                lane = record.get("lane", "unknown")
                by_lane[lane] += 1
                if "skill" in record:
                    by_skill[record["skill"]] += 1
                if lane == "auto_rollback":
                    rollbacks += 1
    except Exception as exc:
        return {"path": str(path), "error": str(exc)}
    return {
        "path": str(path),
        "exists": True,
        "by_lane": dict(by_lane),
        "by_skill": dict(by_skill.most_common(5)),
        "rollbacks": rollbacks,
        "last_ts": last_ts,
        "window_hours": hours,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria improve")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="config + last 24h queue summary")
    p_status.set_defaults(func=cmd_status)

    p_run = sub.add_parser("run-once", help="trigger a daemon pass on demand")
    p_run.set_defaults(func=cmd_run_once)

    p_queue = sub.add_parser("queue", help="tail the improvement queue")
    p_queue.add_argument("-n", type=int, default=20)
    p_queue.set_defaults(func=cmd_queue)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
