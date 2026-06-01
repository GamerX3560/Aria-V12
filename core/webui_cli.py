"""argparse front-end for ``aria webui …`` — Phase J."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional


def cmd_status(args: argparse.Namespace) -> int:
    from services.webui_server import DEFAULT_BIND, DEFAULT_PORT, _load_secret

    secret = _load_secret()
    summary = {
        "bind": DEFAULT_BIND,
        "port": DEFAULT_PORT,
        "secret_configured": bool(secret),
        "secret_length": len(secret),
    }
    print(json.dumps(summary, indent=2))
    return 0 if secret else 1


def cmd_run(args: argparse.Namespace) -> int:
    try:
        import uvicorn
    except ImportError:
        print("uvicorn not installed; pip install uvicorn", file=sys.stderr)
        return 1
    from services.webui_server import build_app

    app = build_app()
    uvicorn.run(app, host=args.bind, port=args.port, log_level="info")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria webui")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_s = sub.add_parser("status", help="bind config + secret presence")
    p_s.set_defaults(func=cmd_status)

    p_r = sub.add_parser("run", help="start the web UI (foreground)")
    p_r.add_argument("--bind", default="127.0.0.1")
    p_r.add_argument("--port", type=int, default=8420)
    p_r.set_defaults(func=cmd_run)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
