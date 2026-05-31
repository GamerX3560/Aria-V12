"""
Nexus LLM Client — Local Gemma 4 E4B via Ollama (ENHANCED)

Critical design decisions:
  - think: false → disables internal reasoning, 10x faster, no VRAM leak
  - Keepalive ping every 4 min → model never unloads from GPU
  - Context 4096 tokens (model is 3.4GB, safely fits in 7GB with 4K ctx)
  - Automatic VRAM verification before starting
  - Queued calls → prevents GPU memory spikes from concurrent requests
  - Call counting + timing for post-run statistics
"""

import json
import time
import asyncio
import logging
import subprocess
import urllib.request
import urllib.error
from typing import Optional

log = logging.getLogger("Nexus.LLM")

# Global counters
_call_count = 0
_total_time = 0.0
_keepalive_task: Optional[asyncio.Task] = None
_call_lock = asyncio.Lock()  # Serialize LLM calls (single GPU)


def get_stats() -> dict:
    """Return LLM call statistics."""
    return {
        "calls": _call_count,
        "total_seconds": round(_total_time, 1),
        "avg_seconds": round(_total_time / max(_call_count, 1), 2),
    }


class NexusLLM:
    """Local Gemma 4 E4B — brain of Nexus. No thinking mode, max speed."""

    def __init__(self, url: str = None, model: str = None, ctx: int = 8192):
        # Use centralized config — no more hardcoded ports/models
        from core.config import get_ollama_url, get_model

        self.url = url or get_ollama_url()
        self.model = model or get_model()
        self.ctx = ctx
        self._timeout = 120

    # ─── Core API ────────────────────────────────────

    async def ask(
        self,
        prompt: str,
        max_tokens: int = 1000,
        temperature: float = 0.3,
        system: str = "",
    ) -> str:
        """Send prompt to Qwen, return text response. Serialized via lock."""
        global _call_count, _total_time

        messages = []
        if system:
            messages.append({"role": "system", "content": system[:1500]})
        # Truncate prompt to fit context (8192 tokens ≈ 24K chars)
        max_prompt = (self.ctx - max_tokens - 100) * 3
        messages.append({"role": "user", "content": prompt[:max_prompt]})

        payload = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "think": False,  # CRITICAL: disables thinking, prevents VRAM leak
                "options": {
                    "num_predict": max_tokens,
                    "temperature": temperature,
                    "num_ctx": self.ctx,
                },
            }
        ).encode()

        t0 = time.time()
        try:
            async with _call_lock:  # One call at a time (GPU constraint)
                result = await asyncio.to_thread(self._http_post, payload)
            text = result.get("message", {}).get("content", "").strip()
            elapsed = time.time() - t0
            _call_count += 1
            _total_time += elapsed
            if _call_count % 100 == 0:
                log.info(
                    f"  [LLM] {_call_count} calls, "
                    f"avg {_total_time / _call_count:.2f}s/call, "
                    f"total {_total_time:.0f}s"
                )
            return text
        except Exception as e:
            elapsed = time.time() - t0
            _call_count += 1
            _total_time += elapsed
            log.error(f"  [LLM] Error ({elapsed:.1f}s): {e}")
            return ""

    def _http_post(self, payload: bytes) -> dict:
        """Synchronous HTTP POST to Ollama."""
        req = urllib.request.Request(
            f"{self.url}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            return json.loads(resp.read().decode())

    # ─── JSON Extraction ─────────────────────────────

    async def ask_json(
        self, prompt: str, max_tokens: int = 800, retries: int = 2
    ) -> Optional[dict | list]:
        """Ask LLM and parse JSON from response. Retry on failure."""
        import re

        for attempt in range(retries + 1):
            text = await self.ask(prompt, max_tokens=max_tokens, temperature=0.15)
            if not text:
                continue
            try:
                # Try direct parse first
                return json.loads(text)
            except json.JSONDecodeError:
                pass
            try:
                # Find JSON in response
                match = re.search(r"[\{\[].*[\}\]]", text, re.DOTALL)
                if match:
                    return json.loads(match.group())
            except json.JSONDecodeError:
                if attempt < retries:
                    log.debug(f"  [LLM] JSON retry {attempt + 1}/{retries}")
        return None

    # ─── Specialized Functions ───────────────────────

    async def score_relevance(self, content: str, target: str) -> int:
        """Score content relevance to target (0-100)."""
        prompt = f"""Rate relevance of this content to "{target}" (0-100).
0=irrelevant, 50=somewhat related, 80+=directly useful tool/library, 95+=perfect match.

CONTENT:
{content[:600]}

Return ONLY a number 0-100."""
        text = await self.ask(prompt, max_tokens=10, temperature=0.1)
        try:
            import re

            nums = re.findall(r"\d+", text)
            if nums:
                return min(100, max(0, int(nums[0])))
        except Exception:
            pass
        return 30

    async def decide_follow(self, url: str, snippet: str, target: str) -> bool:
        """LLM decides if a link is worth following."""
        prompt = f"""Should I follow this URL to find tools for "{target}"?
URL: {url}
Preview: {snippet[:300]}
Answer YES or NO only."""
        text = await self.ask(prompt, max_tokens=5, temperature=0.1)
        return "yes" in text.lower()

    async def extract_tools(self, text: str, context: str) -> list[str]:
        """Extract tool/library names from raw text."""
        prompt = f"""From this text about "{context}", extract ALL software tools, libraries, or projects mentioned.
Return ONLY a JSON array of names: ["tool1", "tool2"]
If none found return [].

TEXT:
{text[:1500]}"""
        result = await self.ask_json(prompt, max_tokens=300)
        if isinstance(result, list):
            return [str(t) for t in result if isinstance(t, str)]
        return []

    # ─── GPU/Model Management ────────────────────────

    async def ensure_loaded(self):
        """Pre-load model into GPU and verify it's using VRAM properly."""
        log.info("[LLM] Verifying model is GPU-loaded...")

        # 1. Check Ollama is running
        try:
            req = urllib.request.Request(f"{self.url}/api/tags")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                models = [m["name"] for m in data.get("models", [])]
                if self.model not in models:
                    log.error(
                        f"  [LLM] Model {self.model} not found! Available: {models}"
                    )
                    return False
        except Exception as e:
            log.error(f"  [LLM] Ollama not reachable: {e}")
            log.info("  [LLM] Attempting to start Ollama...")
            try:
                subprocess.Popen(
                    [
                        "bash",
                        str(
                            __import__("pathlib").Path.home()
                            / "aria"
                            / "start-ollama.sh"
                        ),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                await asyncio.sleep(5)
            except Exception:
                return False

        # 2. Warm up: send a tiny request to load model into VRAM
        test = await self.ask("Hi", max_tokens=5)
        if not test:
            log.error("  [LLM] Model failed to respond!")
            return False

        # 3. Verify GPU offload
        try:
            req = urllib.request.Request(f"{self.url}/api/ps")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                for m in data.get("models", []):
                    total = m.get("size", 1)
                    vram = m.get("size_vram", 0)
                    pct = (vram / total) * 100 if total > 0 else 0
                    log.info(
                        f"  [LLM] {m['name']}: {vram / 1e9:.1f}GB VRAM / "
                        f"{total / 1e9:.1f}GB total ({pct:.0f}% GPU)"
                    )
                    if pct < 90:
                        log.warning("  [LLM] ⚠ Model not fully GPU-loaded!")
        except Exception:
            pass

        log.info("[LLM] ✅ Model ready on GPU")
        return True

    async def start_keepalive(self):
        """Start background keepalive pings so model never unloads from GPU."""
        global _keepalive_task

        async def _ping_loop():
            while True:
                try:
                    # Ollama unloads after 5 min idle. Ping every 4 min.
                    await asyncio.sleep(240)
                    payload = json.dumps(
                        {
                            "model": self.model,
                            "messages": [{"role": "user", "content": "ping"}],
                            "stream": False,
                            "think": False,
                            "options": {"num_predict": 1, "num_ctx": 128},
                        }
                    ).encode()
                    await asyncio.to_thread(self._http_post, payload)
                    log.debug("[LLM] Keepalive ping sent")
                except asyncio.CancelledError:
                    break
                except Exception:
                    pass

        if _keepalive_task is None or _keepalive_task.done():
            _keepalive_task = asyncio.create_task(_ping_loop())
            log.info("[LLM] Keepalive started (ping every 4 min)")

    async def stop_keepalive(self):
        """Stop keepalive pings."""
        global _keepalive_task
        if _keepalive_task and not _keepalive_task.done():
            _keepalive_task.cancel()
            _keepalive_task = None
