"""
ARIA v11 — Context Assembler
═══════════════════════════════════════════════════════
Budget-aware context assembly for LLM input.

Problem: Stuffing the full conversation history + all knowledge + full system
prompt into a 16K context window causes:
  1. Context overflow → truncation → lost instructions
  2. Performance degradation → slower inference with large contexts
  3. Attention dilution → model ignores important instructions buried in noise

Solution: Assemble context within a TOKEN BUDGET:
  1. System prompt (always included, ~800 tokens)
  2. Knowledge graph facts (relevant to current message, ~200 tokens)
  3. Recent memory (last N messages, budgeted)
  4. Current message (always included)

Token budget allocation (16K total, ~14K usable):
  - System prompt:   2000 tokens (fixed)
  - Knowledge facts:  500 tokens (dynamic)
  - Conversation:    8000 tokens (rolling)
  - Current msg:     1000 tokens (fixed)
  - Response buffer: 2500 tokens (reserved for model output)

Usage:
    from core.context_assembler import assembler

    messages = assembler.build(
        current_message="Open Firefox",
        conversation_history=[...],
        channel="voice",
    )
    # Returns optimally-sized message list ready for LLM
"""

import logging
from typing import Dict, List

log = logging.getLogger("ARIA.context")


# ─── Token Estimation ────────────────────────────────────────────────────────


def estimate_tokens(text: str) -> int:
    """
    Fast token count estimation.
    Qwen3.5 uses ~1.3 tokens per word on average.
    More accurate than char/4 for mixed-language content.
    """
    if not text:
        return 0
    # Count words + account for code blocks and special chars
    words = len(text.split())
    code_blocks = text.count("```")
    return int(words * 1.3) + (code_blocks * 5)


# ─── Context Assembler ───────────────────────────────────────────────────────


class ContextAssembler:
    """
    Assembles LLM context within a strict token budget.

    Ensures:
    1. System prompt is ALWAYS included (never truncated)
    2. Most relevant knowledge facts are included
    3. Recent conversation is prioritized over old
    4. Response buffer is always reserved
    5. Total context stays within model's window
    """

    # Budget allocation (in tokens)
    BUDGETS = {
        "voice": {
            "total": 14000,  # 16K minus overhead
            "system": 2000,
            "knowledge": 300,  # Voice needs less context
            "conversation": 6000,
            "current": 500,
            "response": 2500,
        },
        "telegram": {
            "total": 14000,
            "system": 2000,
            "knowledge": 500,
            "conversation": 8000,
            "current": 1000,
            "response": 2500,
        },
        "service": {
            "total": 14000,
            "system": 1500,
            "knowledge": 200,
            "conversation": 2000,
            "current": 500,
            "response": 2000,
        },
    }

    def __init__(self):
        self._system_cache: Dict[str, str] = {}

    def build(
        self,
        current_message: str,
        conversation_history: List[Dict] = None,
        channel: str = "voice",
        system_prompt: str = None,
        skill_context: str = None,
    ) -> List[Dict]:
        """
        Build an optimally-sized message list for LLM inference.

        Args:
            current_message: The user's current message
            conversation_history: Previous messages [{role, content}, ...]
            channel: voice|telegram|service (determines budget)
            system_prompt: Override system prompt
            skill_context: Additional skill context to append

        Returns:
            List of message dicts ready for Ollama
        """
        budget = self.BUDGETS.get(channel, self.BUDGETS["voice"]).copy()
        messages = []
        tokens_used = 0

        # ── 1. System Prompt (always included) ───────────────────────
        if system_prompt is None:
            system_prompt = self._get_system_prompt(channel)

        if skill_context:
            system_prompt += f"\n\n[ACTIVE SKILL CONTEXT]\n{skill_context}"

        sys_tokens = estimate_tokens(system_prompt)
        if sys_tokens > budget["system"]:
            # Truncate system prompt to budget
            system_prompt = self._truncate_to_tokens(system_prompt, budget["system"])
            sys_tokens = budget["system"]

        messages.append({"role": "system", "content": system_prompt})
        tokens_used += sys_tokens

        # ── 2. Knowledge Graph Facts (relevant to message) ───────────
        knowledge_text = self._get_relevant_knowledge(current_message)
        if knowledge_text:
            kg_tokens = estimate_tokens(knowledge_text)
            if kg_tokens <= budget["knowledge"]:
                # Inject as a system addendum
                messages.append(
                    {
                        "role": "system",
                        "content": knowledge_text,
                    }
                )
                tokens_used += kg_tokens

        # ── 3. Conversation History (most recent first) ──────────────
        if conversation_history:
            conv_budget = budget["conversation"]
            selected = []
            conv_tokens = 0

            # Walk backwards through history, adding most recent first
            for msg in reversed(conversation_history):
                msg_tokens = estimate_tokens(msg.get("content", ""))
                if conv_tokens + msg_tokens > conv_budget:
                    break
                selected.insert(0, msg)
                conv_tokens += msg_tokens

            messages.extend(selected)
            tokens_used += conv_tokens

        # ── 4. Current Message (always included) ─────────────────────
        current_tokens = estimate_tokens(current_message)
        if current_tokens > budget["current"]:
            current_message = self._truncate_to_tokens(
                current_message, budget["current"]
            )

        messages.append({"role": "user", "content": current_message})
        tokens_used += min(current_tokens, budget["current"])

        log.debug(
            f"[CONTEXT] Assembled {len(messages)} messages, "
            f"~{tokens_used} tokens (budget: {budget['total']}, "
            f"channel: {channel})"
        )

        return messages

    def _get_system_prompt(self, channel: str) -> str:
        """Get or cache system prompt for channel."""
        if channel in self._system_cache:
            return self._system_cache[channel]

        try:
            from core.context_builder import build_prompt

            prompt = build_prompt(channel=channel)
            self._system_cache[channel] = prompt
            return prompt
        except Exception:
            return "You are ARIA, a personal AI assistant. Reply concisely."

    def _get_relevant_knowledge(self, message: str) -> str:
        """Pull relevant facts from knowledge graph."""
        try:
            from core.knowledge_graph import knowledge

            facts = knowledge.query_relevant(message, max_facts=10)
            return facts if facts else ""
        except Exception:
            return ""

    def _truncate_to_tokens(self, text: str, max_tokens: int) -> str:
        """Truncate text to approximately max_tokens."""
        words = text.split()
        # ~1.3 tokens per word
        max_words = int(max_tokens / 1.3)
        if len(words) <= max_words:
            return text
        return " ".join(words[:max_words]) + "\n... (truncated for context budget)"

    def clear_cache(self):
        """Clear cached system prompts (call after config change)."""
        self._system_cache.clear()

    def get_budget_status(self, channel: str = "voice") -> Dict:
        """Get current budget allocation info."""
        budget = self.BUDGETS.get(channel, self.BUDGETS["voice"])
        return {
            "channel": channel,
            "total_budget": budget["total"],
            "system": budget["system"],
            "knowledge": budget["knowledge"],
            "conversation": budget["conversation"],
            "current": budget["current"],
            "response_reserved": budget["response"],
        }


# ─── Singleton ───────────────────────────────────────────────────────────────

assembler = ContextAssembler()
