"""
ARIA v10 — Intent Engine
═══════════════════════════════════════════════════════
Zero-keyword intent classification using Gemma 4 E4B.

Instead of: if "switch to male voice" in text.lower()
We do:      intent = engine.classify("change the voice to something deeper")
            → {action: "voice_config", params: {gender: "male"}, tier: "notify_auto"}

The LLM outputs structured JSON — no regex, no keyword lists, no hardcoded logic.
Everything is semantically understood by the brain.
"""

import json
import time
import logging
import yaml
from pathlib import Path
from typing import Dict, Optional, Tuple

log = logging.getLogger("ARIA.intent")

ARIA_DIR = Path.home() / "aria"

# ─── Intent Classification Prompt ────────────────────────────────────────────

_CLASSIFY_PROMPT = """You are an intent classification engine for ARIA, an autonomous AI assistant.

Given a user message, classify it into a structured intent. Output ONLY valid JSON matching this exact schema:

{
  "action": "<category>",
  "sub_action": "<specific action within category>",
  "params": {<extracted entities and parameters>},
  "device": "<pc|phone|cloud|ambiguous>",
  "tier": "<auto|notify_auto|ask>",
  "urgency": "<low|medium|high|critical>",
  "reasoning": "<1-sentence explanation of classification>"
}

Action categories (not exhaustive — create new ones if needed):
- system_control: volume, brightness, power, apps, processes, screenshots
- communication: email, messaging, calls, social media posts
- information: questions, lookups, calculations, weather, time
- code: coding tasks, git, debugging, deployment
- file_ops: create, move, delete, search files/directories
- media: music, video, images, camera
- research: web search, deep research, fact-checking
- creative: writing, design, content creation
- device_control: phone operations, remote device management
- voice_config: TTS settings, voice model, speech parameters
- reminder: time-based alerts, scheduled tasks
- self_management: ARIA settings, skill management, memory ops
- conversation: casual chat, greetings, jokes, personal questions
- monitoring: system health, email watch, calendar, proactive checks
- life_management: career, academic, professional profile, resume

Device resolution rules:
- "phone/android/mobile" → phone
- "computer/pc/system/desktop/this machine" → pc  
- If action can only run on PC (system commands, files) → pc
- If action involves phone apps (instagram, whatsapp, camera) → phone
- If unclear → ambiguous

Safety tier rules (use your judgment):
- auto: read-only, monitoring, local state queries, calculations
- notify_auto: low-risk writes (git commit, save file, draft email, change settings)
- ask: destructive or external actions (send email, delete files, install packages, make calls, post to social media)

Current time: {current_time}

User message: {message}"""

# ─── Cache for frequent intents ──────────────────────────────────────────────


class IntentCache:
    """LRU cache for frequent intent patterns to avoid redundant LLM calls."""

    def __init__(self, max_size: int = 200):
        self._cache: Dict[str, Tuple[dict, float]] = {}
        self._max_size = max_size
        self._hits = 0
        self._misses = 0

    def get(self, key: str) -> Optional[dict]:
        """Get cached intent if fresh (< 1 hour old)."""
        if key in self._cache:
            intent, timestamp = self._cache[key]
            if time.time() - timestamp < 3600:  # 1 hour TTL
                self._hits += 1
                return intent
            else:
                del self._cache[key]
        self._misses += 1
        return None

    def put(self, key: str, intent: dict):
        """Cache an intent result."""
        if len(self._cache) >= self._max_size:
            # Evict oldest
            oldest_key = min(self._cache, key=lambda k: self._cache[k][1])
            del self._cache[oldest_key]
        self._cache[key] = (intent, time.time())

    @property
    def stats(self) -> str:
        total = self._hits + self._misses
        rate = (self._hits / total * 100) if total > 0 else 0
        return f"Cache: {self._hits}/{total} hits ({rate:.0f}%)"


# ─── Intent Engine ───────────────────────────────────────────────────────────


