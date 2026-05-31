#!/usr/bin/env python3
"""ARIA reflect_with_me — weekly reflection grounded in the Memory Tree.

Pulls the last N days of leaves, asks the brain for three
leaf-anchored reflection questions, and saves the conversation as a
new leaf at ``domains/personal/reflections/reflect_<date>.md``.

Failure-closed everywhere: empty tree → graceful fallback message;
brain unreachable → graceful fallback message; never crashes.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Ensure the repo root is importable when invoked as a standalone script.
ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


REFLECT_PROMPT = """You are ARIA helping the operator reflect on the last 7 days.
Below are excerpts from their Memory Tree leaves (already compressed).
Ask exactly THREE reflection questions.
Each question must reference at least one leaf by its file path.
Tone: warm, direct, specific. No customer-service voice. No bullet
lists in the question text.

LEAVES:
{leaves_block}

REPLY FORMAT (JSON):
{{
  "questions": ["q1", "q2", "q3"],
  "themes_observed": ["theme1", "theme2"]
}}
"""


# ─────────────────────────────────────────────────────────────────────
#  Leaf gathering + prompt assembly
# ─────────────────────────────────────────────────────────────────────


def gather_leaves(tree, *, days: int, limit: int = 20):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    return tree.list_leaves(since=since, limit=limit)


def assemble_block(leaves, *, max_tokens: int = 3500) -> str:
    """Build a leaves block bounded by an approximate token budget."""

    from core.token_juice import JuiceRules, compress

    out: list[str] = []
    used = 0
    for leaf in leaves:
        path = leaf.get("path") or "<unknown>"
        # The body is on disk under leaf['path']; skip if missing.
        try:
            body = Path(path).read_text(encoding="utf-8") if path else ""
        except OSError:
            body = ""
        if not body:
            continue
        compressed = compress(
            body,
            kind="markdown",
            rules=JuiceRules(),
        ).markdown
        cost = len(compressed) // 4
        if used + cost > max_tokens:
            break
        out.append(f"### {path}\n{compressed}")
        used += cost
    return "\n\n".join(out)


# ─────────────────────────────────────────────────────────────────────
#  Brain call (failure-closed)
# ─────────────────────────────────────────────────────────────────────


def ask_brain(prompt: str) -> dict:
    """Submit the reflection prompt; return parsed JSON or a fallback dict."""

    try:
        from core.ollama_client import ollama  # type: ignore

        resp = ollama.chat(
            model="aria-qwen:latest",
            messages=[{"role": "user", "content": prompt}],
            options={"num_predict": 600, "temperature": 0.5},
            stream=False,
            keep_alive="24h",
        )
        text = resp["message"]["content"] if isinstance(resp, dict) else str(resp)
    except Exception as exc:  # noqa: BLE001
        return {"_error": f"brain unavailable: {exc}"}

    # Tolerant JSON parse — the model occasionally drops surrounding chatter.
    try:
        first = text.index("{")
        last = text.rindex("}")
        return json.loads(text[first : last + 1])
    except (ValueError, json.JSONDecodeError):
        # Fall back: treat the raw reply as a single question.
        cleaned = text.strip()
        if not cleaned:
            return {"_error": "empty brain reply"}
        return {"questions": [cleaned], "themes_observed": []}


# ─────────────────────────────────────────────────────────────────────
#  Save the reflection as a new leaf
# ─────────────────────────────────────────────────────────────────────


def save_reflection(tree, payload: dict, conversation: str = "(initial draft)") -> Path:
    today = datetime.now().strftime("%Y-%m-%d")
    questions = payload.get("questions") or []
    themes = payload.get("themes_observed") or []

    body_lines = [f"# Reflection — {today}", ""]
    if themes:
        body_lines.append("## Themes observed")
        body_lines.extend(f"- {t}" for t in themes)
        body_lines.append("")
    body_lines.append("## Questions")
    for i, q in enumerate(questions, 1):
        body_lines.append(f"{i}. {q}")
    body_lines.extend(["", "## Conversation", conversation])

    body = "\n".join(body_lines)
    path = tree.add_leaf(
        body=body,
        domain="personal/reflections",
        source="reflect_with_me",
        kind="markdown",
        title=f"Reflection — {today}",
        tags=["reflection", "weekly"],
    )
    return path


# ─────────────────────────────────────────────────────────────────────
#  Entry point
# ─────────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument(
        "--print-only",
        action="store_true",
        help="emit questions without saving",
    )
    args = parser.parse_args()

    try:
        from core.memory_tree import get_tree  # type: ignore
    except Exception as exc:  # pragma: no cover
        print(f"[reflect] memory tree unavailable: {exc}")
        return 0

    tree = get_tree()
    leaves = gather_leaves(tree, days=args.days)
    if not leaves:
        print(
            "nothing filed in the last 7 days yet — "
            "talk to me about what you've been working on instead"
        )
        return 0

    block = assemble_block(leaves)
    prompt = REFLECT_PROMPT.format(leaves_block=block or "<no leaf bodies recovered>")

    payload = ask_brain(prompt)
    if "_error" in payload:
        print(f"[reflect] brain unavailable; not saving — {payload['_error']}")
        return 0

    questions = payload.get("questions") or []
    if not questions:
        print("[reflect] brain returned no questions; nothing to save")
        return 0

    print("\n".join(questions))

    if not args.print_only:
        try:
            saved_path = save_reflection(tree, payload)
            print(f"reflection saved at {saved_path}")
        except Exception as exc:  # noqa: BLE001
            print(f"[reflect] save failed: {exc}")
            return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
