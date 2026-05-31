"""argparse front-end for ``aria juice <file|->``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from core.token_juice import compress


def cmd_run(args: argparse.Namespace) -> int:
    if args.file == "-":
        payload = sys.stdin.read()
    else:
        path = Path(args.file).expanduser()
        if not path.exists():
            print(f"file not found: {path}", file=sys.stderr)
            return 2
        payload = path.read_text(encoding="utf-8", errors="replace")

    result = compress(payload, kind=args.kind)
    print(
        f"original  : {result.original_chars} chars\n"
        f"compressed: {result.compressed_chars} chars\n"
        f"ratio     : {result.ratio:.3f}\n"
        f"notes     : {', '.join(result.notes) or '(none)'}\n"
    )
    if not args.quiet:
        print("--- output ---")
        print(result.markdown)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria juice")
    parser.add_argument("file", help="path or '-' for stdin")
    parser.add_argument(
        "--kind",
        default="html",
        choices=["html", "email", "markdown", "json", "code"],
    )
    parser.add_argument(
        "--quiet",
        "-q",
        action="store_true",
        help="only print stats, not the compressed body",
    )
    parser.set_defaults(func=cmd_run)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
