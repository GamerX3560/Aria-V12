#!/usr/bin/env python3
"""
ARIA — Real-Time Voice Pipeline  (v2)
══════════════════════════════════════════════════════════
Upgrades the batch-record approach to a proper streaming
pipeline using faster-whisper + sounddevice.

Pipeline:
  Microphone → sounddevice ring buffer → faster-whisper VAD
  → real-time transcript segments → ARIA action router

Features:
  - Sub-second transcription latency (no arecord temp files)
  - Voice Activity Detection (VAD) — only transcribes speech
  - Wake-word detection ("Hey ARIA" / "ARIA" / "Okay ARIA")
  - Continuous background listening at near-zero CPU
  - Feeds transcript directly into the ollama_client for action routing

Usage:
    from core.voice_pipeline import VoicePipeline

    pipeline = VoicePipeline(on_command=my_handler)
    pipeline.start()           # non-blocking background thread
    pipeline.stop()
"""

import queue
import threading
import logging
import time
import re
from pathlib import Path
from typing import Optional, Callable

import numpy as np

log = logging.getLogger("ARIA.voice_pipeline")

SAMPLE_RATE = 16000  # Whisper expects 16kHz
CHUNK_DURATION = 0.5  # seconds per audio chunk
CHUNK_SAMPLES = int(SAMPLE_RATE * CHUNK_DURATION)
SILENCE_THRESHOLD = 0.015  # RMS below this = silence
VAD_SILENCE_CHUNKS = 6  # chunks of silence to trigger transcription
MAX_BUFFER_SECONDS = 30  # max audio before forced transcription

WAKE_WORDS = [r"\baria\b", r"\bhey aria\b", r"\bokay aria\b", r"\bA\.R\.I\.A\b"]


