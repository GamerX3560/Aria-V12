"""argparse front-end for ``aria webhook …`` — Phase T."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

DEFAULT_AUDIT = Path.home() / "aria" / "memory" / "webhooks.jsonl"


def cmd_status(args: argparse.Namespace) -> int:
    from services.webhook_listener import (
        DEFAULT_BIND,
        DEFAULT_PORT,
        SUPPORTED_CHANNELS,
        _load_secrets,
    )

    secrets = _load_secrets()
    summary = {
        "bind": DEFAULT_BIND,
        "port": DEFAULT_PORT,
        "channels_supported": list(SUPPORTED_CHANNELS),
        "channels_configured": list(secrets.keys()),
        "audit_path": str(DEFAULT_AUDIT),
        "audit": _audit_summary(DEFAULT_AUDIT, hours=24),
    }
    print(json.dumps(summary, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Start the listener (foreground)."""
    try:
        import uvicorn
    except ImportError:
        print("uvicorn not installed; pip install uvicorn", file=sys.stderr)
        return 1
    from services.webhook_listener import build_app

    app = build_app()
    uvicorn.run(app, host=args.bind, port=args.port, log_level="info")
    return 0


def _audit_summary(path: Path, *, hours: int) -> dict:
    if not path.exists():
        return {"exists": False}
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    by_channel: Counter[str] = Counter()
    accepted = 0
    rejected: Counter[str] = Counter()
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
                ts = record.get("ts") or ""
                try:
                    if datetime.fromisoformat(ts) < cutoff:
                        continue
                except Exception:
                    continue
                last_ts = ts
                by_channel[record.get("channel", "?")] += 1
                if record.get("accepted"):
                    accepted += 1
                elif record.get("reject_reason"):
                    rejected[record["reject_reason"]] += 1
    except Exception as exc:
        return {"path": str(path), "error": str(exc)}
    return {
        "exists": True,
        "by_channel": dict(by_channel),
        "accepted": accepted,
        "rejected": dict(rejected),
        "last_ts": last_ts,
        "window_hours": hours,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria webhook")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_s = sub.add_parser("status", help="config + 24h audit summary")
    p_s.set_defaults(func=cmd_status)

    p_r = sub.add_parser("run", help="start the webhook listener (foreground)")
    p_r.add_argument("--bind", default="127.0.0.1")
    p_r.add_argument("--port", type=int, default=8421)
    p_r.set_defaults(func=cmd_run)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
