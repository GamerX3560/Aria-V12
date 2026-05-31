#!/usr/bin/env python3
"""ARIA email_triage — Phase L.

Reads recent email leaves from the Memory Tree, asks the brain to
classify each into one of six categories, saves a triage report as a
new Memory Tree leaf, and prints `triage saved at <path>` so the
verifier rule passes.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

log = logging.getLogger("ARIA.email_triage")

CATEGORIES = (
    "URGENT",
    "ACTION_REQUIRED",
    "INFORMATIONAL",
    "TRANSACTIONAL",
    "SECURITY_ALERT",
    "NOISE",
)

CLASSIFY_SYSTEM = """You are ARIA's email triage classifier. The user is the operator.

For ONE email, output strictly this JSON shape (no prose):

{
  "category": "URGENT" | "ACTION_REQUIRED" | "INFORMATIONAL" | "TRANSACTIONAL" | "SECURITY_ALERT" | "NOISE",
  "reason": "one short sentence explaining the choice",
  "proposed_action": "one short sentence with what the operator should do (or 'no action')",
  "confidence": 0.0..1.0
}

CATEGORY GUIDANCE:
- URGENT: real human asking for something time-sensitive within 24h.
- ACTION_REQUIRED: needs a reply or click within a few days.
- INFORMATIONAL: useful but no action needed (release notes, blog updates).
- TRANSACTIONAL: receipts, shipping confirmations, OTPs sent post-purchase.
- SECURITY_ALERT: login from new device, suspicious activity, MFA prompts.
- NOISE: marketing, mass newsletters, do-not-reply mailers.

Reply with ONLY the JSON object.
"""


# ─────────────────────────────────────────────────────────────────────
#  Memory Tree readers
# ─────────────────────────────────────────────────────────────────────


def gather_emails(
    *,
    since_hours: int,
    max_emails: int,
    account: Optional[str] = None,
) -> list[dict[str, Any]]:
    try:
        from core.memory_tree import get_tree
    except Exception as exc:  # pragma: no cover
        log.warning("memory_tree unavailable: %s", exc)
        return []

    tree = get_tree()
    since = datetime.now(timezone.utc) - timedelta(hours=since_hours)

    leaves = tree.list_leaves(since=since, source="gmail", limit=max_emails * 2)
    emails: list[dict[str, Any]] = []
    for leaf in leaves:
        if leaf.get("kind") != "email":
            continue
        if account and leaf.get("account") != account:
            continue
        body_path = leaf.get("path")
        try:
            body = Path(body_path).read_text(encoding="utf-8") if body_path else ""
        except OSError:
            body = ""
        emails.append(
            {
                "title": leaf.get("title") or "(no subject)",
                "account": leaf.get("account") or "?",
                "created_at": leaf.get("created_at") or "",
                "domain": leaf.get("domain") or "",
                "body": body,
                "path": body_path or "",
            }
        )
        if len(emails) >= max_emails:
            break
    return emails


# ─────────────────────────────────────────────────────────────────────
#  Brain classifier
# ─────────────────────────────────────────────────────────────────────


def classify(email: dict[str, Any]) -> Optional[dict[str, Any]]:
    """One BATCH-priority brain call per email. Failure-closed."""
    try:
        from core.ollama_client import ollama  # type: ignore
    except Exception as exc:  # pragma: no cover
        log.debug("ollama_client unavailable: %s", exc)
        return None

    body = (email.get("body") or "")[:4000]
    user_msg = (
        f"Subject + From: {email['title']}\n"
        f"Account: {email['account']}\n"
        f"Body excerpt:\n{body}"
    )
    try:
        payload = ollama.chat_json(
            user_msg,
            system=CLASSIFY_SYSTEM,
            temperature=0.2,
            max_tokens=200,
        )
    except Exception as exc:
        log.info("brain call failed for %s: %s", email["title"], exc)
        return None

    if not isinstance(payload, dict):
        return None
    if payload.get("category") not in CATEGORIES:
        return None
    return payload


# ─────────────────────────────────────────────────────────────────────
#  Report rendering + save
# ─────────────────────────────────────────────────────────────────────


def render_report(rows: list[dict[str, Any]]) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    counts: dict[str, int] = {c: 0 for c in CATEGORIES}
    for row in rows:
        counts[row["category"]] = counts.get(row["category"], 0) + 1

    lines = [
        f"# Email Triage — {today}",
        "",
        "## Counts by category",
        "",
    ]
    for category in CATEGORIES:
        lines.append(f"- **{category}**: {counts[category]}")
    lines.append("")
    lines.append("## Per-email")
    lines.append("")
    for row in rows:
        lines.append(f"### [{row['category']}] {row['title']}")
        lines.append(f"- account: `{row['account']}`")
        lines.append(f"- reason: {row.get('reason', '')}")
        lines.append(f"- proposed action: {row.get('proposed_action', '')}")
        lines.append(f"- confidence: {row.get('confidence', 0.0):.2f}")
        lines.append("")

    next_step = [r for r in rows if r["category"] in {"URGENT", "ACTION_REQUIRED"}]
    if next_step:
        lines.append("## Next step")
        lines.append("")
        for row in next_step:
            lines.append(
                f"- [{row['category']}] {row['title']} — "
                f"{row.get('proposed_action', '')}"
            )

    return "\n".join(lines)


def save_report(body: str) -> Path:
    from core.memory_tree import get_tree

    tree = get_tree()
    today = datetime.now().strftime("%Y-%m-%d")
    return tree.add_leaf(
        body=body,
        domain="email/_triage",
        source="email_triage",
        kind="markdown",
        title=f"Email Triage — {today}",
        tags=["triage", "email", "daemon"],
    )


# ─────────────────────────────────────────────────────────────────────
#  Entry point
# ─────────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--since-hours", type=int, default=24)
    parser.add_argument("--max-emails", type=int, default=30)
    parser.add_argument("--account", default=None)
    args = parser.parse_args()

    emails = gather_emails(
        since_hours=args.since_hours,
        max_emails=args.max_emails,
        account=args.account,
    )
    if not emails:
        print(
            f"no email leaves filed in the last {args.since_hours}h — "
            "register the gmail adapter (`aria fetch register gmail`) "
            "and run `aria fetch run-once` first"
        )
        return 0

    rows: list[dict[str, Any]] = []
    skipped = 0
    for email in emails:
        decision = classify(email)
        if decision is None:
            skipped += 1
            continue
        rows.append(
            {
                "title": email["title"],
                "account": email["account"],
                **decision,
            }
        )

    if not rows:
        print(
            "[triage] brain unavailable or returned no parseable replies; "
            f"skipped {skipped}"
        )
        return 0

    body = render_report(rows)
    try:
        path = save_report(body)
    except Exception as exc:
        print(f"[triage] save failed: {exc}")
        return 0

    print(f"triage saved at {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
