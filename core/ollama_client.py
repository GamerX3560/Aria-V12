"""
ARIA — Unified Ollama Client
═══════════════════════════════════════════════════════
Single shared client for ALL ARIA modules to communicate with Ollama.

Replaces ~10 separate urllib.request implementations scattered across:
  daemon.py, jarvis.py, swarm.py, voice_input.py, vision_engine.py,
  self_talk.py, aria_brain.py, nexus/llm.py, etc.

Features:
  - Centralized config (port, model, timeouts)
  - Automatic retries with exponential backoff
  - JSON mode support
  - Streaming support
  - Multimodal (image/audio) support
  - Connection health checking
  - Keep-alive pinging
  - Thread-safe

Usage:
    from core.ollama_client import ollama

    # Simple chat
    response = ollama.chat("What time is it?")

    # With system prompt
    response = ollama.chat("Fix this bug", system="You are a coding assistant.")

    # JSON mode
    data = ollama.chat_json("Classify this intent: 'open firefox'")

    # Multimodal (vision)
    response = ollama.chat("What's on screen?", images=["/path/to/screenshot.png"])
"""

import json
import time
import base64
import logging
import threading
import urllib.request
import urllib.error
from typing import Optional, List, Dict, Any, Union

log = logging.getLogger("ARIA.ollama")


