"""
ARIA v11 — Supertonic-3 CPU TTS speaker
═══════════════════════════════════════════════════════
Drop-in replacement for the Kokoro speaker. Why Supertonic over Kokoro:

  * 99M params, ONNX Runtime, fully local CPU — no API, no cloud, no GPU.
  * 31 languages supported (Kokoro is English-only-ish; you speak Hindi too).
  * Apache 2.0 weights (Supertone published them on Hugging Face).
  * No rate limits, no paid tiers — exactly the "free local" path you asked for.

Reference:
    https://github.com/supertone-inc/supertonic-py
    https://huggingface.co/Supertone/supertonic-3

Hardware contract: CPU-only inference. Do NOT push it onto ROCm — the GPU
holds qwen3.5:4b at all times. Supertonic on CPU benchmarks at well under
the 500 ms first-byte target for short utterances on Ryzen 5-class chips.

Public surface mirrors ``voice/kokoro_speaker.py`` so callers don't change:

    from voice.supertonic_speaker import get_speaker
    await get_speaker().speak("hello")
    async for pcm_chunk in get_speaker().stream("hello"):
        ...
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

log = logging.getLogger("ARIA.supertonic")


def _clean_for_speech(text: str, max_len: int = 800) -> str:
    """Strip code blocks, markdown noise, and emoji before TTS."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]+`", " ", text)
    text = re.sub(r"\*+|_+|#+", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[\U00010000-\U0010ffff]", "", text)
    return re.sub(r"\s+", " ", text).strip()[:max_len]


class SupertonicSpeaker:
    """CPU streaming speaker for Supertonic-3 with graceful fallbacks."""

    def __init__(self, config: Optional[dict] = None):
        self._cfg = config or get_tts_config()
        self._fallbacks = list(self._cfg.get("fallbacks", []))
        self._engine = None
        self._init_lock = threading.Lock()
        self._download_root = os.path.expanduser(
            self._cfg.get("download_root", "~/aria/voice/models/supertonic")
        )

    # ─── Lazy init ───────────────────────────────────────────────────

    def _ensure_engine(self) -> bool:
        """Try to load Supertonic. Returns True on success."""
        if self._engine is not None:
            return self._engine is not False

        with self._init_lock:
            if self._engine is not None:
                return self._engine is not False
            try:
                # supertonic-py exposes `Supertonic` with a `synthesize`/`stream`
                # API. Weights auto-download from Hugging Face on first use.
                from supertonic import Supertonic  # type: ignore

                os.makedirs(self._download_root, exist_ok=True)
                log.info("📥 Loading Supertonic-3 (ONNX, CPU)…")
                t0 = time.monotonic()
                self._engine = Supertonic(
                    model_dir=self._download_root,
                )
                log.info(f"✅ Supertonic-3 ready in {time.monotonic() - t0:.1f}s")
                return True
            except ImportError:
                log.warning(
                    "supertonic-py not installed. "
                    "pip install git+https://github.com/supertone-inc/supertonic-py"
                )
                self._engine = False
                return False
            except Exception as e:
                log.warning(f"Supertonic load failed: {e}; will use fallbacks")
                self._engine = False
                return False

    # ─── Public API ──────────────────────────────────────────────────

    async def speak(self, text: str) -> None:
        """Speak ``text`` end-to-end (async)."""
        text = _clean_for_speech(text)
        if not text:
            return

        if self._ensure_engine():
            try:
                await asyncio.to_thread(self._speak_supertonic, text)
                return
            except Exception as e:
                log.warning(f"Supertonic speak failed: {e}; falling back")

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
        """Yield int16 PCM chunks at the engine's native rate."""
        text = _clean_for_speech(text)
        if not text:
            return
        if not self._ensure_engine():
            raise RuntimeError("Supertonic not available — cannot stream PCM")

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue()

        def _producer():
            try:
                for chunk in self._iter_chunks(text):
                    asyncio.run_coroutine_threadsafe(queue.put(chunk), loop).result()
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(None), loop).result()

        threading.Thread(target=_producer, daemon=True).start()
        while True:
            chunk = await queue.get()
            if chunk is None:
                break
            yield chunk

    async def first_byte_latency(self, text: str) -> float:
        t0 = time.monotonic()
        async for _ in self.stream(text):
            return time.monotonic() - t0
        return float("inf")

    # ─── Backends ────────────────────────────────────────────────────

    def _iter_chunks(self, text: str) -> Iterator[bytes]:
        engine = self._engine
        speed = float(self._cfg.get("speed", 1.0))
        voice = self._cfg.get("voice", "default")
        # supertonic-py supports either streaming via .stream(...) or one-shot
        # .synthesize(...). We prefer streaming when present.
        if hasattr(engine, "stream"):
            for audio in engine.stream(text, speed=speed, speaker=voice):
                yield self._to_int16_bytes(audio)
        else:
            audio = engine.synthesize(text, speed=speed, speaker=voice)
            yield self._to_int16_bytes(audio)

    @staticmethod
    def _to_int16_bytes(audio) -> bytes:
        try:
            import numpy as np
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("numpy required for Supertonic audio conversion") from e
        arr = np.asarray(audio)
        if arr.dtype != np.int16:
            arr = (arr * 32767.0).clip(-32768, 32767).astype("int16")
        return arr.tobytes()

    def _speak_supertonic(self, text: str) -> None:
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
            for chunk in self._iter_chunks(text):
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

    @property
    def is_ready(self) -> bool:
        return bool(self._engine) and self._engine is not False


# ─── Singleton ───────────────────────────────────────────────────────────────

_singleton: Optional[SupertonicSpeaker] = None
_singleton_lock = threading.Lock()


def get_speaker() -> SupertonicSpeaker:
    global _singleton
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = SupertonicSpeaker()
    return _singleton


async def speak(text: str) -> None:
    await get_speaker().speak(text)
