"""
ARIA v11 — Context Compressor
═══════════════════════════════════════════════════════
Compress conversation history to fit more into the 16K context window.

Uses LLMLingua-2 for token-level prompt compression:
  - Removes low-information tokens while preserving meaning
  - 3-5x compression ratio with minimal semantic loss
  - Uses BERT-level model (runs on CPU, doesn't compete with GPU)

Integration with context_assembler.py:
  1. context_assembler builds the raw context
  2. context_compressor compresses conversation history
  3. Compressed context fits more relevant info in 16K window

Usage:
    from core.context_compressor import compressor

    # Compress text (3-5x reduction)
    compressed = compressor.compress("Long conversation history...")

    # Compress with target ratio
    compressed = compressor.compress(text, target_ratio=0.3)  # Keep 30%

    # Get compression stats
    stats = compressor.stats
"""

import logging
import time
from typing import Optional

log = logging.getLogger("ARIA.compressor")


class ContextCompressor:
    """
    LLMLingua-2 powered context compressor.

    Reduces token count by 3-5x while preserving semantic meaning.
    Runs on CPU (BERT-level model) so it doesn't compete with GPU inference.
    """

    def __init__(self):
        self._compressor = None
        self._initialized = False
        self._total_original = 0
        self._total_compressed = 0
        self._call_count = 0

    def _ensure_init(self):
        """Lazy-initialize the LLMLingua-2 compressor."""
        if self._initialized:
            return

        try:
            from llmlingua import PromptCompressor

            self._compressor = PromptCompressor(
                model_name="microsoft/llmlingua-2-xlm-roberta-large-meetingbank",
                use_llmlingua2=True,
                device_map="cpu",  # Run on CPU to keep GPU free for LLM
            )
            self._initialized = True
            log.info("✅ Context compressor initialized (LLMLingua-2, CPU)")

        except ImportError:
            log.warning("⚠️ llmlingua not installed. Run: pip install llmlingua")
            self._initialized = True
        except Exception as e:
            log.error(f"❌ LLMLingua initialization failed: {e}")
            # Fallback: try the smaller/simpler model
            try:
                from llmlingua import PromptCompressor

                self._compressor = PromptCompressor(
                    model_name="microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank",
                    use_llmlingua2=True,
                    device_map="cpu",
                )
                self._initialized = True
                log.info(
                    "✅ Context compressor initialized (LLMLingua-2 BERT-base, CPU)"
                )
            except Exception as e2:
                log.error(f"❌ LLMLingua fallback also failed: {e2}")
                self._initialized = True

    def compress(
        self,
        text: str,
        *,
        target_ratio: float = 0.4,
        min_length: int = 100,
        force_tokens: Optional[list[str]] = None,
    ) -> str:
        """
        Compress text while preserving semantic meaning.

        Args:
            text: The text to compress.
            target_ratio: Target compression ratio (0.3 = keep 30%).
            min_length: Don't compress texts shorter than this.
            force_tokens: Tokens to always preserve (e.g., tool names).

        Returns:
            Compressed text, or original text if compression unavailable.
        """
        # Skip if too short
        if len(text) < min_length:
            return text

        self._ensure_init()
        if self._compressor is None:
            return text

        try:
            start = time.monotonic()

            result = self._compressor.compress_prompt(
                text,
                rate=target_ratio,
                force_tokens=force_tokens or [],
                drop_consecutive=True,
            )

            compressed = result.get("compressed_prompt", text)
            elapsed = time.monotonic() - start

            # Track stats
            original_len = len(text)
            compressed_len = len(compressed)
            ratio = compressed_len / max(1, original_len)

            self._total_original += original_len
            self._total_compressed += compressed_len
            self._call_count += 1

            log.debug(
                f"[COMPRESSOR] {original_len} → {compressed_len} chars "
                f"({ratio:.0%} kept, {elapsed:.2f}s)"
            )

            return compressed

        except Exception as e:
            log.error(f"[COMPRESSOR] Compression failed: {e}")
            return text

    def compress_messages(
        self,
        messages: list[dict],
        *,
        target_ratio: float = 0.4,
        skip_recent: int = 2,
    ) -> list[dict]:
        """
        Compress a message history, preserving recent messages.

        Args:
            messages: List of message dicts with 'role' and 'content'.
            target_ratio: Compression ratio for older messages.
            skip_recent: Number of recent messages to leave uncompressed.

        Returns:
            New message list with older messages compressed.
        """
        if len(messages) <= skip_recent:
            return messages

        result = []
        cutoff = len(messages) - skip_recent

        for i, msg in enumerate(messages):
            if i < cutoff and msg.get("role") != "system":
                # Compress older non-system messages
                compressed_content = self.compress(
                    msg["content"],
                    target_ratio=target_ratio,
                )
                result.append({**msg, "content": compressed_content})
            else:
                # Keep system prompts and recent messages intact
                result.append(msg)

        return result

    @property
    def stats(self) -> dict:
        """Get compression statistics."""
        overall_ratio = (
            self._total_compressed / max(1, self._total_original)
            if self._call_count > 0
            else 1.0
        )
        return {
            "calls": self._call_count,
            "total_original_chars": self._total_original,
            "total_compressed_chars": self._total_compressed,
            "overall_ratio": f"{overall_ratio:.0%}",
            "chars_saved": self._total_original - self._total_compressed,
        }

    @property
    def is_available(self) -> bool:
        """Check if compressor is available."""
        self._ensure_init()
        return self._compressor is not None


# ─── Singleton ───────────────────────────────────────────────────────────────

compressor = ContextCompressor()
"""Global context compressor instance."""
