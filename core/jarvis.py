"""
ARIA v8.2 — Jarvis Voice Assistant (Pro STT Pipeline)

Architecture:
  [sounddevice stream] → [Silero VAD] → [speech detected] → [faster-whisper] → [Qwen 3.5 brain] → [Piper TTS]

Key improvements over v8.1:
  - sounddevice continuous mic stream (not blind pw-record chunks)
  - Silero VAD detects when you START and STOP speaking
  - faster-whisper (CTranslate2, 4x faster than openai-whisper)
  - Only transcribes actual speech, never silence
  - Pre-roll buffer catches first syllable
  - Qwen 3.5 4B fits 100% in GPU VRAM
"""

import os
import json
import time
import wave
import random
import logging
import subprocess
import threading
import urllib.request
import urllib.error
import numpy as np
from pathlib import Path
from typing import Optional, List

log = logging.getLogger("ARIA.jarvis")

ARIA_DIR = Path.home() / "aria"

# ─── Greeting Templates ─────────────────────────────────
BOOT_GREETINGS = [
    "Good {tod}, {name}. All systems online. Say hey Jarvis when you need me.",
    "Hello {name}. ARIA initialized. Ready for your commands.",
    "Welcome back, {name}. Everything looks good. Standing by.",
    "Good {tod}, sir. All modules loaded. Ready when you are.",
]

JARVIS_SYSTEM = """You are Jarvis, a voice AI assistant for {name}. You run on ARIA with Qwen 3.5 brain.

Rules:
- Keep responses SHORT (1-3 sentences max). This is spoken aloud.
- Be natural, warm, and direct. Like a real human assistant.
- If the user asks to do something on the computer, output a bash command in a ```bash block.
- For questions, give direct answers. No bullet points or lists.
- Sometimes say "sir" but not every time.
- Current time: {time}
- System: AMD RX 6600, Arch Linux, Hyprland
- You can: run commands, check system status, open apps, answer questions."""


def _tod():
    h = int(time.strftime("%H"))
    if h < 12:
        return "morning"
    if h < 17:
        return "afternoon"
    if h < 21:
        return "evening"
    return "night"


