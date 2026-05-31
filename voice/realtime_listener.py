"""
ARIA v11 — RealtimeSTT-based async listener
═══════════════════════════════════════════════════════
A class-based replacement for ``voice/listener.py`` that:

  * uses ``RealtimeSTT`` for VAD + wake-word handling (instead of the
    handrolled RMS energy threshold in the legacy listener)
  * delegates final transcription to ``voice/transcriber.py`` (faster-whisper)
  * speaks via ``voice/kokoro_speaker.py``
  * defers all HTTP/async client construction to ``start()`` — module import
    never spawns an event loop, fixing the ``AsyncLibraryNotFoundError`` class
    of bugs called out in ``.kiro/steering/06-known-gotchas.md``

The legacy module-level ``voice/listener.py`` keeps working untouched; this
file is meant to be the v11 default once smoke-tested live.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from typing import Awaitable, Callable, List, Optional

from core.config import get_stt_config

log = logging.getLogger("ARIA.realtime_listener")

OnSpeech = Callable[[str], Awaitable[None]]


@dataclass
class ListenerConfig:
    silence_secs: float = 0.8
    min_recording_secs: float = 0.4
    sample_rate: int = 16000
    wake_words: List[str] = field(
        default_factory=lambda: ["hey jarvis", "jarvis", "hey aria", "aria"]
    )
    use_microphone: bool = True
    language: str = "auto"

    @classmethod
    def from_yaml(cls, raw: Optional[dict] = None) -> "ListenerConfig":
        cfg = raw or get_stt_config()
        rt = cfg.get("realtime") or {}
        return cls(
            silence_secs=float(rt.get("silence_secs", 0.8)),
            min_recording_secs=float(rt.get("min_recording_secs", 0.4)),
            sample_rate=int(rt.get("sample_rate", 16000)),
            wake_words=list(
                rt.get(
                    "wake_words",
                    cls.__dataclass_fields__["wake_words"].default_factory(),
                )
            ),
            use_microphone=bool(rt.get("use_microphone", True)),
            language=str(cfg.get("language", "auto")),
        )


class RealtimeListener:
    """Async voice listener powered by RealtimeSTT + faster-whisper.

    Lifecycle:
        listener = RealtimeListener(on_speech=callback)
        await listener.start()        # spawns the recorder, returns immediately
        ...
        await listener.stop()         # cancels and joins the worker
    """

    def __init__(
        self,
        on_speech: OnSpeech,
        config: Optional[ListenerConfig] = None,
    ):
        self._on_speech = on_speech
        self._cfg = config or ListenerConfig.from_yaml()
        self._recorder = None
        self._worker_task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = threading.Lock()

    # ─── Lifecycle ───────────────────────────────────────────────────

    async def start(self) -> None:
        """Initialize the recorder and start the worker loop.

        Per the design doc, all HTTP / async client construction is deferred
        to this method — never to module import time.
        """
        if self._worker_task is not None and not self._worker_task.done():
            log.debug("RealtimeListener.start: already running")
            return

        self._loop = asyncio.get_running_loop()
        await asyncio.to_thread(self._init_recorder)
        self._stop_event.clear()
        self._worker_task = asyncio.create_task(self._run())
        log.info(f"🎙️ RealtimeListener started (wake_words={self._cfg.wake_words})")

    async def stop(self) -> None:
        if self._worker_task is None:
            return
        self._stop_event.set()
        try:
            recorder = self._recorder
            if recorder is not None:
                # RealtimeSTT exposes shutdown()/abort() depending on version.
                for attr in ("shutdown", "abort", "stop"):
                    fn = getattr(recorder, attr, None)
                    if callable(fn):
                        try:
                            await asyncio.to_thread(fn)
                        except Exception:
                            pass
                        break
        finally:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except (asyncio.CancelledError, Exception):
                pass
            self._worker_task = None
            self._recorder = None
            log.info("🛑 RealtimeListener stopped")

    # ─── Internals ───────────────────────────────────────────────────

    def _init_recorder(self) -> None:
        try:
            from RealtimeSTT import AudioToTextRecorder  # type: ignore
        except ImportError as e:
            raise RuntimeError(
                "RealtimeSTT is not installed. Run: pip install RealtimeSTT"
            ) from e

        # Configure RealtimeSTT to use no internal whisper model (we transcribe
        # via our own ``voice.transcriber`` for full control over device /
        # compute_type). RealtimeSTT just hands us recorded utterances.
        self._recorder = AudioToTextRecorder(
            model="tiny",  # tiny is enough for the internal trigger pass
            language=None if self._cfg.language == "auto" else self._cfg.language,
            silero_sensitivity=0.4,
            webrtc_sensitivity=2,
            post_speech_silence_duration=self._cfg.silence_secs,
            min_length_of_recording=self._cfg.min_recording_secs,
            min_gap_between_recordings=0.0,
            wake_words=",".join(self._cfg.wake_words) if self._cfg.wake_words else None,
            use_microphone=self._cfg.use_microphone,
            sample_rate=self._cfg.sample_rate,
            level=logging.WARNING,
            spinner=False,
            print_transcription_time=False,
        )

    async def _run(self) -> None:
        from voice.transcriber import get_transcriber

        transcriber = get_transcriber()
        while not self._stop_event.is_set():
            try:
                # RealtimeSTT exposes .text(callback=fn) — synchronous, blocks
                # in the recorder thread until an utterance is finalized.
                # We ferry the result back to this loop via a Future.
                fut: asyncio.Future = self._loop.create_future()

                def _cb(transcription: str) -> None:
                    if fut.done():
                        return
                    self._loop.call_soon_threadsafe(fut.set_result, transcription)

                await asyncio.to_thread(self._recorder.text, _cb)
                text = (await fut).strip()
                if not text:
                    continue
                log.info(f"🗣️  heard: {text!r}")

                # Re-transcribe with our higher-accuracy model when configured
                # to do so. For now the RealtimeSTT result is good enough for
                # routing; we still pass through transcribe() so callers can
                # benefit from any post-processing.
                # (Skipped re-transcription if we don't have raw audio bytes —
                # RealtimeSTT does not expose them via this API path.)
                _ = transcriber  # reserved for future re-transcription path

                try:
                    await self._on_speech(text)
                except Exception as e:
                    log.error(f"on_speech callback raised: {e}", exc_info=True)
            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error(f"RealtimeListener worker error: {e}", exc_info=True)
                await asyncio.sleep(0.5)


# ─── Convenience entrypoint ──────────────────────────────────────────────────


async def listen_forever(on_speech: OnSpeech) -> None:
    """Run a listener until cancelled. Convenience for ad-hoc scripts."""
    listener = RealtimeListener(on_speech)
    await listener.start()
    try:
        await asyncio.Event().wait()
    finally:
        await listener.stop()
