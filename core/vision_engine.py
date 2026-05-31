"""
ARIA v8.1 — Multimodal Vision Pipeline
Feeds screenshots directly to Gemma 4 E4B's multimodal API
instead of the old OCR→text path. Falls back to OCR if Ollama
is unreachable.

Extracted pattern from Claude Code: computer-use-mcp/toolCalls.ts
"""

import os
import base64
import json
import subprocess
import logging
import urllib.request
import urllib.error
from pathlib import Path
from typing import Optional

log = logging.getLogger("ARIA.vision")

ARIA_DIR = Path.home() / "aria"
SCREENSHOTS_DIR = ARIA_DIR / "memory" / "screenshots"


class VisionEngine:
    """
    Multimodal vision engine for ARIA v8.1.

    Primary mode:  Screenshot → base64 → Gemma 4 E4B multimodal API
    Fallback mode: Screenshot → OCR text extraction (tesseract/easyocr)
    Quick mode:    Window title + clipboard (no screenshot, for fast-path)
    """

    def __init__(self, ollama_url: str = None, model: str = None):
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        self._ocr_reader = None

        # Use centralized config — no more hardcoded ports
        from core.config import get_ollama_url, get_model

        self._ollama_url = ollama_url or get_ollama_url()
        self._model = model or get_model()

        # Vision token budget (Gemma 4 supports 70-1120 visual tokens)
        self._quick_tokens = 280  # fast passive monitoring
        self._detail_tokens = 1120  # full UI reading

    # ─── Primary: Gemma 4 Multimodal Vision ──────────────

    def see_screen_multimodal(self, detail: bool = False, prompt: str = None) -> str:
        """
        Capture screenshot and send directly to Gemma 4 E4B as a
        multimodal image+text prompt. Returns the model's description.

        Args:
            detail: If True, use high-res token budget (1120 tokens).
            prompt: Custom prompt for what to look for.
        """
        screenshot_path = self.capture_screenshot()
        if not screenshot_path:
            return "❌ Unable to capture screen."

        return self.analyze_image(screenshot_path, prompt=prompt, detail=detail)

    def analyze_image(
        self, image_path: str, prompt: str = None, detail: bool = False
    ) -> str:
        """
        Send any image to Gemma 4 E4B for multimodal analysis.

        Args:
            image_path: Path to the image file.
            prompt: What to analyze (default: describe what you see).
            detail: Use high-res vision mode.
        """
        try:
            with open(image_path, "rb") as f:
                image_b64 = base64.b64encode(f.read()).decode("utf-8")
        except Exception as e:
            log.error(f"Failed to read image: {e}")
            return f"❌ Cannot read image: {e}"

        if prompt is None:
            prompt = (
                "Describe what you see on screen. If there are UI elements, "
                "list them with their approximate positions. If there's text, "
                "read it. Be concise."
            )

        # Ollama multimodal API (uses 'images' field with base64)
        payload = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [image_b64],
                }
            ],
            "stream": False,
            "options": {
                "num_predict": 512,
                "temperature": 0.3,
            },
        }

        try:
            url = f"{self._ollama_url}/api/chat"
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode())

            content = result.get("message", {}).get("content", "")
            if content:
                return f"👁️ Vision (Gemma 4):\n{content}"
            return "👁️ Gemma 4 returned no description."

        except (urllib.error.URLError, ConnectionRefusedError) as e:
            log.warning(f"Ollama unreachable for vision, falling back to OCR: {e}")
            return self._fallback_ocr(image_path)
        except Exception as e:
            log.error(f"Vision API error: {e}")
            return self._fallback_ocr(image_path)

    def get_bounding_boxes(self, image_path: str, element_desc: str) -> str:
        """
        Ask Gemma 4 to output bounding box coordinates for a UI element.
        Gemma 4 E4B is trained for GUI pointing — it can return coordinates.

        Args:
            element_desc: e.g. "the search bar", "the submit button"
        """
        prompt = (
            f"Find the UI element: '{element_desc}'. "
            f"Output its bounding box as [x1, y1, x2, y2] in pixel coordinates. "
            f"If not found, say NOT_FOUND."
        )
        return self.analyze_image(image_path, prompt=prompt, detail=True)

    # ─── Quick Mode: Text-Based Awareness (No Screenshot) ─

    def get_active_window(self) -> str:
        """Get the currently focused window title and app name."""
        try:
            result = subprocess.run(
                ["hyprctl", "activewindow", "-j"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if result.returncode == 0:
                data = json.loads(result.stdout)
                title = data.get("title", "Unknown")
                app = data.get("class", "Unknown")
                return f"🪟 Active Window: [{app}] {title}"
        except Exception:
            pass
        return "🪟 Active Window: (unable to detect)"

    def get_clipboard_text(self) -> str:
        """Read current clipboard content (text only)."""
        try:
            result = subprocess.run(
                ["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=3
            )
            if result.returncode == 0 and result.stdout.strip():
                text = result.stdout.strip()[:500]
                return f"📋 Clipboard: {text}"
        except Exception:
            pass
        return "📋 Clipboard: (empty or non-text)"

    def get_screen_text_context(self) -> str:
        """
        Get a quick text-based summary of what's visible on screen.
        Uses window title + clipboard — no screenshots required.
        """
        parts = [self.get_active_window(), self.get_clipboard_text()]
        notif = self._get_latest_notification()
        if notif:
            parts.append(f"🔔 Notification: {notif}")
        return "\n".join(parts)

    # ─── Screenshot Capture ────────────────────────────────

    def capture_screenshot(self, region: str = None) -> Optional[str]:
        """
        Capture a screenshot of the full screen or a selected region.
        Returns path to the saved screenshot, or None on failure.
        """
        timestamp = subprocess.run(
            ["date", "+%Y%m%d_%H%M%S"], capture_output=True, text=True
        ).stdout.strip()
        output_path = str(SCREENSHOTS_DIR / f"screen_{timestamp}.png")

        try:
            uid = os.getuid()
            env = {
                **os.environ,
                "WAYLAND_DISPLAY": "wayland-1",
                "XDG_RUNTIME_DIR": f"/run/user/{uid}",
            }
            hypr_dir = f"/run/user/{uid}/hypr"
            if os.path.exists(hypr_dir):
                instances = os.listdir(hypr_dir)
                if instances:
                    env["HYPRLAND_INSTANCE_SIGNATURE"] = instances[0]

            cmd = ["grim"]
            if region:
                cmd.extend(["-g", region])
            cmd.append(output_path)

            result = subprocess.run(cmd, capture_output=True, timeout=5, env=env)
            if result.returncode == 0:
                log.info(f"Screenshot saved: {output_path}")
                return output_path
            else:
                log.error(f"grim error: {result.stderr.decode()[:200]}")
        except Exception as e:
            log.error(f"Screenshot error: {e}")
        return None

    # ─── Fallback OCR ──────────────────────────────────────

    def _fallback_ocr(self, image_path: str) -> str:
        """Fallback: extract text from image using OCR."""
        text = self.extract_text_from_image(image_path)
        if text:
            lines = text.strip().split("\n")[:30]
            return (
                f"👁️ Screen Content (OCR fallback, {len(lines)} blocks):\n"
                + "\n".join(lines)
            )
        return "👁️ Screen appears to have no readable text."

    def extract_text_from_image(self, image_path: str) -> str:
        """Extract text from an image using OCR."""
        try:
            if self._ocr_reader is None:
                try:
                    import easyocr

                    self._ocr_reader = easyocr.Reader(["en"], gpu=True)
                except ImportError:
                    log.warning("easyocr not available, using tesseract")
                    self._ocr_reader = "tesseract"

            if self._ocr_reader == "tesseract":
                result = subprocess.run(
                    ["tesseract", image_path, "-", "--oem", "1"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if result.returncode == 0:
                    return result.stdout.strip()
            else:
                results = self._ocr_reader.readtext(image_path)
                texts = [r[1] for r in results if r[2] > 0.3]
                return "\n".join(texts)
        except Exception as e:
            log.error(f"OCR error: {e}")
        return ""

    # ─── Legacy compatibility ──────────────────────────────

    def see_screen(self) -> str:
        """Full screen understanding — now uses Gemma 4 multimodal."""
        return self.see_screen_multimodal(detail=False)

    # ─── Helper Methods ────────────────────────────────────

    @staticmethod
    def _get_latest_notification() -> Optional[str]:
        """Get the latest desktop notification (if available)."""
        try:
            result = subprocess.run(
                ["dunstctl", "history"], capture_output=True, text=True, timeout=3
            )
            if result.returncode == 0 and result.stdout.strip():
                data = json.loads(result.stdout)
                if data.get("data") and data["data"][0]:
                    latest = data["data"][0][0]
                    summary = latest.get("summary", {}).get("data", "")
                    body = latest.get("body", {}).get("data", "")
                    if summary:
                        return f"{summary}: {body}"[:200]
        except Exception:
            pass

        try:
            result = subprocess.run(
                ["swaync-client", "--get-latest"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()[:200]
        except Exception:
            pass

        return None
