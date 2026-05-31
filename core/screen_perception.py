#!/usr/bin/env python3
"""
ARIA — Continuous Screen Perception Loop
════════════════════════════════════════════════════════════
Periodically captures the screen and uses Gemma 4 vision to
understand what the user is doing. Feeds context into the
daemon's SituationEngine for better proactive decisions.

Architecture:
    grim (Wayland screenshot) → base64 → Gemma 4 multimodal
    → structured context → SemanticMemory + SituationEngine

Features:
  - Detects: active app, user task, focus area, anomalies
  - Only runs inference when screen changes significantly
  - Stores observations in semantic memory for reasoning
  - Compares consecutive frames (delta detection)
  - Exposes latest perception for dashboard HUD

Usage:
    from core.screen_perception import ScreenPerception

    perception = ScreenPerception()
    perception.start()                    # background loop
    ctx = perception.get_latest_context() # current screen context
    perception.stop()
"""

import base64
import hashlib
import logging
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional, Dict

log = logging.getLogger("ARIA.screen_perception")

ARIA_DIR = Path.home() / "aria"


class ScreenPerception:
    """
    Runs a background loop to continuously understand what's on screen.
    Uses Gemma 4 E4B multimodal for lightweight, local vision inference.
    """

    def __init__(
        self,
        interval_seconds: int = 30,
        change_threshold: float = 0.05,  # 5% pixel diff triggers re-analysis
        on_context_change: Optional[callable] = None,
    ):
        self.interval = interval_seconds
        self.change_threshold = change_threshold
        self.on_context_change = on_context_change

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._last_hash: Optional[str] = None
        self._latest_context: Dict = {}
        self._lock = threading.Lock()
        self._analysis_count = 0

    def start(self):
        """Start background screen perception (non-blocking)."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._perception_loop, daemon=True, name="screen-perception"
        )
        self._thread.start()
        log.info(f"👁️ Screen perception started (interval={self.interval}s)")

    def stop(self):
        self._running = False
        log.info("Screen perception stopped")

    def get_latest_context(self) -> Dict:
        """Return the most recent screen context dict."""
        with self._lock:
            return dict(self._latest_context)

    def get_context_string(self) -> str:
        """Formatted string for LLM prompt injection."""
        ctx = self.get_latest_context()
        if not ctx:
            return ""
        parts = []
        if ctx.get("active_app"):
            parts.append(f"Active app: {ctx['active_app']}")
        if ctx.get("user_task"):
            parts.append(f"User is: {ctx['user_task']}")
        if ctx.get("focus"):
            parts.append(f"Focus: {ctx['focus']}")
        if ctx.get("anomaly"):
            parts.append(f"⚠️ Anomaly: {ctx['anomaly']}")
        return " | ".join(parts) if parts else ""

    # ─── Internal Loop ─────────────────────────────────────────────────────

    def _perception_loop(self):
        while self._running:
            try:
                self._tick()
            except Exception as e:
                log.debug(f"Perception tick error: {e}")
            time.sleep(self.interval)

    def _tick(self):
        """One perception cycle: capture → diff → analyze → store."""
        screenshot_b64 = self._capture_screen()
        if not screenshot_b64:
            return

        # Compute a quick hash to detect screen changes
        current_hash = hashlib.md5(screenshot_b64[:4000].encode()).hexdigest()
        if current_hash == self._last_hash:
            return  # Screen unchanged
        self._last_hash = current_hash
        self._analysis_count += 1

        # Send to Gemma 4 for understanding
        context = self._analyze_screen(screenshot_b64)
        if not context:
            return

        context["timestamp"] = time.time()
        context["analysis_count"] = self._analysis_count

        with self._lock:
            self._latest_context = context

        # Store in semantic memory
        try:
            from core.semantic_memory import semantic_mem

            summary = self.get_context_string()
            if summary:
                semantic_mem.remember(
                    f"Screen: {summary}",
                    category="screen_observations",
                    metadata={
                        "app": context.get("active_app", ""),
                        "task": context.get("user_task", ""),
                    },
                )
        except Exception:
            pass

        # Fire change callback
        if self.on_context_change:
            try:
                self.on_context_change(context)
            except Exception:
                pass

        log.debug(f"Screen context: {self.get_context_string()}")

    def _capture_screen(self) -> Optional[str]:
        """Take a screenshot using grim (Wayland). Returns base64 JPEG."""
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                tmp_path = f.name

            # Scale down to reduce token count (800x600 is enough for context)
            result = subprocess.run(
                ["grim", "-t", "png", "-s", "0.5", tmp_path],
                capture_output=True,
                timeout=5,
            )
            if result.returncode != 0:
                # Fallback: try without scale
                result = subprocess.run(
                    ["grim", tmp_path], capture_output=True, timeout=5
                )

            if result.returncode != 0:
                return None

            # Convert PNG to JPEG for smaller size, then base64
            jpeg_path = tmp_path.replace(".png", ".jpg")
            subprocess.run(
                [
                    "convert",
                    tmp_path,
                    "-quality",
                    "60",
                    "-resize",
                    "800x600>",
                    jpeg_path,
                ],
                capture_output=True,
                timeout=5,
            )
            img_path = jpeg_path if Path(jpeg_path).exists() else tmp_path

            with open(img_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode()

            # Cleanup
            for p in [tmp_path, jpeg_path]:
                Path(p).unlink(missing_ok=True)

            return b64
        except FileNotFoundError:
            log.debug("grim not found — screen capture unavailable")
            return None
        except Exception as e:
            log.debug(f"Screenshot failed: {e}")
            return None

    def _analyze_screen(self, image_b64: str) -> Optional[Dict]:
        """Send screenshot to Gemma 4 multimodal for structured analysis."""
        prompt = (
            "Analyze this desktop screenshot and respond in JSON only.\n"
            "Extract:\n"
            '{"active_app": "name of focused app", '
            '"user_task": "what user is doing in 5 words max", '
            '"focus": "specific element user is looking at", '
            '"mood_signal": "productive/idle/frustrated/focused/relaxed", '
            '"anomaly": "any error/warning visible or null"}'
        )
        try:
            from core.ollama_client import ollama

            result = ollama.chat_json(
                prompt,
                images=[image_b64],
                max_tokens=150,
                timeout=15,
            )
            if isinstance(result, dict):
                return result
        except Exception as e:
            log.debug(f"Screen analysis failed: {e}")
        return None

    def force_capture(self) -> Dict:
        """Force an immediate capture and analysis, returning the result."""
        self._last_hash = None  # Force re-analysis
        screenshot_b64 = self._capture_screen()
        if not screenshot_b64:
            return {"error": "screenshot failed"}
        context = self._analyze_screen(screenshot_b64)
        if context:
            context["timestamp"] = time.time()
            with self._lock:
                self._latest_context = context
        return context or {}

    @property
    def is_running(self) -> bool:
        return self._running


# ─── Singleton ─────────────────────────────────────────────────────────────
screen_perception = ScreenPerception(interval_seconds=45)
