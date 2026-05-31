"""argparse front-end for ``aria multi …`` — Phase G."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Optional


def cmd_decompose(args: argparse.Namespace) -> int:
    from core.multi_intent import decompose

    prompt = " ".join(args.prompt)
    if not prompt.strip():
        print("usage: aria multi decompose <prompt>", file=sys.stderr)
        return 2

    ilist = asyncio.run(decompose(prompt))
    if ilist is None:
        print("(no DAG produced — prompt is single-intent or brain unavailable)")
        return 0

    payload = {
        "rationale": ilist.rationale,
        "intents": [i.model_dump() for i in ilist.intents],
        "topological_order": [i.id for i in ilist.topological_order()],
    }
    print(json.dumps(payload, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from core.multi_intent import decompose, run_dag

    prompt = " ".join(args.prompt)
    if not prompt.strip():
        print("usage: aria multi run <prompt>", file=sys.stderr)
        return 2

    async def _go():
        ilist = await decompose(prompt)
        if ilist is None:
            print("(no DAG produced — prompt is single-intent or brain unavailable)")
            return 0
        report = await run_dag(ilist)
        print(report.render_envelope())
        return 0 if report.overall_status in {"ok", "partial"} else 1

    return asyncio.run(_go())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria multi")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_d = sub.add_parser("decompose", help="preview the DAG for a prompt")
    p_d.add_argument("prompt", nargs="+")
    p_d.set_defaults(func=cmd_decompose)

    p_r = sub.add_parser("run", help="decompose AND execute the DAG")
    p_r.add_argument("prompt", nargs="+")
    p_r.set_defaults(func=cmd_run)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
