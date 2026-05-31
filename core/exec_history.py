"""
ARIA Execution History — Learns from past command outcomes
=========================================================
Every bash command ARIA runs gets logged here with its result.
Before repeating a command, ARIA checks history to avoid known failures
and reuse known-good variants.
"""

import json
import time
import logging
from pathlib import Path

log = logging.getLogger("ARIA.exec_history")

ARIA_DIR = Path.home() / "aria"
HISTORY_FILE = ARIA_DIR / "memory" / "exec_history.jsonl"
HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)

MAX_ENTRIES = 2000  # Lines to keep


def log_execution(command: str, observation: str, success: bool, context: str = ""):
    """Log a command execution outcome."""
    entry = {
        "ts": time.time(),
        "cmd": command[:400],
        "obs": observation[:300],
        "ok": success,
        "ctx": context[:100],
    }
    try:
        with open(HISTORY_FILE, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as e:
        log.warning(f"exec_history write failed: {e}")


def get_relevant_history(query: str, max_results: int = 5) -> list[dict]:
    """
    Find past executions relevant to this query.
    Simple keyword match — fast, no LLM needed.
    """
    if not HISTORY_FILE.exists():
        return []
    query_words = set(query.lower().split())
    matches = []
    try:
        lines = HISTORY_FILE.read_text().strip().split("\n")
        # Check recent 500 entries only
        for line in reversed(lines[-500:]):
            if not line.strip():
                continue
            entry = json.loads(line)
            cmd_words = set(
                (entry.get("cmd", "") + " " + entry.get("ctx", "")).lower().split()
            )
            overlap = len(query_words & cmd_words)
            if overlap >= 1:
                matches.append((overlap, entry))
        matches.sort(key=lambda x: -x[0])
        return [m[1] for m in matches[:max_results]]
    except Exception:
        return []


def build_history_context(query: str) -> str:
    """
    Build a short 'what happened last time' context string for the LLM.
    Returns empty string if no relevant history.
    """
    history = get_relevant_history(query, max_results=3)
    if not history:
        return ""

    lines = ["EXECUTION HISTORY (learn from past attempts):"]
    for h in history:
        status = "✅ worked" if h.get("ok") else "❌ failed"
        lines.append(f"  {status}: `{h['cmd'][:80]}` → {h['obs'][:60]}")
    return "\n".join(lines)