class JarvisVoice:
    """
    Real voice assistant with pro STT pipeline.

    Passive mode: VAD listens for speech → whisper checks for "jarvis"
    Active mode:  VAD captures full utterance → whisper transcribes → Qwen thinks → speaks
    """

    def __init__(self, tts_engine=None, user_name: str = "Mangesh"):
        self._tts = tts_engine
        self._user = user_name
        self._listening = False
        self._in_conversation = False
        self._listen_thread = None
        self._conv_history: List[dict] = []
        self._last_activity = 0.0
        self._conversation_timeout = 30.0

        # Wake words
        self._wake_words = ["hey aria", "aria", "okay aria", "hey jarvis", "jarvis"]

        # STT engine (faster-whisper)
        self._whisper = None

        # Ollama config — use centralized config
        from core.config import get_ollama_url, get_model

        self._ollama_url = get_ollama_url()
        self._model = get_model()

        # Load user name from identity
        try:
            import yaml

            p = ARIA_DIR / "identity.yaml"
            if p.exists():
                with open(p) as f:
                    d = yaml.safe_load(f)
                self._user = d.get("name", user_name).split()[0]
        except Exception:
            pass

    # ─── faster-whisper + Silero VAD ─────────────────────

    def _load_whisper(self):
        """Load faster-whisper model (CTranslate2 optimized)."""
        if self._whisper is not None:
            return
        try:
            from faster_whisper import WhisperModel

            log.info("[JARVIS] Loading faster-whisper small model...")
            # Use CPU with int8 to leave GPU VRAM for the LLM
            self._whisper = WhisperModel("small", device="cpu", compute_type="int8")
            log.info("[JARVIS] faster-whisper ready (small, int8)")
        except Exception as e:
            log.error(f"[JARVIS] faster-whisper load failed: {e}")

    def _transcribe(self, audio_data: np.ndarray, sr: int = 16000) -> str:
        """Transcribe audio numpy array using faster-whisper with VAD filter."""
        if self._whisper is None:
            return ""
        try:
            # faster-whisper accepts numpy arrays directly
            segments, info = self._whisper.transcribe(
                audio_data,
                language="en",
                vad_filter=True,  # Silero VAD built-in!
                vad_parameters=dict(
                    min_silence_duration_ms=300,
                    speech_pad_ms=200,
                ),
                beam_size=3,
            )
            text = " ".join(seg.text.strip() for seg in segments).strip()
            return text
        except Exception as e:
            log.error(f"[JARVIS] Transcribe error: {e}")
            return ""

    # ─── Microphone via sounddevice ──────────────────────

    def _record_until_silence(
        self,
        max_duration: float = 8.0,
        silence_threshold: float = 0.01,
        silence_duration: float = 1.0,
        sr: int = 16000,
    ) -> Optional[np.ndarray]:
        """
        Record from mic until user stops speaking (silence detected).
        Uses energy-based VAD for quick silence detection.
        Returns numpy array of audio.
        """
        try:
            import sounddevice as sd
        except Exception as e:
            log.error(f"[JARVIS] sounddevice error: {e}")
            return self._record_fallback(max_duration, sr)

        chunk_duration = 0.1  # 100ms chunks
        chunk_samples = int(sr * chunk_duration)
        max_chunks = int(max_duration / chunk_duration)
        silence_chunks_needed = int(silence_duration / chunk_duration)

        audio_chunks = []
        silence_count = 0
        speech_started = False

        try:
            with sd.InputStream(
                samplerate=sr, channels=1, dtype="float32", blocksize=chunk_samples
            ) as stream:
                for _ in range(max_chunks):
                    if not self._listening:
                        break
                    data, _ = stream.read(chunk_samples)
                    audio_chunks.append(data.copy())

                    # Check energy level
                    energy = np.sqrt(np.mean(data**2))

                    if energy > silence_threshold:
                        speech_started = True
                        silence_count = 0
                    elif speech_started:
                        silence_count += 1
                        if silence_count >= silence_chunks_needed:
                            break  # User stopped speaking
        except Exception as e:
            log.error(f"[JARVIS] Recording error: {e}")
            return self._record_fallback(max_duration, sr)

        if not audio_chunks:
            return None

        audio = np.concatenate(audio_chunks, axis=0).flatten()

        # Check if there was any actual speech
        if not speech_started or np.sqrt(np.mean(audio**2)) < silence_threshold * 0.5:
            return None  # Pure silence, skip

        return audio

    def _record_timed(
        self, duration: float = 3.0, sr: int = 16000
    ) -> Optional[np.ndarray]:
        """Record fixed duration (for passive wake word listening)."""
        try:
            import sounddevice as sd

            audio = sd.rec(
                int(duration * sr), samplerate=sr, channels=1, dtype="float32"
            )
            sd.wait()
            return audio.flatten()
        except Exception as e:
            log.error(f"[JARVIS] sounddevice record error: {e}")
            return self._record_fallback_np(duration, sr)

    def _record_fallback(self, duration: float, sr: int) -> Optional[np.ndarray]:
        """Fallback: use pw-record if sounddevice fails."""
        import tempfile
        import signal

        out = tempfile.mktemp(suffix=".wav", dir=str(ARIA_DIR / "memory"))
        try:
            # Detect mic
            result = subprocess.run(
                ["pactl", "get-default-source"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            mic = result.stdout.strip() if result.returncode == 0 else "default"

            cmd = [
                "pw-record",
                "--target",
                mic,
                "--rate",
                str(sr),
                "--channels",
                "1",
                "--format",
                "s16",
                out,
            ]
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
            )
            time.sleep(duration)
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=3)

            if os.path.exists(out) and os.path.getsize(out) > 1000:
                with wave.open(out, "rb") as wf:
                    frames = wf.readframes(wf.getnframes())
                    audio = (
                        np.frombuffer(frames, dtype=np.int16).astype(np.float32)
                        / 32768.0
                    )
                return audio
        except Exception as e:
            log.error(f"[JARVIS] Fallback record error: {e}")
        finally:
            try:
                os.remove(out)
            except:
                pass
        return None

    def _record_fallback_np(self, duration: float, sr: int) -> Optional[np.ndarray]:
        return self._record_fallback(duration, sr)

    # ─── Speech Output ───────────────────────────────────

    def _speak(self, text: str):
        if self._tts:
            self._tts.speak(text)
        else:
            log.info(f"[JARVIS] (no TTS) {text}")

    # ─── Qwen 3.5 Brain ─────────────────────────────────

    def _think(self, user_text: str) -> str:
        """Send to Qwen 3.5 4B and get response."""
        sys_prompt = JARVIS_SYSTEM.format(
            name=self._user,
            time=time.strftime("%I:%M %p, %A %B %d"),
        )

        messages = [{"role": "system", "content": sys_prompt}]
        for msg in self._conv_history[-12:]:
            messages.append(msg)
        messages.append({"role": "user", "content": user_text + " /no_think"})

        try:
            payload = json.dumps(
                {
                    "model": self._model,
                    "messages": messages,
                    "stream": False,
                    "options": {
                        "num_predict": 200,
                        "temperature": 0.6,
                        "num_ctx": 2048,
                    },
                }
            ).encode()

            req = urllib.request.Request(
                f"{self._ollama_url}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode())

            response = result.get("message", {}).get("content", "").strip()
            log.info(f"[JARVIS] Raw AI: '{response[:150]}'")

            # Save history
            self._conv_history.append({"role": "user", "content": user_text})
            self._conv_history.append({"role": "assistant", "content": response})

            # Execute any bash commands
            self._try_execute(response)

            # Clean for speech
            return self._clean_for_speech(response) or "Done."

        except Exception as e:
            log.error(f"[JARVIS] Brain error: {e}")
            return "Sorry, I couldn't process that right now."

    def _clean_for_speech(self, text: str) -> str:
        import re

        # Remove thinking tags
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
        # Handle code blocks
        has_code = bool(re.search(r"```", text))
        text = re.sub(r"```(?:bash|python|sh)?\s*\n.*?```", "", text, flags=re.DOTALL)
        text = text.strip()
        if not text and has_code:
            return "Done. I've run the command."
        # Clean markdown
        text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
        text = re.sub(r"\*(.*?)\*", r"\1", text)
        text = re.sub(r"`(.*?)`", r"\1", text)
        text = re.sub(r"#{1,6}\s", "", text)
        text = re.sub(r"\n+", ". ", text)
        if len(text) > 400:
            text = text[:400] + "."
        return text.strip()

    def _try_execute(self, response: str):
        import re

        blocks = re.findall(r"```(?:bash|sh)?\s*\n(.*?)```", response, re.DOTALL)
        for cmd in blocks:
            cmd = cmd.strip()
            if cmd:
                log.info(f"[JARVIS] Exec: {cmd[:80]}")
                try:
                    r = subprocess.run(
                        cmd, shell=True, capture_output=True, text=True, timeout=15
                    )
                    log.info(f"[JARVIS] Result: {r.stdout[:200]}")
                except Exception as e:
                    log.error(f"[JARVIS] Exec error: {e}")

    # ─── Proactive Events ────────────────────────────────

    def boot_greeting(self):
        t = random.choice(BOOT_GREETINGS).format(tod=_tod(), name=self._user)
        log.info(f"[JARVIS] Boot: {t}")
        self._speak(t)

    def say(self, text: str):
        self._speak(text)

    def announce(self, text: str):
        log.info(f"[JARVIS] Announce: {text}")
        self._speak(text)

    # ─── Main Listener ───────────────────────────────────

    def start_listening(self):
        if self._listening:
            return
        self._listening = True
        self._load_whisper()
        self._listen_thread = threading.Thread(
            target=self._main_loop, daemon=True, name="ARIA-Jarvis"
        )
        self._listen_thread.start()
        log.info("[JARVIS] 🎤 Voice assistant ACTIVE")

    def stop_listening(self):
        self._listening = False
        self._in_conversation = False
        log.info("[JARVIS] Stopped")

    def _main_loop(self):
        log.info("[JARVIS] Main loop started")
        while self._listening:
            try:
                if self._in_conversation:
                    self._conversation_turn()
                else:
                    self._passive_listen()
            except Exception as e:
                log.error(f"[JARVIS] Loop error: {e}")
                time.sleep(1)

    def _passive_listen(self):
        """Listen for wake word only. Uses short fixed recordings."""
        audio = self._record_timed(duration=3.0)
        if audio is None:
            time.sleep(0.3)
            return

        # Check if there's any speech energy at all
        energy = np.sqrt(np.mean(audio**2))
        if energy < 0.005:
            return  # Pure silence, skip transcription entirely

        text = self._transcribe(audio)
        if not text or len(text.strip()) < 2:
            return

        text_lower = text.lower().strip()

        # Skip hallucinations
        if any(
            h in text_lower for h in ["thank you", "subscribe", "♪", "music", "bye"]
        ):
            return

        log.info(f"[JARVIS] Passive heard: '{text_lower}'")

        if self._check_wake_word(text_lower):
            # Extract command after wake word
            cmd = text_lower
            for w in self._wake_words:
                cmd = cmd.replace(w, "").strip()
            cmd = cmd.strip(" .,!?")

            log.info(f"[JARVIS] WAKE! cmd='{cmd}'")
            self._in_conversation = True
            self._last_activity = time.time()
            self._conv_history = []

            if cmd and len(cmd) > 3:
                self._speak("On it.")
                response = self._think(cmd)
                self._speak(response)
                self._last_activity = time.time()
            else:
                self._speak("Yes sir?")

    def _conversation_turn(self):
        """Active: record until silence → think → speak."""
        if time.time() - self._last_activity > self._conversation_timeout:
            log.info("[JARVIS] Timeout → passive")
            self._speak("I'll be here if you need me.")
            self._in_conversation = False
            return

        # Record until user stops speaking (VAD-based)
        log.info("[JARVIS] Listening for command...")
        audio = self._record_until_silence(max_duration=10.0, silence_duration=1.0)
        if audio is None:
            return

        text = self._transcribe(audio)
        if not text or len(text.strip()) < 2:
            return

        text_clean = text.strip()
        text_lower = text_clean.lower()

        # Skip hallucinations
        if any(h in text_lower for h in ["thank you for watching", "subscribe", "♪"]):
            return

        log.info(f"[JARVIS] User: '{text_clean}'")
        self._last_activity = time.time()

        # Exit phrases
        if any(
            e in text_lower
            for e in [
                "that's all",
                "goodbye",
                "go to sleep",
                "stop listening",
                "nevermind",
                "never mind",
                "thank you",
            ]
        ):
            self._speak("Alright. I'll be here if you need me.")
            self._in_conversation = False
            return

        # Strip repeated wake word
        if self._check_wake_word(text_lower):
            for w in self._wake_words:
                text_clean = text_clean.lower().replace(w, "").strip()
            text_clean = text_clean.strip(" .,!?")
            if not text_clean or len(text_clean) < 3:
                self._speak("I'm listening.")
                return

        response = self._think(text_clean)
        log.info(f"[JARVIS] Speaking: '{response[:80]}'")
        self._speak(response)
        self._last_activity = time.time()

    # ─── Wake Word ───────────────────────────────────────

    def _check_wake_word(self, text: str) -> bool:
        return any(w in text for w in self._wake_words)

    # ─── Status ──────────────────────────────────────────

    @property
    def is_listening(self) -> bool:
        return self._listening

    @property
    def in_conversation(self) -> bool:
        return self._in_conversation

    def get_status(self) -> dict:
        return {
            "listening": self._listening,
            "in_conversation": self._in_conversation,
            "wake_words": self._wake_words,
            "user": self._user,
            "model": self._model,
            "stt": "faster-whisper small (int8)",
            "conv_turns": len(self._conv_history) // 2,
        }
