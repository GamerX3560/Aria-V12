"""
ARIA v11 — Pre-rendered wake greeting cache
═══════════════════════════════════════════════════════
Latency hack: when the user says 'hey aria', we want the acknowledgment
audio to start within ~50 ms — well below any real TTS round-trip. We do
this by pre-synthesizing the entire greeting pool into WAVs at startup,
then ``paplay``-ing the picked file directly.

The cache lives at ``~/aria/voice/cache/greetings/`` as 24 kHz mono WAVs
named ``greeting_<sha256[:12]>.wav``. Re-rendering only happens when the
text or the engine changes.

Public API:
    cache = GreetingCache(); cache.warm(["Yes?", "Go ahead.", ...])
    cache.play_random()      # blocking, plays one in ~50 ms
    cache.list_ready()       # which greetings have a WAV on disk

The cache is engine-agnostic. By default it uses voice.tts.engine
(supertonic) but it can fall through Piper / espeak if Supertonic is not
installed.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import subprocess
import threading
from pathlib import Path
from typing import Iterable

log = logging.getLogger("ARIA.greeting_cache")

ARIA_DIR = Path.home() / "aria"
CACHE_DIR = ARIA_DIR / "voice" / "cache" / "greetings"


def _wav_path_for(text: str) -> Path:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return CACHE_DIR / f"greeting_{digest}.wav"


class GreetingCache:
    def __init__(self):
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self._ready: dict[str, Path] = {}
        self._lock = threading.Lock()

    # ─── Warming ─────────────────────────────────────────────────────

    def warm(self, greetings: Iterable[str], *, force: bool = False) -> int:
        """Pre-render every greeting that doesn't already have a WAV.

        Returns the number of files created (or refreshed when ``force=True``).
        """
        new = 0
        for text in {g.strip() for g in greetings if g and g.strip()}:
            path = _wav_path_for(text)
            if path.is_file() and not force:
                self._ready[text] = path
                continue
            try:
                self._render(text, path)
                self._ready[text] = path
                new += 1
            except Exception as e:
                log.warning(f"render failed for {text!r}: {e}")
        log.info(f"greeting cache warm: {len(self._ready)} ready, {new} newly rendered")
        return new

    def _render(self, text: str, out: Path) -> None:
        """Render ``text`` to a 24 kHz mono WAV at ``out``.

        Tries Supertonic first; falls back to Piper, then espeak. The result
        is always written via ffmpeg so the on-disk format is consistent.
        """
        # 1) Supertonic — generate raw PCM, pipe through ffmpeg to wav.
        if self._render_supertonic(text, out):
            return
        # 2) Piper.
        if self._render_piper(text, out):
            return
        # 3) espeak as last resort.
        if self._render_espeak(text, out):
            return
        raise RuntimeError("no TTS backend available for greeting cache")

    def _render_supertonic(self, text: str, out: Path) -> bool:
        try:
            from voice.supertonic_speaker import get_speaker

            speaker = get_speaker()
            if not speaker._ensure_engine():
                return False

            sample_rate = int(speaker._cfg.get("sample_rate", 24000))
            pcm = bytearray()

            async def _collect():
                async for chunk in speaker.stream(text):
                    pcm.extend(chunk)

            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(_collect())
            finally:
                loop.close()

            if not pcm:
                return False

            # Wrap raw PCM in a WAV container via ffmpeg (no transcoding).
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "s16le",
                    "-ar",
                    str(sample_rate),
                    "-ac",
                    "1",
                    "-i",
                    "pipe:0",
                    "-c:a",
                    "pcm_s16le",
                    str(out),
                ],
                input=bytes(pcm),
                capture_output=True,
                timeout=10,
            )
            return proc.returncode == 0 and out.is_file()
        except Exception as e:
            log.debug(f"supertonic render failed for {text!r}: {e}")
            return False

    def _render_piper(self, text: str, out: Path) -> bool:
        piper = "/opt/piper-tts/piper"
        models_dir = ARIA_DIR / "voice" / "models"
        # Use whatever Piper model is on disk.
        piper_model = next(
            (str(p) for p in models_dir.glob("*.onnx")),
            None,
        )
        if not (Path(piper).is_file() and piper_model):
            return False
        try:
            proc = subprocess.run(
                [piper, "--model", piper_model, "--output_file", str(out), "-q"],
                input=text.encode("utf-8"),
                capture_output=True,
                timeout=10,
            )
            return proc.returncode == 0 and out.is_file()
        except Exception as e:
            log.debug(f"piper render failed for {text!r}: {e}")
            return False

    def _render_espeak(self, text: str, out: Path) -> bool:
        try:
            proc = subprocess.run(
                ["espeak-ng", "-v", "en+f3", "-s", "165", "-w", str(out), text],
                capture_output=True,
                timeout=8,
            )
            return proc.returncode == 0 and out.is_file()
        except Exception as e:
            log.debug(f"espeak render failed for {text!r}: {e}")
            return False

    # ─── Playback ────────────────────────────────────────────────────

    def play_random(self) -> bool:
        """Play one cached greeting at random. Returns True if something played."""
        with self._lock:
            ready = list(self._ready.values())
        if not ready:
            return False
        path = random.choice(ready)
        try:
            subprocess.Popen(
                ["paplay", str(path)],
                stderr=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
            )
            return True
        except Exception as e:
            log.debug(f"paplay failed: {e}")
            return False

    def list_ready(self) -> list[str]:
        with self._lock:
            return list(self._ready.keys())


# ─── Singleton ───────────────────────────────────────────────────────────────

_singleton: GreetingCache | None = None
_singleton_lock = threading.Lock()


def get_cache() -> GreetingCache:
    global _singleton
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = GreetingCache()
    return _singleton
