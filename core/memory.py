"""
ARIA v8.1 — Conversation Memory with Smart Compaction
Token-budget-aware, session-persistent conversation memory system.

Upgrade from v6: Replaces dumb sliding-window trim with intelligent
compaction inspired by Claude Code's sessionMemoryCompact.ts:

1. Track approximate token count per message
2. When approaching budget, summarize old messages via LLM
3. Preserve "boundary messages" (important context markers)
4. Keep recent messages intact for coherent conversation

Token Budget Strategy:
  - min_tokens = 4000   (always keep at least this much)
  - max_tokens = 16000  (hard cap before compaction triggers)
  - preserve_recent = 8  (always keep last N message pairs)
"""

import os
import json
import time
import datetime
import threading
import logging
from pathlib import Path
from typing import Optional, List

log = logging.getLogger("ARIA.memory")

ARIA_DIR = Path.home() / "aria"
MEMORY_DIR = ARIA_DIR / "memory"
FACTS_PATH = ARIA_DIR / "memory.json"
CONVERSATIONS_DIR = MEMORY_DIR / "conversations"

# ─── Token Estimation ────────────────────────────────────
# Rough heuristic: 1 token ≈ 4 chars for English text
CHARS_PER_TOKEN = 4


def estimate_tokens(text: str) -> int:
    """Estimate token count from text length."""
    return len(text) // CHARS_PER_TOKEN


class CompactionConfig:
    """Configuration for smart memory compaction."""

    def __init__(
        self,
        min_tokens: int = 4000,
        max_tokens: int = 16000,
        preserve_recent: int = 8,
        summary_max_tokens: int = 500,
    ):
        self.min_tokens = min_tokens  # Keep at least this many tokens
        self.max_tokens = max_tokens  # Trigger compaction above this
        self.preserve_recent = preserve_recent  # Keep last N exchanges intact
        self.summary_max_tokens = summary_max_tokens  # Max tokens for summary


