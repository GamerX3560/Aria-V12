"""argparse front-end for ``aria personality …``."""

from __future__ import annotations

import argparse
import sys
from typing import Optional

from core.personality_ocean import get_personality


def cmd_show(args: argparse.Namespace) -> int:
    p = get_personality()
    print("OCEAN trait vector:")
    for k, v in p.ocean.as_dict().items():
        print(f"  {k} = {v:.2f}")
    drift = p.last_drift()
    if drift is not None:
        print()
        print("Last drift check:")
        print(f"  drift_score     : {drift.drift_score:.2f}")
        print(f"  nearest_dim     : {drift.nearest_dimension}")
        print(f"  suggestion      : {drift.suggestion or '(none)'}")
        print(f"  sample_count    : {drift.sample_count}")
        print(f"  checked_at      : {drift.checked_at.isoformat(timespec='seconds')}")
    else:
        print("\nLast drift check: (none yet)")
    print()
    print("System prompt section preview:")
    print(p.system_prompt_section())
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria personality")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_show = sub.add_parser("show", help="show active OCEAN vector + last drift")
    p_show.set_defaults(func=cmd_show)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
