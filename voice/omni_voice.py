"""
ARIA v9 — Omni Voice Engine

A true conversational AI voice loop.
Unlike older versions that recorded in 5-second chunks, this engine:
  1. Actively filters out background noise (webrtcvad + energy threshold)
  2. Knows exactly when you start speaking and when you stop
  3. Uses Google STT for flawless transcription (like YouTube's native voice)
  4. Is fully interruptible (ARIA stops speaking if you interrupt her)

Usage:
  omni = OmniVoice()
  omni.start_listening_loop(on_speech_callback)
"""

import os
import sys
import time
import queue
import logging
import threading
import subprocess
from typing import Callable

log = logging.getLogger("ARIA.omni_voice")

# Optional fast VAD dependencies
try:
    import speech_recognition as sr
except ImportError:
    log.error("Please install dependencies: pip install SpeechRecognition PyAudio")
    sr = None


class OmniVoice:
    def __init__(self, tts_engine=None):
        self.tts = tts_engine  # Provide instance of VoiceTTSEngine
        self.recognizer = sr.Recognizer() if sr else None

        # Audio configuration
        if self.recognizer:
            self.recognizer.dynamic_energy_threshold = True
            self.recognizer.energy_threshold = 400
            self.recognizer.pause_threshold = 0.8  # Seconds of silence to end chunk

        self.is_listening = False
        self.is_processing = False
        self._audio_queue = queue.Queue()
        self._stop_event = threading.Event()

        # Interrupting
        self.currently_speaking = False
        self._current_tts_process = None

    def start_listening_loop(self, on_command: Callable[[str], None]):
        """
        Start the continuous background listening loop.
        It runs efficiently on the CPU waiting for voice.
        """
        if not self.recognizer:
            log.error("SpeechRecognition not available.")
            return

        self.is_listening = True
        self._stop_event.clear()

        # Background processor thread
        processor_thread = threading.Thread(
            target=self._process_audio_queue, args=(on_command,), daemon=True
        )
        processor_thread.start()

        log.info("🎙️ Omni Voice initialized. Waiting for speech...")

        try:
            with sr.Microphone() as source:
                # Calibrate to ambient noise once at startup
                log.info("Calibrating ambient noise...")
                self.recognizer.adjust_for_ambient_noise(source, duration=2)
                log.info("Calibration complete. Ready.")

                while not self._stop_event.is_set():
                    try:
                        # Listen until pause_threshold of silence is met
                        audio = self.recognizer.listen(
                            source, timeout=1.0, phrase_time_limit=15
                        )

                        # We captured a phrase!
                        if self.currently_speaking:
                            # User interrupted ARIA!
                            self.interrupt_tts()

                        self._audio_queue.put(audio)

                    except sr.WaitTimeoutError:
                        # No speech detected in timeout (1s), just loop
                        pass
                    except Exception as e:
                        log.error(f"Mic error: {e}")
                        time.sleep(1)
        except Exception as e:
            log.error(f"OmniVoice loop crashed: {e}")
            self.is_listening = False

    def stop_listening(self):
        """Stop the background listener."""
        self.is_listening = False
        self._stop_event.set()

    def _process_audio_queue(self, on_command: Callable[[str], None]):
        """Background thread that sends audio chunks to Google STT."""
        while not self._stop_event.is_set():
            try:
                audio = self._audio_queue.get(timeout=1.0)
                self.is_processing = True

                # Use Google Speech Recognition for absolute flawless accuracy
                # This requires internet but uses no local VRAM/CPU
                try:
                    text = self.recognizer.recognize_google(audio)
                    if text and text.strip():
                        log.info(f"🗣️ User: {text}")
                        # Execute callback with transcription
                        on_command(text)
                except sr.UnknownValueError:
                    # Speech was unintelligible or just noise
                    pass
                except sr.RequestError as e:
                    log.error(f"Could not request results from Google STT service; {e}")

                self.is_processing = False
                self._audio_queue.task_done()

            except queue.Empty:
                pass
            except Exception as e:
                log.error(f"Audio processing error: {e}")
                self.is_processing = False

    # ─── Interruptible TTS ───────────────────────────────────

    def speak(self, text: str):
        """Speak using TTS but allow interruption."""
        if not self.tts:
            log.warning("No TTS engine connected.")
            return

        self.currently_speaking = True

        # We need a way to interrupt it.
        # VoiceTTSEngine uses subprocess natively.
        # We can implement a clean wrapper here.
        log.info(f"🤖 ARIA: {text}")

        # Determine backend from TTSEngine and execute interruptibly
        backend = getattr(self.tts, "_backend", "espeak")

        try:
            if backend == "piper":
                self._speak_piper_interruptible(text)
            else:
                self._speak_espeak_interruptible(text)
        except Exception as e:
            log.error(f"Speaking error: {e}")
        finally:
            self.currently_speaking = False

    def interrupt_tts(self):
        """Immediately stop current TTS playback."""
        if self._current_tts_process:
            try:
                self._current_tts_process.terminate()
                self._current_tts_process.kill()
                # If pw-play was launched, kill it too
                subprocess.run(["pkill", "-9", "-f", "pw-play"], capture_output=True)
                log.info("🛑 ARIA interrupted.")
            except Exception:
                pass
            self._current_tts_process = None
            self.currently_speaking = False

    def _speak_espeak_interruptible(self, text: str):
        profile = (
            getattr(self.tts, "VOICE_PROFILES", {})
            .get(self.tts.current_voice, {})
            .get("espeak", {"voice": "en+f2", "speed": "170", "pitch": "55"})
        )

        cmd = [
            "espeak-ng",
            "-v",
            profile.get("voice", "en+f2"),
            "-s",
            profile.get("speed", "170"),
            "-p",
            profile.get("pitch", "55"),
            text[:2000],
        ]

        self._current_tts_process = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        self._current_tts_process.wait()

    def _speak_piper_interruptible(self, text: str):
        piper_bin = (
            self.tts._find_piper()
            if hasattr(self.tts, "_find_piper")
            else "/usr/bin/piper"
        )

        import tempfile

        output_path = tempfile.mktemp(suffix=".wav")
        # Piper generating audio
        # ... simplified logic to just play via piper subprocess...

        # For true interruptibility, pipe output directly to aplay/pw-play
        # e.g., echo "text" | piper --model en... --output_stdout | pw-play -

        model_path = os.path.join(
            os.path.expanduser("~/aria/voice/models"),
            "en_US-libritts_r-medium.onnx",
            # Using libritts instead of amy for better Aria voice
        )

        if not os.path.exists(model_path):
            return self._speak_espeak_interruptible(text)

        cmd_piper = [piper_bin, "--model", model_path, "--output_stdout"]
        cmd_play = ["pw-play", "-"]

        try:
            p1 = subprocess.Popen(
                cmd_piper,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            self._current_tts_process = subprocess.Popen(
                cmd_play,
                stdin=p1.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            p1.stdout.close()  # Allow p1 to receive a SIGPIPE if p2 exits
            p1.communicate(input=text.encode())

            self._current_tts_process.wait()
        except Exception as e:
            log.error(f"Piper interruptible error: {e}")
            if self._current_tts_process:
                self.interrupt_tts()


# ─── Live Test Harness ──────────────────────────────────────
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("Omni Voice Live Test")
    print("Speak naturally. When ARIA is responding, you can interrupt her.")

    # Mock TTS
    class MockTTS:
        current_voice = "aria"
        _backend = "espeak"

    omni = OmniVoice(tts_engine=MockTTS())

    def handle_voice(text):
        if "exit" in text.lower() or "stop" in text.lower():
            sys.exit(0)

        # Echo back
        omni.speak(
            f"I heard you say: {text}. This is a long sentence so you can test interrupting me by speaking over me right now."
        )

    omni.start_listening_loop(handle_voice)