class ConversationMemory:
    """
    Manages conversation history with smart token-budget compaction.

    Features:
    - Token-aware compaction (not just message count)
    - LLM-powered summarization of old context
    - Boundary message preservation
    - Session save/load for persistence
    - Thread-safe operations
    - Long-term fact storage
    """

    def __init__(
        self,
        system_prompt: str,
        max_messages: int = 50,
        max_message_len: int = 3000,
        session_id: str = None,
    ):
        # NB: RLock (not Lock) so that ``save_session`` can hold the lock
        # while it reads properties like ``compaction_stats`` which themselves
        # acquire the lock. The plain Lock here was a self-deadlock — every
        # save_session call hung indefinitely, blocking the event loop.
        self._lock = threading.RLock()
        self._messages = [{"role": "system", "content": system_prompt}]
        self.max_messages = max_messages
        self.max_message_len = max_message_len
        self.session_id = session_id or datetime.datetime.now().strftime(
            "%Y%m%d_%H%M%S"
        )

        # Smart compaction config
        self.compaction = CompactionConfig()
        self._compaction_count = 0  # Track how many times we've compacted
        self._total_tokens_processed = 0

        # Use centralized config — no more hardcoded ports/models
        from core.config import get_ollama_url, get_model

        self._ollama_url = get_ollama_url()
        self._model = get_model()

        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        CONVERSATIONS_DIR.mkdir(parents=True, exist_ok=True)

    @property
    def messages(self) -> list:
        """Get a copy of the current message history."""
        with self._lock:
            return list(self._messages)

    @property
    def context_length(self) -> int:
        """Approximate total character count in context."""
        with self._lock:
            return sum(len(m.get("content", "")) for m in self._messages)

    @property
    def token_count(self) -> int:
        """Approximate total token count in context."""
        with self._lock:
            return sum(estimate_tokens(m.get("content", "")) for m in self._messages)

    @property
    def compaction_stats(self) -> dict:
        """Get compaction statistics."""
        return {
            "compactions": self._compaction_count,
            "current_tokens": self.token_count,
            "max_tokens": self.compaction.max_tokens,
            "total_processed": self._total_tokens_processed,
            "messages": len(self._messages),
        }

    def update_system_prompt(self, prompt: str):
        """Update the system prompt (always message[0])."""
        with self._lock:
            if self._messages and self._messages[0]["role"] == "system":
                self._messages[0]["content"] = prompt
            else:
                self._messages.insert(0, {"role": "system", "content": prompt})

    def push(self, role: str, content: str):
        """
        Add a message to the conversation history.
        Triggers smart compaction if token budget is exceeded.
        """
        with self._lock:
            # Compress individual long messages
            if len(content) > self.max_message_len:
                content = self._compress_message(content)

            msg = {
                "role": role,
                "content": content,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "_tokens": estimate_tokens(content),
            }
            self._messages.append(msg)
            self._total_tokens_processed += msg["_tokens"]

            # Check if compaction is needed
            total_tokens = sum(
                m.get("_tokens", estimate_tokens(m.get("content", "")))
                for m in self._messages
            )

            if total_tokens > self.compaction.max_tokens:
                self._smart_compact(total_tokens)
            elif len(self._messages) > self.max_messages + 1:
                # Fallback: simple trim if compaction isn't needed but message count is high
                system = self._messages[0]
                self._messages = [system] + self._messages[-(self.max_messages) :]
                log.info(f"Trimmed to {len(self._messages)} messages")

    def _smart_compact(self, current_tokens: int):
        """
        Smart compaction: summarize old messages to reduce token count.

        Strategy (from Claude Code sessionMemoryCompact.ts):
        1. Keep system prompt (message[0]) always
        2. Keep last N recent messages intact
        3. Summarize everything in between via LLM
        4. Insert summary as a "compaction boundary" message
        """
        system = self._messages[0]
        preserve_count = self.compaction.preserve_recent * 2  # pairs of user+assistant

        if len(self._messages) <= preserve_count + 2:
            # Not enough messages to compact
            return

        # Split: [system] + [old messages to summarize] + [recent messages to keep]
        old_messages = self._messages[1:-preserve_count]
        recent_messages = self._messages[-preserve_count:]

        if not old_messages:
            return

        # Generate summary of old messages
        summary = self._summarize_messages(old_messages)

        # Build compacted message list
        boundary_msg = {
            "role": "system",
            "content": (
                f"[CONTEXT COMPACTION #{self._compaction_count + 1}] "
                f"Summary of {len(old_messages)} earlier messages "
                f"({sum(m.get('_tokens', 0) for m in old_messages)} tokens compressed):\n\n"
                f"{summary}"
            ),
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "_tokens": estimate_tokens(summary),
            "_is_boundary": True,
        }

        self._messages = [system, boundary_msg] + recent_messages
        self._compaction_count += 1

        new_tokens = sum(
            m.get("_tokens", estimate_tokens(m.get("content", "")))
            for m in self._messages
        )
        log.info(
            f"[COMPACT] #{self._compaction_count}: {current_tokens} → {new_tokens} tokens, "
            f"{len(old_messages)} messages summarized"
        )

    def _summarize_messages(self, messages: List[dict]) -> str:
        """Summarize a batch of old messages.

        v11 fix: the previous LLM summarizer used a synchronous
        ``urllib.request.urlopen(timeout=20)`` inside ``memory.push`` — which
        is itself called from inside the agent loop's async coroutine. When
        compaction fired, the 20 s blocking call froze the entire event
        loop, manifesting as a "brain hang" between iterations. The
        heuristic summary preserves every key first-line and is more than
        good enough for context retention; we fall back to it
        unconditionally now. Setting the env var ``ARIA_LLM_COMPACTION=1``
        re-enables the LLM path with a much tighter timeout for users who
        run a separate compaction service.
        """
        if os.environ.get("ARIA_LLM_COMPACTION") != "1":
            return self._heuristic_summary(messages)

        # Build conversation text for summarization
        conv_text = ""
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")[:800]
            conv_text += f"{role}: {content}\n\n"
        if len(conv_text) > 8000:
            conv_text = (
                conv_text[:4000] + "\n...[middle omitted]...\n" + conv_text[-4000:]
            )
        try:
            # Route through ``core/ollama_client.ollama.chat`` so this call
            # uses the SAME ``num_ctx`` / ``num_gpu`` / ``keep_alive`` options
            # as every other ARIA caller. Different option sets force Ollama
            # to kill and re-spawn the runner subprocess, which is the root
            # cause of the VRAM thrash and the cold-start cost on every
            # process boot.
            from core.ollama_client import ollama as _ollama

            summary = _ollama.chat(
                "",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "/no_think\n"
                            "Summarize this conversation concisely. Focus on: "
                            "1) Key decisions made, 2) Important facts mentioned, "
                            "3) Tasks completed or pending, 4) User preferences "
                            "learned. Be brief but preserve critical context. "
                            "Max 200 words."
                        ),
                    },
                    {"role": "user", "content": conv_text},
                ],
                max_tokens=300,
                temperature=0.2,
                timeout=8,
            )
            if summary:
                return summary
        except Exception as e:
            log.warning(f"LLM summarization failed, using heuristic: {e}")
        return self._heuristic_summary(messages)

    def _heuristic_summary(self, messages: List[dict]) -> str:
        """Extract key information without LLM."""
        key_lines = []
        for msg in messages:
            content = msg.get("content", "")
            role = msg.get("role", "")
            # Keep first line of each message as summary
            first_line = content.split("\n")[0][:150]
            if first_line and role in ("user", "assistant"):
                key_lines.append(f"- [{role}] {first_line}")

        # Keep at most 20 key lines
        if len(key_lines) > 20:
            key_lines = (
                key_lines[:10]
                + ["  ... (earlier context omitted) ..."]
                + key_lines[-10:]
            )

        return "\n".join(key_lines) if key_lines else "(empty conversation segment)"

    def _compress_message(self, text: str) -> str:
        """Compress a single long message by keeping head and tail."""
        if len(text) <= self.max_message_len:
            return text

        keep = self.max_message_len // 2
        head = text[:keep]
        tail = text[-keep:]
        omitted = len(text) - (keep * 2)
        return f"{head}\n\n... [{omitted} chars omitted] ...\n\n{tail}"

    def clear(self):
        """Clear all messages except the system prompt."""
        with self._lock:
            self._messages = self._messages[:1]
            log.info("Conversation memory cleared")

    def save_session(self):
        """Save the current conversation to disk."""
        path = CONVERSATIONS_DIR / f"session_{self.session_id}.json"
        with self._lock:
            data = {
                "session_id": self.session_id,
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "compaction_stats": self.compaction_stats,
                "messages": self._messages,
            }
        try:
            with open(path, "w") as f:
                json.dump(data, f, indent=2, default=str)
            log.info(f"Session saved to {path}")
        except Exception as e:
            log.error(f"Failed to save session: {e}")

    def load_last_session(self) -> bool:
        """Load the most recent conversation session."""
        try:
            sessions = sorted(
                CONVERSATIONS_DIR.glob("session_*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if not sessions:
                log.info("No previous session found")
                return False

            with open(sessions[0], "r") as f:
                data = json.load(f)

            with self._lock:
                system = self._messages[0] if self._messages else None
                self._messages = data.get("messages", [])
                if system and (
                    not self._messages or self._messages[0]["role"] != "system"
                ):
                    self._messages.insert(0, system)
                elif system:
                    self._messages[0] = system

            log.info(
                f"Loaded session from {sessions[0].name} ({len(self._messages)} messages)"
            )
            return True
        except Exception as e:
            log.error(f"Failed to load session: {e}")
            return False

    # ─── Long-Term Fact Storage ───────────────────────────

    @staticmethod
    def _load_facts() -> dict:
        try:
            with open(FACTS_PATH, "r") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {"facts": {}, "preferences": {}, "skills": {}}

    @staticmethod
    def _save_facts(data: dict):
        tmp = str(FACTS_PATH) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, str(FACTS_PATH))

    def store_fact(self, key: str, value: str):
        """Store a fact in long-term memory."""
        data = self._load_facts()
        data["facts"][key] = {"value": value, "added": time.strftime("%Y-%m-%d")}
        self._save_facts(data)
        log.info(f"Stored fact: {key} = {value}")

    def recall_fact(self, query: str) -> Optional[str]:
        """Fuzzy-search for a fact in long-term memory."""
        data = self._load_facts()
        query_lower = query.lower()

        for key, info in data.get("facts", {}).items():
            if (
                query_lower in key.lower()
                or query_lower in str(info.get("value", "")).lower()
            ):
                return info["value"]

        for name, info in data.get("skills", {}).items():
            if (
                query_lower in name.lower()
                or query_lower in info.get("trigger", "").lower()
            ):
                return f"SKILL:{info['script']}"

        return None

    def get_facts_summary(self) -> str:
        """Get a formatted summary of all stored facts."""
        data = self._load_facts()
        lines = []
        for k, v in data.get("facts", {}).items():
            lines.append(f"  • {k}: {v['value']}")
        for k, v in data.get("skills", {}).items():
            lines.append(f"  ⚡ {k}: {v.get('trigger', 'no trigger')}")
        return "\n".join(lines) if lines else "  (no facts stored)"
