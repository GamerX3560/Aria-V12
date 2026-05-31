"""argparse front-end for ``aria goals …``."""

from __future__ import annotations

import argparse
import sys
from typing import Optional

from core.goal_stack import GoalKind, GoalStatus, get_stack


def _format_goal(goal) -> str:
    last = (
        goal.last_progress_at.strftime("%m-%d %H:%M")
        if goal.last_progress_at is not None
        else "(none)"
    )
    return (
        f"  #{goal.id:<4} "
        f"{goal.kind:<11} p={goal.priority} "
        f"status={goal.status:<7} "
        f"last={last}  {goal.title}"
    )


def cmd_list(args: argparse.Namespace) -> int:
    stack = get_stack()
    kind = GoalKind(args.kind) if args.kind else None
    status = None if args.all else GoalStatus.OPEN
    rows = stack.list(kind=kind, status=status, limit=args.limit)
    if not rows:
        print("(no goals)")
        return 0
    for row in rows:
        print(_format_goal(row))
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    stack = get_stack()
    goal = stack.add(
        kind=GoalKind(args.kind),
        title=args.title,
        description=args.description or "",
        priority=args.priority,
        parent_id=args.parent,
    )
    print(f"added #{goal.id}: {goal.title}")
    return 0


def cmd_close(args: argparse.Namespace) -> int:
    stack = get_stack()
    status = GoalStatus(args.status)
    goal = stack.close(args.id, status=status)
    if goal is None:
        print(f"unknown goal id: {args.id}", file=sys.stderr)
        return 1
    print(f"closed #{goal.id} as {status.value}")
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    from pathlib import Path

    stack = get_stack()
    n = stack.seed_from_identity(Path(args.identity).expanduser())
    print(f"seeded {n} new standing goal(s)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria goals")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="list open goals (or --all for everything)")
    p_list.add_argument("--kind", choices=[k.value for k in GoalKind], default=None)
    p_list.add_argument("--all", action="store_true")
    p_list.add_argument("--limit", type=int, default=50)
    p_list.set_defaults(func=cmd_list)

    p_add = sub.add_parser("add", help="add a goal")
    p_add.add_argument("title")
    p_add.add_argument(
        "--kind", choices=[k.value for k in GoalKind], default=GoalKind.STANDING.value
    )
    p_add.add_argument("--description", default="")
    p_add.add_argument("--priority", type=int, default=3, choices=range(1, 6))
    p_add.add_argument(
        "--parent", type=int, default=None, help="optional parent goal id"
    )
    p_add.set_defaults(func=cmd_add)

    p_close = sub.add_parser("close", help="close a goal")
    p_close.add_argument("id", type=int)
    p_close.add_argument(
        "--status",
        choices=[
            s.value for s in (GoalStatus.DONE, GoalStatus.DROPPED, GoalStatus.PAUSED)
        ],
        default=GoalStatus.DONE.value,
    )
    p_close.set_defaults(func=cmd_close)

    p_seed = sub.add_parser("seed", help="seed standing goals from identity.yaml")
    p_seed.add_argument("--identity", default="~/aria/identity.yaml")
    p_seed.set_defaults(func=cmd_seed)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
