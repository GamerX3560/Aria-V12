#!/usr/bin/env python3
"""Verbatim git status for the ARIA repo.

Emits a fixed-shape report so the brain quotes it instead of
paraphrasing into a hallucinated "up to date".

Usage::

    git_status_aria.py [--repo PATH]

Default repo: ``~/aria`` (or ``$ARIA_DIR``).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def _git(repo: Path, *args: str, timeout: int = 5) -> tuple[int, str]:
    try:
        r = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return r.returncode, (r.stdout or r.stderr).strip()
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        return 1, f"git error: {exc}"


def _ahead_behind(repo: Path, branch: str, upstream: str) -> tuple[int, int]:
    code, out = _git(
        repo, "rev-list", "--left-right", "--count", f"{upstream}...{branch}"
    )
    if code != 0 or not out:
        return 0, 0
    parts = out.split()
    if len(parts) != 2:
        return 0, 0
    behind, ahead = parts
    try:
        return int(ahead), int(behind)
    except ValueError:
        return 0, 0


def render_status(repo: Path) -> tuple[int, str]:
    if not (repo / ".git").exists():
        return 1, f"ERROR: not a git repo: {repo}"

    rc_branch, branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if rc_branch != 0:
        return rc_branch, f"ERROR: {branch}"

    rc_up, upstream_raw = _git(
        repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"
    )
    upstream = upstream_raw if rc_up == 0 else "(none)"

    ahead = behind = 0
    if upstream != "(none)":
        ahead, behind = _ahead_behind(repo, branch, upstream)

    rc_porc, porcelain = _git(repo, "status", "--porcelain=1")
    counts = {"modified": 0, "added": 0, "deleted": 0, "untracked": 0, "renamed": 0}
    if rc_porc == 0 and porcelain:
        for line in porcelain.splitlines():
            if not line:
                continue
            xy = line[:2]
            x, y = xy[0], xy[1]
            if x == "?" and y == "?":
                counts["untracked"] += 1
                continue
            if "M" in xy:
                counts["modified"] += 1
            if "A" in xy:
                counts["added"] += 1
            if "D" in xy:
                counts["deleted"] += 1
            if "R" in xy:
                counts["renamed"] += 1

    rc_log, last_commit = _git(repo, "log", "-1", "--pretty=%h %s")
    last_commit = last_commit if rc_log == 0 else "(no commits)"

    report = (
        f"branch: {branch}\n"
        f"upstream: {upstream}\n"
        f"ahead: {ahead}  behind: {behind}\n"
        f"modified: {counts['modified']}  added: {counts['added']}  "
        f"deleted: {counts['deleted']}  untracked: {counts['untracked']}  "
        f"renamed: {counts['renamed']}\n"
        f"last_commit: {last_commit}"
    )
    return 0, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="git_status_aria")
    parser.add_argument(
        "--repo",
        default=os.environ.get("ARIA_DIR", str(Path.home() / "aria")),
        help="Path to the git repo (default: ~/aria)",
    )
    args = parser.parse_args(argv)

    code, report = render_status(Path(args.repo).expanduser())
    print(report)
    return code


if __name__ == "__main__":
    sys.exit(main())