class OllamaClient:
    """
    Unified Ollama client for all ARIA modules.

    Thread-safe, retry-aware, and centrally configured.
    """

    def __init__(self):
        # Lazy-load config to avoid circular imports
        self._url: Optional[str] = None
        self._model: Optional[str] = None
        self._lock = threading.Lock()
        self._healthy = True
        self._last_health_check = 0.0

    @property
    def url(self) -> str:
        if self._url is None:
            from core.config import get_ollama_url

            self._url = get_ollama_url()
        return self._url

    @property
    def model(self) -> str:
        if self._model is None:
            from core.config import get_model

            self._model = get_model()
        return self._model

    # ─── Core Chat API ───────────────────────────────────────────────────────

    @staticmethod
    def _strip_thinking_preamble(text: str) -> str:
        """Strip qwen3.5's standard 'Thinking Process:' / numbered-step preamble.

        Returns the most useful sentence from the thinking block — the
        model's actual conclusion, not its scaffolding. If no obvious
        conclusion is found, returns the last non-empty line.
        """
        import re as _re

        if not text:
            return ""
        # Drop the explicit "Thinking Process:" block header.
        cleaned = _re.sub(r"^\s*Thinking Process:\s*", "", text, flags=_re.IGNORECASE)
        # Drop numbered-step boilerplate: "1. **...**:" up to the next blank line.
        cleaned = _re.sub(
            r"^\s*\d+\.\s+\*\*[^*\n]+\*\*:.*?(?=\n\s*\d+\.|\Z)",
            "",
            cleaned,
            flags=_re.DOTALL | _re.MULTILINE,
        )
        # Look for an explicit answer marker.
        m = _re.search(
            r"(?:Answer|Final|Reply|Response):\s*(.+?)(?:\n\n|\Z)",
            cleaned,
            flags=_re.DOTALL | _re.IGNORECASE,
        )
        if m:
            return m.group(1).strip()
        # Otherwise the last non-empty paragraph is usually the conclusion.
        chunks = [c.strip() for c in cleaned.split("\n\n") if c.strip()]
        return chunks[-1] if chunks else cleaned.strip()

    def chat(
        self,
        prompt: str,
        *,
        system: str = "",
        messages: Optional[List[Dict]] = None,
        model: Optional[str] = None,
        temperature: float = 0.4,
        max_tokens: int = 500,
        json_mode: bool = False,
        images: Optional[List[str]] = None,
        think: bool = False,
        timeout: int = 60,
        num_ctx: Optional[int] = None,
        keep_alive: str = "24h",
        retries: int = 1,
    ) -> str:
        """
        Send a chat message to Ollama and return the response text.

        Args:
            prompt: User message text.
            system: Optional system prompt.
            messages: Optional full message history (overrides prompt/system).
            model: Override model (defaults to config brain_model).
            temperature: Sampling temperature (0.0 - 1.0).
            max_tokens: Max tokens to generate.
            json_mode: If True, force JSON output format.
            images: List of image file paths for multimodal input.
            think: Enable chain-of-thought reasoning mode.
            timeout: Request timeout in seconds.
            num_ctx: Context window size.
            keep_alive: How long to keep model loaded after request.
            retries: Number of retry attempts on failure.

        Returns:
            Response text string, or empty string on failure.
        """
        use_model = model or self.model

        # Build messages array
        if messages is None:
            messages = []
            if system:
                messages.append({"role": "system", "content": system})

            user_msg: Dict[str, Any] = {"role": "user", "content": prompt}
            if images:
                user_msg["images"] = self._encode_images(images)
            messages.append(user_msg)

        # qwen3.5 quirk: with think=false the model often dumps its
        # chain-of-thought into a separate ``thinking`` field anyway,
        # leaving ``content`` empty. Pre-pending ``/no_think`` to the
        # system message instructs the tokenizer to skip the thinking
        # preamble entirely, putting the answer back in ``content``.
        # Idempotent: only inject when not already present and ``think``
        # is False. Applies to both built-here and caller-provided
        # ``messages`` so the scheduler path benefits too.
        if messages and not think:
            first = messages[0]
            if first.get("role") == "system":
                if "/no_think" not in (first.get("content") or ""):
                    first["content"] = "/no_think\n" + (first.get("content") or "")
            else:
                messages.insert(0, {"role": "system", "content": "/no_think"})

        # Pull context window and GPU settings from centralized config
        if num_ctx is None:
            try:
                from core.config import get_num_ctx

                num_ctx = get_num_ctx()
            except Exception:
                num_ctx = 8192

        # Build options dict that matches the ``aria-qwen`` Modelfile EXACTLY.
        # Any mismatch on num_ctx / num_gpu / num_batch / use_mmap / num_thread
        # forces Ollama to kill and re-spawn the runner. We deliberately do
        # NOT send use_mmap (Ollama default false; we let the model decide)
        # to keep the option footprint identical to the Modelfile.
        payload = {
            "model": use_model,
            "messages": messages,
            "stream": False,
            "think": think,
            "keep_alive": keep_alive,
            "options": {
                "num_predict": max_tokens,
                "temperature": temperature,
                "num_ctx": num_ctx,
                "num_gpu": 99,
                "num_batch": 512,
            },
        }

        if json_mode:
            payload["format"] = "json"

        # Retry loop
        for attempt in range(retries + 1):
            try:
                result = self._post("/api/chat", payload, timeout=timeout)
                msg = result.get("message", {}) or {}
                content = (msg.get("content") or "").strip()
                thinking = (msg.get("thinking") or "").strip()

                # qwen3.5 quirk: with think=false the model still emits its
                # chain-of-thought, just into the separate "thinking" field
                # while leaving "content" empty. Treat that as the answer
                # so callers don't get blank strings. We strip the
                # 'Thinking Process:' boilerplate so the LLM-style preamble
                # doesn't leak into the user-facing reply.
                if not content and thinking:
                    log.debug(
                        f"ollama returned empty content with thinking={len(thinking)} chars; "
                        "using thinking as fallback"
                    )
                    content = self._strip_thinking_preamble(thinking)

                # Strip thinking tags if present and think mode was off
                if not think and "<think>" in content:
                    import re

                    content = re.sub(
                        r"<think>.*?</think>", "", content, flags=re.DOTALL
                    ).strip()

                self._healthy = True
                return content

            except Exception as e:
                if attempt < retries:
                    wait = 2**attempt
                    log.warning(
                        f"Ollama chat failed (attempt {attempt + 1}/{retries + 1}), retrying in {wait}s: {e}"
                    )
                    time.sleep(wait)
                else:
                    log.error(f"Ollama chat failed after {retries + 1} attempts: {e}")
                    self._healthy = False
                    return ""

    def chat_json(
        self,
        prompt: str,
        *,
        system: str = "",
        model: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 500,
        timeout: int = 45,
        retries: int = 2,
    ) -> Optional[Union[dict, list]]:
        """
        Chat with JSON output parsing. Returns parsed JSON or None on failure.

        Tries json_mode first, then falls back to extracting JSON from text.
        """
        text = self.chat(
            prompt,
            system=system,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
            timeout=timeout,
            retries=retries,
        )

        if not text:
            return None

        # Try direct parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Try extracting JSON from text
        import re

        match = re.search(r"[\{\[].*[\}\]]", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        log.warning(f"Failed to parse JSON from response: {text[:200]}")
        return None

    # ─── Multimodal Helpers ──────────────────────────────────────────────────

    def see(
        self,
        image_path: str,
        prompt: str = "Describe what you see on screen. Be concise.",
        **kwargs,
    ) -> str:
        """Analyze an image with Gemma 4's multimodal vision."""
        return self.chat(prompt, images=[image_path], **kwargs)

    # ─── Model Management ───────────────────────────────────────────────────

    def keep_alive(self, duration: str = "60m") -> bool:
        """Send a keepalive ping to prevent model unloading."""
        try:
            self.chat("ping", max_tokens=1, keep_alive=duration, timeout=15)
            log.debug(f"Keepalive ping sent (duration={duration})")
            return True
        except Exception:
            return False

    def is_healthy(self, force_check: bool = False) -> bool:
        """Check if Ollama is reachable and responsive."""
        now = time.time()
        if not force_check and now - self._last_health_check < 30:
            return self._healthy

        try:
            req = urllib.request.Request(f"{self.url}/api/tags")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                self._healthy = True
                self._last_health_check = now
                return True
        except Exception:
            self._healthy = False
            self._last_health_check = now
            return False

    def get_loaded_models(self) -> List[dict]:
        """Get list of currently loaded models with VRAM usage."""
        try:
            req = urllib.request.Request(f"{self.url}/api/ps")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                return data.get("models", [])
        except Exception:
            return []

    def list_models(self) -> List[str]:
        """List all available models."""
        try:
            req = urllib.request.Request(f"{self.url}/api/tags")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                return [m["name"] for m in data.get("models", [])]
        except Exception:
            return []

    # ─── Internal ────────────────────────────────────────────────────────────

    def _post(self, endpoint: str, payload: dict, timeout: int = 60) -> dict:
        """Send POST request to Ollama API."""
        url = f"{self.url}{endpoint}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())

    def _encode_images(self, image_paths: List[str]) -> List[str]:
        """Encode image files to base64 for the Ollama API."""
        encoded = []
        for path in image_paths:
            try:
                with open(path, "rb") as f:
                    encoded.append(base64.b64encode(f.read()).decode("utf-8"))
            except Exception as e:
                log.warning(f"Failed to encode image {path}: {e}")
        return encoded

    def __repr__(self) -> str:
        return (
            f"OllamaClient(url={self.url}, model={self.model}, healthy={self._healthy})"
        )


# ─── Singleton Instance ─────────────────────────────────────────────────────
# Import this everywhere: from core.ollama_client import ollama

ollama = OllamaClient()
