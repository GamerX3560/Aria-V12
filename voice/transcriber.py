"""
ARIA v11 — Async faster-whisper transcriber
═══════════════════════════════════════════════════════
A thin async wrapper around faster-whisper that:

  * lazy-loads the model (no cold start on import)
  * runs sync inference in a thread pool so the event loop stays free
  * accepts raw PCM bytes (16-bit mono int16) OR a path to a wav file
  * pulls model-size / compute_type / device from ``config.yaml``
  * exposes a single async ``transcribe(...)`` entrypoint

The module is import-safe even if ``faster-whisper`` is not installed; the
first call to ``transcribe()`` raises a clear actionable error.

Hardware contract: this runs on CPU by default (``compute_type=int8``) so it
never competes with Ollama for the 8 GB VRAM on the RX 6600. Set
``voice.stt.device: cuda`` + ``compute_type: float16`` in ``config.yaml`` to
move it to ROCm if the GPU is free.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Optional, Union

from core.config import get_stt_config

log = logging.getLogger("ARIA.transcriber")

AudioInput = Union[bytes, str, Path]


class TranscriptionResult:
    """Lightweight result wrapper — avoids leaking faster-whisper objects."""

    __slots__ = ("text", "language", "language_probability", "segments", "elapsed")

    def __init__(
        self,
        text: str,
        language: str,
        language_probability: float,
        segments: list[dict],
        elapsed: float,
    ):
        self.text = text
        self.language = language
        self.language_probability = language_probability
        self.segments = segments
        self.elapsed = elapsed

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"<TranscriptionResult lang={self.language} "
            f"prob={self.language_probability:.2f} "
            f"text={self.text[:60]!r}>"
        )


class FasterWhisperTranscriber:
    """Async, lazy-loaded faster-whisper wrapper."""

    def __init__(self, config: Optional[dict] = None):
        self._cfg = config or get_stt_config()
        self._model = None
        self._init_lock = threading.Lock()
        self._download_root = os.path.expanduser(
            self._cfg.get("download_root", "~/aria/voice/models/whisper")
        )

    # ─── Lazy init ───────────────────────────────────────────────────

    def _ensure_loaded(self):
        if self._model is not None:
            return
        with self._init_lock:
            if self._model is not None:
                return
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                raise RuntimeError(
                    "faster-whisper is not installed. Run: pip install faster-whisper"
                ) from e

            os.makedirs(self._download_root, exist_ok=True)
            model_size = self._cfg.get("model_size", "small")
            device = self._cfg.get("device", "cpu")
            compute_type = self._cfg.get("compute_type", "int8")
            log.info(
                f"📥 Loading faster-whisper model={model_size} "
                f"device={device} compute_type={compute_type}"
            )
            t0 = time.monotonic()
            self._model = WhisperModel(
                model_size,
                device=device,
                compute_type=compute_type,
                download_root=self._download_root,
            )
            log.info(
                f"✅ faster-whisper ready ({model_size}/{compute_type}) "
                f"in {time.monotonic() - t0:.1f}s"
            )

    # ─── Public API ──────────────────────────────────────────────────

    async def transcribe(
        self,
        audio: AudioInput,
        *,
        language: Optional[str] = None,
        sample_rate: int = 16000,
    ) -> TranscriptionResult:
        """Transcribe audio asynchronously.

        ``audio`` may be:
          * bytes (16-bit mono PCM at ``sample_rate``)
          * a filesystem path (str or Path) to a wav/mp3/flac file
        """
        return await asyncio.to_thread(
            self._transcribe_sync, audio, language, sample_rate
        )

    def _transcribe_sync(
        self,
        audio: AudioInput,
        language: Optional[str],
        sample_rate: int,
    ) -> TranscriptionResult:
        self._ensure_loaded()
        path, cleanup = self._materialize_audio(audio, sample_rate)
        t0 = time.monotonic()
        try:
            cfg_lang = self._cfg.get("language", "auto")
            lang = language or (None if cfg_lang in ("auto", "", None) else cfg_lang)
            segments, info = self._model.transcribe(
                path,
                beam_size=int(self._cfg.get("beam_size", 3)),
                language=lang,
                vad_filter=bool(self._cfg.get("vad_filter", True)),
            )
            seg_list = []
            text_parts = []
            for seg in segments:
                seg_list.append(
                    {
                        "start": seg.start,
                        "end": seg.end,
                        "text": seg.text,
                    }
                )
                text_parts.append(seg.text)
            text = "".join(text_parts).strip()
            return TranscriptionResult(
                text=text,
                language=info.language,
                language_probability=info.language_probability,
                segments=seg_list,
                elapsed=time.monotonic() - t0,
            )
        finally:
            if cleanup:
                try:
                    os.unlink(path)
                except OSError:
                    pass

    # ─── Helpers ─────────────────────────────────────────────────────

    @staticmethod
    def _materialize_audio(audio: AudioInput, sample_rate: int) -> tuple[str, bool]:
        """Coerce arbitrary audio input into a path on disk.

        Returns (path, cleanup_required).
        """
        if isinstance(audio, (str, Path)):
            return str(audio), False
        if not isinstance(audio, (bytes, bytearray, memoryview)):
            raise TypeError(f"Unsupported audio input: {type(audio).__name__}")

        # Treat bytes as raw 16-bit mono PCM and wrap in a wav container.
        path = tempfile.mktemp(suffix=".wav")
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(bytes(audio))
        return path, True


# ─── Singleton accessor ──────────────────────────────────────────────────────

_singleton: Optional[FasterWhisperTranscriber] = None
_singleton_lock = threading.Lock()


def get_transcriber() -> FasterWhisperTranscriber:
    """Process-wide accessor for the transcriber singleton."""
    global _singleton
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = FasterWhisperTranscriber()
    return _singleton


async def transcribe(
    audio: AudioInput,
    *,
    language: Optional[str] = None,
    sample_rate: int = 16000,
) -> TranscriptionResult:
    """Module-level convenience: ``await transcribe(audio_bytes)``."""
    return await get_transcriber().transcribe(
        audio, language=language, sample_rate=sample_rate
    )
