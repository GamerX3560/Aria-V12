"""
ARIA v11 — Kokoro CPU TTS speaker
═══════════════════════════════════════════════════════
Replaces the Piper-only speaker with a Kokoro-first chain that:

  * runs on CPU (≈ 80 M params) — leaves the 8 GB VRAM for Ollama
  * streams 24 kHz int16 PCM chunks for low first-byte latency
  * lazy-loads the model so import is cheap
  * falls back to piper / edge-tts / espeak when kokoro is unavailable

The fallback chain is data-driven from ``config.yaml`` (``voice.tts.fallbacks``).
We keep the legacy ``voice/speaker.py`` Piper code working — this module can be
imported independently and used by ``voice/listener.py`` once it migrates.

Hardware contract: CPU-only. Do not push Kokoro onto ROCm — it will collide
with the resident Ollama model on the RX 6600.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import AsyncIterator, Iterator, Optional

from core.config import get_tts_config

log = logging.getLogger("ARIA.kokoro")


def _clean_for_speech(text: str, max_len: int = 800) -> str:
    """Strip code, markdown and emoji before sending to TTS."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]+`", " ", text)
    text = re.sub(r"\*+|_+|#+", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[\U00010000-\U0010ffff]", "", text)  # supplementary planes
    return re.sub(r"\s+", " ", text).strip()[:max_len]


class KokoroSpeaker:
    """Streaming Kokoro CPU speaker with graceful fallbacks."""

    def __init__(self, config: Optional[dict] = None):
        self._cfg = config or get_tts_config()
        self._engine = (self._cfg.get("engine") or "kokoro").lower()
        self._fallbacks = list(self._cfg.get("fallbacks", []))
        self._kokoro = None
        self._init_lock = threading.Lock()
        self._download_root = os.path.expanduser(
            self._cfg.get("download_root", "~/aria/voice/models/kokoro")
        )

    # ─── Lazy init ───────────────────────────────────────────────────

    def _ensure_kokoro(self) -> bool:
        """Try to load Kokoro. Returns True on success."""
        if self._kokoro is not None:
            return self._kokoro is not False

        with self._init_lock:
            if self._kokoro is not None:
                return self._kokoro is not False

            try:
                # Prefer the `kokoro` package (HuggingFace style); fall back to
                # `kokoro_onnx` which ships ONNX weights and is CPU-friendly.
                try:
                    from kokoro import KPipeline  # type: ignore

                    os.makedirs(self._download_root, exist_ok=True)
                    log.info("📥 Loading Kokoro (KPipeline, CPU)…")
                    t0 = time.monotonic()
                    pipe = KPipeline(lang_code="a")  # 'a' == American English
                    self._kokoro = ("kpipeline", pipe)
                    log.info(
                        f"✅ Kokoro KPipeline ready in {time.monotonic() - t0:.1f}s"
                    )
                    return True
                except ImportError:
                    pass

                from kokoro_onnx import Kokoro  # type: ignore

                os.makedirs(self._download_root, exist_ok=True)
                log.info("📥 Loading Kokoro ONNX (CPU)…")
                t0 = time.monotonic()
                # kokoro_onnx requires explicit weights paths; the user installs
                # them via pip extras or downloads on first use. We point it at
                # the configured download_root.
                model_path = os.path.join(self._download_root, "kokoro-v1.0.onnx")
                voices_path = os.path.join(self._download_root, "voices-v1.0.bin")
                kokoro = Kokoro(model_path, voices_path)
                self._kokoro = ("onnx", kokoro)
                log.info(f"✅ Kokoro ONNX ready in {time.monotonic() - t0:.1f}s")
                return True
            except Exception as e:
                log.warning(f"Kokoro unavailable, will use fallbacks: {e}")
                self._kokoro = False
                return False

    # ─── Public API ──────────────────────────────────────────────────

    async def speak(self, text: str) -> None:
        """Speak ``text`` end-to-end (async)."""
        text = _clean_for_speech(text)
        if not text:
            return

        if self._engine == "kokoro" and self._ensure_kokoro():
            try:
                await asyncio.to_thread(self._speak_kokoro, text)
                return
            except Exception as e:
                log.warning(f"Kokoro speak failed: {e}; falling back")

        # Fallback chain
        for name in self._fallbacks:
            try:
                if name == "piper":
                    await asyncio.to_thread(self._speak_piper, text)
                    return
                if name == "edge":
                    await asyncio.to_thread(self._speak_edge, text)
                    return
                if name == "espeak":
                    await asyncio.to_thread(self._speak_espeak, text)
                    return
            except Exception as e:
                log.warning(f"TTS fallback '{name}' failed: {e}")
        log.error("All TTS engines failed — nothing was spoken.")

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        """Yield 24 kHz int16 PCM chunks as Kokoro produces them.

        Used by the latency benchmark and by future streaming consumers.
        Raises if Kokoro is not available.
        """
        text = _clean_for_speech(text)
        if not text:
            return
        if not self._ensure_kokoro():
            raise RuntimeError("Kokoro not available — cannot stream PCM")

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue()

        def _producer():
            try:
                for chunk in self._iter_kokoro_chunks(text):
                    asyncio.run_coroutine_threadsafe(queue.put(chunk), loop).result()
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(None), loop).result()

        threading.Thread(target=_producer, daemon=True).start()
        while True:
            chunk = await queue.get()
            if chunk is None:
                break
            yield chunk

    # ─── Backends ────────────────────────────────────────────────────

    def _iter_kokoro_chunks(self, text: str) -> Iterator[bytes]:
        """Yield int16 PCM bytes from whichever Kokoro backend loaded."""
        backend, pipe = self._kokoro
        voice = self._cfg.get("voice", "af_bella")
        speed = float(self._cfg.get("speed", 1.0))

        if backend == "kpipeline":
            for _, _, audio in pipe(text, voice=voice, speed=speed):
                yield self._to_int16_bytes(audio)
        else:  # onnx
            audio_iter = pipe.create_stream(text, voice=voice, speed=speed)
            for audio, _sr in audio_iter:
                yield self._to_int16_bytes(audio)

    @staticmethod
    def _to_int16_bytes(audio) -> bytes:
        try:
            import numpy as np
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("numpy required for Kokoro audio conversion") from e
        arr = np.asarray(audio)
        if arr.dtype != np.int16:
            arr = (arr * 32767.0).clip(-32768, 32767).astype("int16")
        return arr.tobytes()

    def _speak_kokoro(self, text: str) -> None:
        """End-to-end CPU synth + playback via pw-play."""
        sample_rate = int(self._cfg.get("sample_rate", 24000))
        play = subprocess.Popen(
            [
                "pw-play",
                f"--rate={sample_rate}",
                "--channels=1",
                "--format=s16",
                "-",
            ],
            stdin=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        try:
            assert play.stdin is not None
            for chunk in self._iter_kokoro_chunks(text):
                play.stdin.write(chunk)
            play.stdin.close()
            play.wait(timeout=60)
        except Exception:
            play.kill()
            raise

    def _speak_piper(self, text: str) -> None:
        from voice import speaker as legacy_speaker

        legacy_speaker.speak(text)

    def _speak_edge(self, text: str) -> None:
        mp3 = tempfile.mktemp(suffix=".mp3")
        try:
            subprocess.run(
                [
                    str(Path.home() / "aria" / ".venv" / "bin" / "edge-tts"),
                    "--voice",
                    "en-US-AriaNeural",
                    "--text",
                    text,
                    "--write-media",
                    mp3,
                ],
                capture_output=True,
                timeout=20,
                check=True,
            )
            subprocess.run(["pw-play", mp3], timeout=30, check=True)
        finally:
            try:
                os.unlink(mp3)
            except OSError:
                pass

    def _speak_espeak(self, text: str) -> None:
        subprocess.run(
            ["espeak-ng", "-v", "en+f3", "-s", "165", text[:600]],
            capture_output=True,
            timeout=15,
            check=True,
        )

    # ─── Diagnostics ─────────────────────────────────────────────────

    @property
    def is_kokoro_ready(self) -> bool:
        return bool(self._kokoro) and self._kokoro is not False

    async def first_byte_latency(self, text: str) -> float:
        """Return seconds elapsed until the first PCM chunk is yielded."""
        t0 = time.monotonic()
        async for _ in self.stream(text):
            return time.monotonic() - t0
        return float("inf")


# ─── Singleton ───────────────────────────────────────────────────────────────

_singleton: Optional[KokoroSpeaker] = None
_singleton_lock = threading.Lock()


def get_speaker() -> KokoroSpeaker:
    global _singleton
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = KokoroSpeaker()
    return _singleton


async def speak(text: str) -> None:
    """Module-level convenience."""
    await get_speaker().speak(text)
