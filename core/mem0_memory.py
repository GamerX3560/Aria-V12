"""
ARIA v11 — Mem0 Memory Integration
═══════════════════════════════════════════════════════
Intelligent conversational memory layer using Mem0.

Architecture:
  - knowledge_graph.py → Structured facts (identity, devices, rules)
  - mem0_memory.py → Conversational memory (learned preferences, behavior)

Mem0 automatically:
  1. Extracts facts from conversation text
  2. Stores them in a local vector store
  3. Retrieves relevant memories based on context
  4. Deduplicates and updates conflicting facts

Usage:
    from core.mem0_memory import memory

    # Add conversation to memory
    memory.add("I prefer dark mode and VS Code as my editor", user_id="mangesh")

    # Search relevant memories
    results = memory.search("What editor should I open?", user_id="mangesh")
    # → [{"memory": "User prefers VS Code as editor", "score": 0.95}]

    # Get all memories
    all_mems = memory.get_all(user_id="mangesh")
"""

import logging
from typing import Optional

log = logging.getLogger("ARIA.mem0_memory")


class AriaMemory:
    """
    Mem0-powered conversational memory for ARIA.

    Layers on top of knowledge_graph.py:
    - knowledge_graph = structured facts (identity, devices, rules)
    - mem0_memory = learned conversational facts (preferences, behavior)
    """

    def __init__(self):
        self._mem0 = None
        self._initialized = False
        self._user_id = "mangesh"  # Default user

    def _ensure_init(self):
        """Lazy-initialize Mem0 with Ollama backend."""
        if self._initialized:
            return

        try:
            from mem0 import Memory
            from core.config import get_ollama_url, get_model

            ollama_url = get_ollama_url()
            model = get_model()

            config = {
                "llm": {
                    "provider": "ollama",
                    "config": {
                        "model": model,
                        "ollama_base_url": ollama_url,
                        "temperature": 0.1,
                        "max_tokens": 200,
                    },
                },
                "embedder": {
                    "provider": "ollama",
                    "config": {
                        "model": "nomic-embed-text",
                        "ollama_base_url": ollama_url,
                    },
                },
                "vector_store": {
                    "provider": "qdrant",
                    "config": {
                        "collection_name": "aria_memory",
                        "path": "/home/gamerx/aria/memory/mem0_qdrant",
                        "embedding_model_dims": 768,
                    },
                },
                "version": "v1.1",
            }

            self._mem0 = Memory.from_config(config)
            self._initialized = True
            log.info("✅ Mem0 memory layer initialized (Ollama + local Qdrant)")

        except ImportError:
            log.warning("⚠️ mem0 not installed. Run: pip install mem0ai")
            self._initialized = True  # Don't retry
        except Exception as e:
            log.error(f"❌ Mem0 initialization failed: {e}")
            self._initialized = True

    def add(
        self,
        text: str,
        *,
        user_id: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> dict:
        """
        Add a conversation/text to memory.

        Mem0 automatically extracts facts and stores them.

        Args:
            text: Conversation text to process.
            user_id: User identifier (default: "mangesh").
            metadata: Optional metadata dict.

        Returns:
            Dict with extraction results, or empty dict on failure.
        """
        self._ensure_init()
        if self._mem0 is None:
            return {}

        uid = user_id or self._user_id
        try:
            result = self._mem0.add(text, user_id=uid, metadata=metadata or {})
            log.debug(f"[MEM0] Added memory for {uid}: {text[:80]}...")
            return result
        except Exception as e:
            log.error(f"[MEM0] Failed to add memory: {e}")
            return {}

    def search(
        self,
        query: str,
        *,
        user_id: Optional[str] = None,
        limit: int = 5,
    ) -> list[dict]:
        """
        Search for relevant memories.

        Args:
            query: Search query text.
            user_id: User identifier.
            limit: Max number of results.

        Returns:
            List of memory dicts with 'memory' and 'score' keys.
        """
        self._ensure_init()
        if self._mem0 is None:
            return []

        uid = user_id or self._user_id
        try:
            results = self._mem0.search(
                query,
                filters={"user_id": uid},
                top_k=limit,
            )
            # Normalize result format
            if isinstance(results, dict):
                return results.get("results", results.get("memories", []))
            elif isinstance(results, list):
                return results
            return []
        except Exception as e:
            log.error(f"[MEM0] Search failed: {e}")
            return []

    def get_all(
        self,
        *,
        user_id: Optional[str] = None,
    ) -> list[dict]:
        """
        Get all stored memories for a user.

        Returns:
            List of all memory entries.
        """
        self._ensure_init()
        if self._mem0 is None:
            return []

        uid = user_id or self._user_id
        try:
            results = self._mem0.get_all(filters={"user_id": uid})
            if isinstance(results, dict):
                return results.get("results", results.get("memories", []))
            elif isinstance(results, list):
                return results
            return []
        except Exception as e:
            log.error(f"[MEM0] get_all failed: {e}")
            return []

    def get_relevant_context(
        self,
        message: str,
        *,
        user_id: Optional[str] = None,
        max_tokens: int = 300,
    ) -> str:
        """
        Get relevant memory context formatted for LLM injection.

        Returns a text block like:
            [REMEMBERED FACTS]
            • User prefers dark mode
            • User's favorite editor is VS Code
            • User uses Arch Linux
        """
        memories = self.search(message, user_id=user_id, limit=5)
        if not memories:
            return ""

        facts = []
        total_chars = 0
        for mem in memories:
            text = mem.get("memory", "") if isinstance(mem, dict) else str(mem)
            if text and total_chars + len(text) < max_tokens * 4:  # ~4 chars/token
                facts.append(f"• {text}")
                total_chars += len(text)

        if not facts:
            return ""

        return "[REMEMBERED FACTS]\n" + "\n".join(facts)

    @property
    def is_available(self) -> bool:
        """Check if Mem0 is available and initialized."""
        self._ensure_init()
        return self._mem0 is not None


# ─── Singleton ───────────────────────────────────────────────────────────────

memory = AriaMemory()
"""Global Mem0 memory instance."""


# ─── v12 Phase V — fire-and-forget conversation harvest ─────────────


def harvest_turn(
    user_text: str,
    assistant_reply: str,
    *,
    user_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    """Fire-and-forget — schedule a Mem0 add for one turn.

    Caller MUST be inside a running asyncio loop. Failures are silent;
    the user-facing reply is never blocked. Skips empty pairs and
    very-short turns (< 8 chars combined) to keep the store clean.
    """
    if not user_text or not assistant_reply:
        return
    pair = f"User: {user_text.strip()}\nAssistant: {assistant_reply.strip()}"
    if len(pair) < 24:
        return

    try:
        import asyncio

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Not in an event loop — fire as a synchronous best-effort
            # add, but only if Mem0 is already initialised (don't pay
            # the init cost on a first turn from the CLI).
            if memory.is_available:
                try:
                    memory.add(pair, user_id=user_id, metadata=metadata)
                except Exception:  # pragma: no cover — defensive
                    pass
            return

        async def _go() -> None:
            try:
                await asyncio.to_thread(
                    memory.add, pair, user_id=user_id, metadata=metadata or {}
                )
            except Exception as exc:
                log.debug("[MEM0] harvest failed: %s", exc)

        loop.create_task(_go())
    except Exception as exc:  # pragma: no cover — defensive
        log.debug("[MEM0] harvest scheduling failed: %s", exc)
