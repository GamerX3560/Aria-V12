"""argparse front-end for ``aria memory …``."""

from __future__ import annotations

import argparse
import sys
from typing import Optional

from core.memory_tree import get_tree


def _format_leaf_row(row: dict) -> str:
    return (
        f"  {row['created_at']:<19s}  "
        f"{row['domain']:<32s}  {row['source']:<24s}  "
        f"{(row.get('title') or '')[:48]:<48s}  {row['chunk_id']}"
    )


def cmd_list(args: argparse.Namespace) -> int:
    t = get_tree()
    rows = t.list_leaves(domain=args.domain, source=args.source, limit=args.limit)
    if not rows:
        print("(no leaves)")
        return 0
    print(f"{len(rows)} leaves:")
    for row in rows:
        print(_format_leaf_row(row))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    t = get_tree()
    result = t.get_leaf(args.id)
    if result is None:
        print(f"unknown chunk id: {args.id}", file=sys.stderr)
        return 1
    front, body = result
    print(f"chunk_id  : {front.digest_sha256}")
    print(f"source    : {front.source}")
    print(f"domain    : {front.domain}")
    print(f"created_at: {front.created_at.isoformat(timespec='seconds')}")
    print(f"title     : {front.title or '(none)'}")
    if front.tags:
        print(f"tags      : {', '.join(front.tags)}")
    print()
    print(body)
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    t = get_tree()
    query = " ".join(args.query)
    if not query.strip():
        print("usage: aria memory search <query>", file=sys.stderr)
        return 2
    hits = t.search(query, limit=args.limit, domain=args.domain)
    if not hits:
        print("(no matches)")
        return 0
    print(f"top {len(hits)} for: {query!r}")
    for hit in hits:
        score = f"{hit.score:.3f}"
        print(f"  [{score:>6s}] {hit.domain:<32s}  {hit.title or '(no title)'}")
        if hit.excerpt:
            print(f"          {hit.excerpt[:140]}")
    return 0


def cmd_compact(args: argparse.Namespace) -> int:
    print("(compaction lands in the next sub-task; placeholder for now)")
    return 0


def cmd_reindex(args: argparse.Namespace) -> int:
    t = get_tree()
    report = t.reindex()
    print(f"reindex: added={report['added']} skipped={report['skipped']}")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    t = get_tree()
    s = t.stats()
    print(f"total leaves: {s['total_leaves']}")
    print(f"latest leaf : {s['latest_leaf_at'] or '(none)'}")
    print(f"root.md     : {'yes' if s['root_exists'] else 'no'}")
    if s["by_domain"]:
        print("by domain:")
        for dom, n in s["by_domain"].items():
            print(f"  {dom:<48s}  {n}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria memory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="list recent leaves")
    p_list.add_argument("--domain")
    p_list.add_argument("--source")
    p_list.add_argument("--limit", type=int, default=20)
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="show one leaf")
    p_show.add_argument("id")
    p_show.set_defaults(func=cmd_show)

    p_search = sub.add_parser("search", help="search the tree")
    p_search.add_argument("query", nargs="+")
    p_search.add_argument("--limit", type=int, default=5)
    p_search.add_argument("--domain", default=None)
    p_search.set_defaults(func=cmd_search)

    p_stats = sub.add_parser("stats", help="counts by domain + last leaf")
    p_stats.set_defaults(func=cmd_stats)

    p_reindex = sub.add_parser("reindex", help="rebuild SQL index from disk")
    p_reindex.set_defaults(func=cmd_reindex)

    p_compact = sub.add_parser("compact", help="(placeholder for compaction sub-task)")
    p_compact.set_defaults(func=cmd_compact)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
