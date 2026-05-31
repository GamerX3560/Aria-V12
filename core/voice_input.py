"""
ARIA v8.1 — Voice Input Pipeline
Dynamic microphone detection → audio capture → Gemma 4 E4B multimodal API.

Features:
- Auto-detect available microphones (PulseAudio/PipeWire)
- Fall back to any available input if default is missing
- Stream audio to Gemma 4 E4B for direct voice-to-action routing
- Supports WAV capture via arecord/pw-record
- Error reporting if no mic is found

Extracted pattern from Claude Code: services/voiceStreamSTT.ts
"""

import os
import json
import base64
import subprocess
import tempfile
import logging
import time
import urllib.request
import urllib.error
from pathlib import Path
from typing import Optional, List

log = logging.getLogger("ARIA.voice_input")

ARIA_DIR = Path.home() / "aria"


class MicrophoneInfo:
    """Represents a detected microphone device."""

    def __init__(
        self, name: str, description: str, source_name: str, is_default: bool = False
    ):
        self.name = name
        self.description = description
        self.source_name = source_name
        self.is_default = is_default

    def __repr__(self):
        default_tag = " [DEFAULT]" if self.is_default else ""
        return f"🎤 {self.description}{default_tag} ({self.source_name})"


class VoiceInputEngine:
    """
    Dynamic voice input engine for ARIA v8.1.

    Auto-detects microphones via PulseAudio/PipeWire,
    captures audio, and sends it to Gemma 4 E4B for
    direct speech-to-action routing.
    """

    def __init__(self, ollama_url: str = None, model: str = None):
        # Use centralized config — no more hardcoded ports
        from core.config import get_ollama_url, get_model

        self._ollama_url = ollama_url or get_ollama_url()
        self._model = model or get_model()

        self._recording = False
        self._record_thread = None
        self._cached_mics: Optional[List[MicrophoneInfo]] = None
        self._selected_mic: Optional[MicrophoneInfo] = None

    # ─── Microphone Detection (Dynamic, Not Hardcoded) ────

    def detect_microphones(self) -> List[MicrophoneInfo]:
        """
        Auto-detect all available microphone sources via PulseAudio/PipeWire.
        Returns a list of MicrophoneInfo objects.
        """
        mics = []

        # Try PipeWire first (pw-cli), then PulseAudio (pactl)
        mics = self._detect_via_pactl()
        if not mics:
            mics = self._detect_via_arecord()

        self._cached_mics = mics
        return mics

    def _detect_via_pactl(self) -> List[MicrophoneInfo]:
        """Detect mics via pactl (works with both PulseAudio and PipeWire)."""
        mics = []
        try:
            # Get default source
            default_src = ""
            try:
                result = subprocess.run(
                    ["pactl", "get-default-source"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if result.returncode == 0:
                    default_src = result.stdout.strip()
            except Exception:
                pass

            # List all sources
            result = subprocess.run(
                ["pactl", "list", "sources", "short"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode != 0:
                return []

            for line in result.stdout.strip().split("\n"):
                if not line.strip():
                    continue
                parts = line.split("\t")
                if len(parts) >= 2:
                    source_name = parts[1]
                    # Skip monitor sources (they capture output, not input)
                    if ".monitor" in source_name:
                        continue
                    is_default = source_name == default_src
                    # Get description
                    desc = self._get_source_description(source_name) or source_name
                    mics.append(
                        MicrophoneInfo(
                            name=source_name.split(".")[-1],
                            description=desc,
                            source_name=source_name,
                            is_default=is_default,
                        )
                    )
        except FileNotFoundError:
            log.debug("pactl not found, trying arecord")
        except Exception as e:
            log.warning(f"pactl detection error: {e}")

        return mics

    def _get_source_description(self, source_name: str) -> str:
        """Get human-readable description for a source."""
        try:
            result = subprocess.run(
                ["pactl", "list", "sources"], capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                lines = result.stdout.split("\n")
                found = False
                for line in lines:
                    if f"Name: {source_name}" in line:
                        found = True
                    elif found and "Description:" in line:
                        return line.split("Description:", 1)[1].strip()
                    elif found and line.strip().startswith("Source #"):
                        break
        except Exception:
            pass
        return source_name

    def _detect_via_arecord(self) -> List[MicrophoneInfo]:
        """Fallback: detect mics via ALSA arecord."""
        mics = []
        try:
            result = subprocess.run(
                ["arecord", "-l"], capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                import re

                for match in re.finditer(
                    r"card (\d+):.*\[(.+?)\].*device (\d+):.*\[(.+?)\]", result.stdout
                ):
                    card, card_name, device, dev_name = match.groups()
                    source = f"hw:{card},{device}"
                    mics.append(
                        MicrophoneInfo(
                            name=dev_name,
                            description=f"{card_name} - {dev_name}",
                            source_name=source,
                            is_default=(len(mics) == 0),
                        )
                    )
        except FileNotFoundError:
            log.warning("Neither pactl nor arecord available")
        except Exception as e:
            log.warning(f"arecord detection error: {e}")

        return mics

    def get_active_mic(self) -> Optional[MicrophoneInfo]:
        """Get the currently selected microphone, auto-detecting if needed."""
        if self._selected_mic:
            return self._selected_mic

        mics = self.detect_microphones()
        if not mics:
            return None

        # Prefer default mic, otherwise use first available
        for mic in mics:
            if mic.is_default:
                self._selected_mic = mic
                return mic

        self._selected_mic = mics[0]
        return self._selected_mic

    def set_mic(self, source_name: str) -> bool:
        """Manually select a microphone by source name."""
        mics = self._cached_mics or self.detect_microphones()
        for mic in mics:
            if mic.source_name == source_name or mic.name == source_name:
                self._selected_mic = mic
                log.info(f"Microphone set to: {mic}")
                return True
        log.warning(f"Microphone not found: {source_name}")
        return False

    def list_mics_formatted(self) -> str:
        """Get a formatted string listing all detected microphones."""
        mics = self.detect_microphones()
        if not mics:
            return "❌ No microphones detected. Check your audio setup."
        lines = ["🎤 Detected Microphones:"]
        for i, mic in enumerate(mics):
            marker = " ← ACTIVE" if mic == self._selected_mic else ""
            default = " [DEFAULT]" if mic.is_default else ""
            lines.append(f"  {i + 1}. {mic.description}{default}{marker}")
            lines.append(f"     Source: {mic.source_name}")
        return "\n".join(lines)

    # ─── Audio Capture ─────────────────────────────────────

    def capture_audio(
        self, duration: float = 5.0, sample_rate: int = 16000
    ) -> Optional[str]:
        """
        Capture audio from the selected microphone.

        Args:
            duration: Recording duration in seconds.
            sample_rate: Audio sample rate (16kHz default for speech).

        Returns:
            Path to the recorded WAV file, or None on failure.
        """
        mic = self.get_active_mic()
        if mic is None:
            log.error("No microphone available for capture")
            return None

        output_path = tempfile.mktemp(suffix=".wav", dir=str(ARIA_DIR / "memory"))

        try:
            # Try PipeWire pw-record first
            if self._has_command("pw-record"):
                cmd = [
                    "pw-record",
                    "--target",
                    mic.source_name,
                    "--rate",
                    str(sample_rate),
                    "--channels",
                    "1",
                    "--format",
                    "s16",
                    output_path,
                ]
            # Fallback to parecord
            elif self._has_command("parecord"):
                cmd = [
                    "parecord",
                    "--device",
                    mic.source_name,
                    "--rate",
                    str(sample_rate),
                    "--channels",
                    "1",
                    "--format",
                    "s16le",
                    "--file-format",
                    "wav",
                    output_path,
                ]
            # Last resort: arecord
            elif self._has_command("arecord"):
                cmd = [
                    "arecord",
                    "-D",
                    mic.source_name,
                    "-r",
                    str(sample_rate),
                    "-c",
                    "1",
                    "-f",
                    "S16_LE",
                    "-d",
                    str(int(duration)),
                    output_path,
                ]
            else:
                log.error(
                    "No audio recording tool found (need pw-record, parecord, or arecord)"
                )
                return None

            import signal

            log.info(f"Recording {duration}s from {mic.description}...")
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
            )

            # For tools that don't support -d (duration), stop after timeout
            if "arecord" not in cmd[0]:
                time.sleep(duration)
                # SIGINT (Ctrl+C) causes pw-record to finalize WAV header properly
                # SIGTERM leaves a truncated/corrupt file
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            else:
                proc.wait(timeout=duration + 5)

            # Verify the file has enough data
            # Expected: sample_rate * 2 bytes * duration = minimum acceptable
            min_size = int(sample_rate * 2 * duration * 0.5)  # At least 50% of expected
            if os.path.exists(output_path) and os.path.getsize(output_path) > min_size:
                log.info(
                    f"Audio captured: {output_path} ({os.path.getsize(output_path)} bytes)"
                )
                return output_path
            else:
                actual = (
                    os.path.getsize(output_path) if os.path.exists(output_path) else 0
                )
                log.error(f"Audio too small: {actual} bytes (expected >{min_size})")
                return None

        except subprocess.TimeoutExpired:
            proc.kill()
            if os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
                return output_path
            return None
        except Exception as e:
            log.error(f"Audio capture error: {e}")
            return None

    # ─── Voice-to-Action via Gemma 4 ───────────────────────

    def voice_to_action(self, duration: float = 5.0) -> str:
        """
        Full pipeline: Mic → Capture → Gemma 4 E4B → Action routing.

        Captures audio, sends it to Gemma 4's multimodal API,
        and returns the model's interpretation/command.
        """
        mic = self.get_active_mic()
        if mic is None:
            return "❌ No microphone detected. Please connect a microphone."

        audio_path = self.capture_audio(duration=duration)
        if audio_path is None:
            return "❌ Failed to capture audio. Check microphone connection."

        return self.process_audio(audio_path)

    def process_audio(self, audio_path: str, prompt: str = None) -> str:
        """
        Send an audio file to Gemma 4 E4B for transcription and action routing.

        Args:
            audio_path: Path to .wav file.
            prompt: Custom system prompt for the model.
        """
        try:
            with open(audio_path, "rb") as f:
                audio_b64 = base64.b64encode(f.read()).decode("utf-8")
        except Exception as e:
            return f"❌ Cannot read audio file: {e}"

        if prompt is None:
            prompt = (
                "Transcribe this audio. If it contains a command or question, "
                "extract the user's intent. Respond with the transcription "
                "followed by the detected intent in JSON format: "
                '{"text": "...", "intent": "...", "action": "..."}'
            )

        # Gemma 4 E4B accepts audio via the images field in Ollama
        # (Ollama treats multimodal inputs uniformly)
        payload = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [audio_b64],
                }
            ],
            "stream": False,
            "options": {
                "num_predict": 256,
                "temperature": 0.2,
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
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read().decode())

            content = result.get("message", {}).get("content", "")
            if content:
                return f"🎤 Voice Input (Gemma 4):\n{content}"
            return "🎤 Gemma 4 returned no transcription."

        except (urllib.error.URLError, ConnectionRefusedError):
            log.warning("Ollama unreachable for audio, trying whisper fallback")
            return self._fallback_whisper(audio_path)
        except Exception as e:
            log.error(f"Audio API error: {e}")
            return self._fallback_whisper(audio_path)
        finally:
            # Clean up temp audio file
            try:
                os.remove(audio_path)
            except Exception:
                pass

    def _fallback_whisper(self, audio_path: str) -> str:
        """Fallback: use local whisper for transcription."""
        try:
            result = subprocess.run(
                [
                    "python3",
                    "-c",
                    f"""
import whisper
model = whisper.load_model("tiny")
result = model.transcribe("{audio_path}")
print(result["text"])
""",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0 and result.stdout.strip():
                return f"🎤 Voice (Whisper fallback): {result.stdout.strip()}"
        except Exception as e:
            log.error(f"Whisper fallback error: {e}")

        return "❌ Could not process audio (Gemma 4 and Whisper both unavailable)."

    # ─── Utility ───────────────────────────────────────────

    @staticmethod
    def _has_command(cmd: str) -> bool:
        """Check if a command exists on the system."""
        try:
            subprocess.run(["which", cmd], capture_output=True, timeout=3)
            return True
        except Exception:
            return False
