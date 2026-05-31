"""argparse front-end for ``aria fetch …``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Optional


def cmd_status(args: argparse.Namespace) -> int:
    from services.auto_fetch import get_fetcher

    f = get_fetcher()
    _ensure_default_adapters(f)
    print(json.dumps(f.status(), indent=2))
    return 0


def cmd_run_once(args: argparse.Namespace) -> int:
    from services.auto_fetch import get_fetcher

    f = get_fetcher()
    _ensure_default_adapters(f)
    report = asyncio.run(f.run_once(source=args.source))
    print(json.dumps(report.as_dict(), indent=2))
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    """Register a named adapter into the running fetcher (idempotent)."""
    from services.auto_fetch import get_fetcher

    f = get_fetcher()
    name = args.name.lower()
    if name in f._adapters:  # noqa: SLF001
        print(f"adapter {name} already registered")
        return 0

    if name == "gmail":
        from core.integrations import build_gmail_adapter

        adapter = build_gmail_adapter()
        if not adapter.accounts:
            print("[gmail] no accounts with OAuth tokens — skip register")
            return 1
    elif name == "github":
        from core.integrations import build_github_adapter

        adapter = build_github_adapter()
        if not adapter.accounts:
            print("[github] no accounts with tokens — skip register")
            return 1
    elif name == "local":
        from services.auto_fetch import LocalDirectoryAdapter

        adapter = LocalDirectoryAdapter()
    else:
        print(f"unknown adapter: {name}")
        return 2

    f.register(adapter)
    print(f"registered: {name} (cadence={adapter.cadence_minutes}m)")
    return 0


def _ensure_default_adapters(fetcher) -> None:
    """Register the local adapter by default; gmail/github only on explicit register."""
    if not fetcher._adapters:  # noqa: SLF001
        from services.auto_fetch import LocalDirectoryAdapter

        fetcher.register(LocalDirectoryAdapter())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria fetch")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="enabled / cadence / last report")
    p_status.set_defaults(func=cmd_status)

    p_run = sub.add_parser("run-once", help="force one fetch pass")
    p_run.add_argument("--source", default=None)
    p_run.set_defaults(func=cmd_run_once)

    p_reg = sub.add_parser(
        "register", help="register a named adapter (gmail / github / local)"
    )
    p_reg.add_argument("name")
    p_reg.set_defaults(func=cmd_register)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