class IntentEngine:
    """
    LLM-native intent classification — zero keywords, zero regex.

    Usage:
        engine = IntentEngine()
        intent = engine.classify("open instagram on my phone")
        # → {"action": "device_control", "sub_action": "open_app",
        #    "params": {"app": "instagram"}, "device": "phone",
        #    "tier": "auto", "urgency": "medium"}
    """

    def __init__(self):
        self._cache = IntentCache()
        self._config = self._load_config()
        self._ollama_url = self._config.get("ollama_url", "http://localhost:11434")
        self._model = self._config.get("brain_model", "batiai/gemma4-e4b:q4")
        self._call_count = 0
        self._avg_latency = 0.0

    def _load_config(self) -> dict:
        try:
            with open(ARIA_DIR / "config.yaml") as f:
                return yaml.safe_load(f) or {}
        except Exception:
            return {}

    def classify(self, message: str, context: dict = None) -> dict:
        """
        Classify a user message into a structured intent.

        Args:
            message: Raw user input text
            context: Optional context (active app, recent actions, etc.)

        Returns:
            Dict with: action, sub_action, params, device, tier, urgency, reasoning
        """
        if not message or not message.strip():
            return self._default_intent("empty_input")

        # Normalize for cache lookup
        cache_key = message.strip().lower()[:200]

        # Check cache first
        cached = self._cache.get(cache_key)
        if cached:
            log.debug(f"[Intent] Cache hit: {cached['action']}")
            return cached

        # Call LLM for classification
        start = time.time()
        intent = self._llm_classify(message, context)
        latency = time.time() - start

        # Update stats
        self._call_count += 1
        self._avg_latency = (
            self._avg_latency * (self._call_count - 1) + latency
        ) / self._call_count

        # Cache the result (only cache if classification succeeded)
        if intent.get("action") != "unknown":
            self._cache.put(cache_key, intent)

        log.info(
            f"[Intent] {intent['action']}/{intent.get('sub_action', '?')} "
            f"→ {intent['device']} [tier:{intent['tier']}] ({latency:.1f}s)"
        )

        return intent

    def _llm_classify(self, message: str, context: dict = None) -> dict:
        """Send message to Gemma 4 for intent classification."""
        prompt = _CLASSIFY_PROMPT.format(
            current_time=time.strftime("%I:%M %p, %A %B %d %Y"),
            message=message,
        )

        # Add context if available
        if context:
            prompt += (
                f"\n\nAdditional context: {json.dumps(context, default=str)[:500]}"
            )

        try:
            # Route through ``core/ollama_client.ollama.chat`` so we share
            # ``num_ctx`` / ``num_gpu`` / ``keep_alive`` with every other
            # caller. Different option sets cause Ollama to kill and re-spawn
            # the runner subprocess (~17 s cold start each time), which was
            # the root cause of the VRAM sawtooth and the unpredictable brain
            # latency.
            from core.ollama_client import ollama as _ollama

            content = _ollama.chat(
                "",
                messages=[
                    {
                        "role": "system",
                        "content": "/no_think\nYou are a precise intent classifier. Output ONLY valid JSON. No markdown, no explanation, just the JSON object.",
                    },
                    {"role": "user", "content": prompt},
                ],
                max_tokens=300,
                temperature=0.1,
                json_mode=True,
                timeout=15,
            )
            if not content:
                return self._default_intent("empty_response")

            # Parse JSON response
            intent = json.loads(content)

            # Validate required fields
            required = ["action", "device", "tier"]
            for field in required:
                if field not in intent:
                    intent[field] = "unknown"

            # Normalize
            intent.setdefault("sub_action", "")
            intent.setdefault("params", {})
            intent.setdefault("urgency", "medium")
            intent.setdefault("reasoning", "")
            intent["tier"] = intent["tier"].replace("-", "_")

            return intent

        except json.JSONDecodeError as e:
            log.warning(f"[Intent] JSON parse failed: {e}, content: {content[:200]}")
            return self._fallback_classify(message)
        except Exception as e:
            log.error(f"[Intent] LLM call failed: {e}")
            return self._fallback_classify(message)

    def _fallback_classify(self, message: str) -> dict:
        """
        Emergency fallback when LLM is unavailable.
        Uses minimal heuristics — NOT keyword matching.
        Just enough to keep ARIA functional.
        """
        msg = message.lower().strip()

        # Only the most basic categorization to prevent total failure
        if len(msg) < 5 or msg in ("hi", "hey", "hello", "yo", "sup"):
            return self._default_intent("conversation", sub="greeting")

        if "?" in msg:
            return self._default_intent("information", sub="question")

        return self._default_intent("unknown", sub="needs_llm")

    def _default_intent(self, action: str, sub: str = "") -> dict:
        return {
            "action": action,
            "sub_action": sub,
            "params": {},
            "device": "pc",
            "tier": "auto",
            "urgency": "medium",
            "reasoning": "default classification",
        }

    def resolve_device(self, intent: dict) -> str:
        """
        Resolve the target device from an intent.
        Replaces the old _PHONE_WORDS / _PC_WORDS keyword matching.
        """
        return intent.get("device", "pc")

    def get_stats(self) -> str:
        return (
            f"🎯 Intent Engine Stats:\n"
            f"  Calls: {self._call_count}\n"
            f"  Avg latency: {self._avg_latency:.2f}s\n"
            f"  {self._cache.stats}"
        )


# ─── Convenience ─────────────────────────────────────────────────────────────

_engine = None


def get_engine() -> IntentEngine:
    """Get or create the global IntentEngine singleton."""
    global _engine
    if _engine is None:
        _engine = IntentEngine()
    return _engine


# ─── CLI Test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    engine = IntentEngine()

    test_inputs = [
        "open instagram on my phone",
        "what time is it",
        "change the voice to something deeper",
        "commit my changes and push to github",
        "hey jarvis turn off the lights",
        "send an email to my professor about the assignment deadline",
        "how much RAM am I using",
        "play some chill music",
        "remind me to take a break in 30 minutes",
        "download the latest research paper on transformers",
    ]

    if len(sys.argv) > 1:
        test_inputs = [" ".join(sys.argv[1:])]

    for inp in test_inputs:
        print(f"\n{'─' * 60}")
        print(f'Input: "{inp}"')
        result = engine.classify(inp)
        print(f"  Action:    {result['action']}/{result.get('sub_action', '')}")
        print(f"  Device:    {result['device']}")
        print(f"  Tier:      {result['tier']}")
        print(f"  Urgency:   {result.get('urgency', '?')}")
        print(f"  Params:    {result.get('params', {})}")
        print(f"  Reasoning: {result.get('reasoning', '')}")

    print(f"\n{engine.get_stats()}")