class VoicePipeline:
    """
    Continuous microphone → faster-whisper → action router pipeline.
    Runs entirely locally, no cloud required.
    """

    def __init__(
        self,
        on_command: Optional[Callable[[str], None]] = None,
        on_raw_transcript: Optional[Callable[[str], None]] = None,
        model_size: str = "base.en",
        wake_word_mode: bool = True,
        device: str = "auto",
    ):
        """
        Args:
            on_command: Called with cleaned command text when wake word detected.
            on_raw_transcript: Called with every transcript segment (for logging/HUD).
            model_size: Whisper model (tiny.en, base.en, small.en, medium.en)
            wake_word_mode: Only trigger on_command after wake word.
            device: 'cpu', 'cuda', or 'auto'
        """
        self.on_command = on_command
        self.on_raw_transcript = on_raw_transcript
        self.model_size = model_size
        self.wake_word_mode = wake_word_mode
        self.device = device

        self._audio_queue: queue.Queue = queue.Queue()
        self._running = False
        self._model = None
        self._capture_thread: Optional[threading.Thread] = None
        self._transcribe_thread: Optional[threading.Thread] = None
        self._wake_active = not wake_word_mode  # If no wake word, always active

        log.info(f"VoicePipeline init: model={model_size}, wake_word={wake_word_mode}")

    def _load_model(self):
        """Load faster-whisper model (once, cached in memory)."""
        if self._model:
            return
        try:
            from faster_whisper import WhisperModel

            device = self._pick_device()
            compute = "float16" if device == "cuda" else "int8"
            log.info(f"Loading Whisper {self.model_size} on {device}/{compute}...")
            self._model = WhisperModel(
                self.model_size,
                device=device,
                compute_type=compute,
                download_root=str(Path.home() / "aria" / "memory" / "whisper_models"),
            )
            log.info(f"✅ Whisper model loaded: {self.model_size}")
        except Exception as e:
            log.error(f"Failed to load Whisper model: {e}")
            raise

    def _pick_device(self) -> str:
        if self.device != "auto":
            return self.device
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda"
        except ImportError:
            pass
        # Check for AMD ROCm
        import subprocess

        r = subprocess.run(
            ["rocm-smi", "--showuse"], capture_output=True, text=True, timeout=2
        )
        if r.returncode == 0:
            return "cuda"  # ROCm uses cuda backend
        return "cpu"

    def start(self):
        """Start the voice pipeline (non-blocking)."""
        if self._running:
            return
        self._load_model()
        self._running = True
        self._capture_thread = threading.Thread(
            target=self._capture_loop, daemon=True, name="voice-capture"
        )
        self._transcribe_thread = threading.Thread(
            target=self._transcribe_loop, daemon=True, name="voice-transcribe"
        )
        self._capture_thread.start()
        self._transcribe_thread.start()
        log.info("🎙️ Voice pipeline started")

    def stop(self):
        """Stop the pipeline gracefully."""
        self._running = False
        self._audio_queue.put(None)  # Sentinel to unblock transcribe thread
        log.info("Voice pipeline stopped")

    def _capture_loop(self):
        """Capture microphone audio in chunks and push to queue."""
        try:
            import sounddevice as sd
        except ImportError:
            log.error("sounddevice not installed. Run: pip install sounddevice")
            return

        audio_buffer = []
        silence_count = 0
        is_speaking = False

        def callback(indata, frames, time_info, status):
            nonlocal silence_count, is_speaking
            if status:
                log.debug(f"Audio status: {status}")
            chunk = indata[:, 0].copy()  # mono
            rms = float(np.sqrt(np.mean(chunk**2)))

            if rms > SILENCE_THRESHOLD:
                silence_count = 0
                is_speaking = True
                audio_buffer.append(chunk)
            elif is_speaking:
                silence_count += 1
                audio_buffer.append(chunk)
                # Enough silence → send buffered audio for transcription
                buffered_secs = len(audio_buffer) * CHUNK_DURATION
                if (
                    silence_count >= VAD_SILENCE_CHUNKS
                    or buffered_secs >= MAX_BUFFER_SECONDS
                ):
                    audio = np.concatenate(audio_buffer)
                    self._audio_queue.put(audio.astype(np.float32))
                    audio_buffer.clear()
                    silence_count = 0
                    is_speaking = False

        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=CHUNK_SAMPLES,
            callback=callback,
        ):
            while self._running:
                time.sleep(0.1)

    def _transcribe_loop(self):
        """Pull audio from queue, transcribe with faster-whisper."""
        while self._running:
            try:
                audio = self._audio_queue.get(timeout=1.0)
                if audio is None:
                    break
                self._process_audio(audio)
            except queue.Empty:
                continue
            except Exception as e:
                log.error(f"Transcribe error: {e}")

    def _process_audio(self, audio: np.ndarray):
        """Transcribe audio and route to handler."""
        if self._model is None:
            return
        try:
            segments, info = self._model.transcribe(
                audio,
                language="en",
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 300},
                beam_size=5,
                word_timestamps=False,
            )
            text = " ".join(s.text.strip() for s in segments).strip()
            if not text:
                return

            log.debug(f"Transcript: {text}")

            # Raw transcript callback (for HUD display, logging)
            if self.on_raw_transcript:
                try:
                    self.on_raw_transcript(text)
                except Exception:
                    pass

            # Wake-word detection
            if self.wake_word_mode:
                text_lower = text.lower()
                wake_detected = any(
                    re.search(pattern, text_lower, re.IGNORECASE)
                    for pattern in WAKE_WORDS
                )
                if wake_detected:
                    # Strip the wake word and send the command
                    command = self._strip_wake_word(text)
                    self._wake_active = True
                    log.info(f"🎤 Wake word detected! Command: {command}")
                    if command and self.on_command:
                        self._dispatch(command)
                elif self._wake_active:
                    # Already in active mode — route everything
                    if self.on_command:
                        self._dispatch(text)
            else:
                if self.on_command:
                    self._dispatch(text)

        except Exception as e:
            log.error(f"Transcription failed: {e}")

    def _strip_wake_word(self, text: str) -> str:
        """Remove wake word from the beginning of the transcript."""
        for pattern in WAKE_WORDS:
            text = re.sub(
                rf"^.*?{pattern}[,\s]*", "", text, flags=re.IGNORECASE
            ).strip()
        return text

    def _dispatch(self, command: str):
        """Route command to handler in a thread (non-blocking)."""
        if not command or len(command) < 3:
            return
        threading.Thread(
            target=self.on_command,
            args=(command,),
            daemon=True,
            name="voice-dispatch",
        ).start()

    @property
    def is_running(self) -> bool:
        return self._running

    def get_status(self) -> dict:
        return {
            "running": self._running,
            "model": self.model_size,
            "wake_word_mode": self.wake_word_mode,
            "wake_active": self._wake_active,
            "queue_size": self._audio_queue.qsize(),
        }
