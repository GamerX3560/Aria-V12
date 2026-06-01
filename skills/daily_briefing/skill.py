#!/usr/bin/env python3
"""ARIA daily_briefing — Phase P.

60-second TTS-friendly morning summary. Each section is failure-closed.
"""

from __future__ import annotations

import argparse
import logging
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

log = logging.getLogger("ARIA.briefing")


# ─── Section fetchers ───────────────────────────────────────────────


def fetch_weather(location: str = "Pune") -> str:
    """wttr.in one-line format. No API key. Failure-closed."""
    try:
        url = f"https://wttr.in/{quote(location)}?format=%l:+%C+%t+(feels+%f)+wind+%w"
        req = urllib.request.Request(url, headers={"User-Agent": "curl/aria"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            text = resp.read().decode("utf-8", errors="replace").strip()
            if text and len(text) < 240 and "Unknown" not in text:
                return text
    except Exception as exc:
        log.debug("briefing: wttr failed: %s", exc)
    return ""


def fetch_calendar_today() -> list[str]:
    try:
        from core.memory_tree import get_tree

        tree = get_tree()
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        leaves = tree.list_leaves(domain="personal/calendar", since=since, limit=10)
        out: list[str] = []
        for leaf in leaves:
            title = leaf.get("title") or ""
            if title:
                out.append(title)
        return out[:5]
    except Exception:
        return []


def fetch_email_summary() -> str:
    try:
        from core.memory_tree import get_tree

        tree = get_tree()
        since = datetime.now(timezone.utc) - timedelta(hours=36)
        leaves = tree.list_leaves(
            domain="email/_triage", source="email_triage", since=since, limit=1
        )
        if not leaves:
            return ""
        path = leaves[0].get("path")
        if not path:
            return ""
        body = Path(path).read_text(encoding="utf-8", errors="replace")
        # Pull the counts header out of the report
        import re

        urgent = sum(int(m or 0) for m in re.findall(r"URGENT.*?(\d+)", body))
        action = sum(int(m or 0) for m in re.findall(r"ACTION_REQUIRED.*?(\d+)", body))
        if urgent or action:
            return f"{urgent} urgent, {action} action-required"
    except Exception:
        pass
    return ""


def fetch_goals(limit: int = 3) -> list[str]:
    try:
        from core.goal_stack import GoalKind, get_stack

        stack = get_stack()
        rows = stack.list(kind=GoalKind.STANDING)
        rows = sorted(rows, key=lambda g: -int(getattr(g, "priority", 0) or 0))
        return [g.title for g in rows[:limit] if getattr(g, "title", None)]
    except Exception:
        return []


def fetch_github_recent(limit: int = 3) -> list[str]:
    try:
        from core.memory_tree import get_tree

        tree = get_tree()
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        leaves = tree.list_leaves(source="github", since=since, limit=limit * 2)
        out: list[str] = []
        for leaf in leaves[:limit]:
            title = leaf.get("title") or ""
            if title:
                out.append(title)
        return out
    except Exception:
        return []


# ─── Briefing assembly ──────────────────────────────────────────────


_CLOSERS = (
    "Make today useful, not just busy.",
    "One real thing > many half things.",
    "Ship something small.",
    "Pick the hard thing first.",
    "Write before you read; read before you scroll.",
)


def build_briefing(
    *,
    location: str = "Pune",
    max_chars: int = 800,
) -> str:
    today = datetime.now()
    head = today.strftime("%A %B %-d — good morning.")
    sections: list[str] = [head]

    weather = fetch_weather(location)
    if weather:
        sections.append(f"Weather: {weather}.")

    cal = fetch_calendar_today()
    if cal:
        sections.append("Calendar today: " + "; ".join(cal) + ".")

    email = fetch_email_summary()
    if email:
        sections.append(f"Email: {email}.")

    goals = fetch_goals()
    if goals:
        sections.append("Top goals: " + "; ".join(goals) + ".")

    gh = fetch_github_recent()
    if gh:
        sections.append("GitHub last 24h: " + "; ".join(gh) + ".")

    # one-line close picked by day-of-year so it varies but is stable
    sections.append(_CLOSERS[today.timetuple().tm_yday % len(_CLOSERS)])

    text = " ".join(sections)
    if len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    return text


def maybe_speak(text: str) -> None:
    """Best-effort TTS via Supertonic. Failure-closed."""
    try:
        from voice.supertonic_speaker import speak  # type: ignore

        speak(text)
    except Exception as exc:
        log.info("briefing: TTS skipped: %s", exc)


def save_leaf(text: str) -> Path:
    from core.memory_tree import get_tree

    tree = get_tree()
    today = datetime.now().strftime("%Y-%m-%d")
    body = f"# Daily briefing — {today}\n\n{text}\n"
    return tree.add_leaf(
        body=body,
        domain="personal/briefings",
        source="daily_briefing",
        kind="markdown",
        title=f"Daily briefing — {today}",
        tags=["briefing", "morning"],
    )


# ─── Entry point ────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--speak", action="store_true")
    parser.add_argument("--max-chars", type=int, default=800)
    parser.add_argument("--location", default="Pune")
    args = parser.parse_args()

    text = build_briefing(location=args.location, max_chars=args.max_chars)
    print(text)

    try:
        path = save_leaf(text)
    except Exception as exc:
        print(f"[ERROR] briefing save failed: {exc}")
        return 1

    if args.speak:
        maybe_speak(text)

    print(f"briefing saved at {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
