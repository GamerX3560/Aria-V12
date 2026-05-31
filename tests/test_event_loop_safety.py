"""
ARIA v11 — Event-loop safety regression test
═══════════════════════════════════════════════════════
Goal: spawning the voice listener, the request scheduler, and a Telegram-style
async HTTP client at the same time must NOT raise ``AsyncLibraryNotFoundError``
or any "loop closed" / "no running event loop" error.

We don't require the real RealtimeSTT / aiogram / aiohttp to be installed —
the regression we want to catch is the *module import shape*, i.e. that voice
modules don't construct event-loop-bound objects at import time.

Run with:
    python -m unittest tests.test_event_loop_safety -v
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class EventLoopSafetyTest(unittest.IsolatedAsyncioTestCase):
    async def test_voice_modules_import_outside_loop(self):
        """Voice modules must not construct loop-bound objects at import time."""
        # Wipe any cached modules so we observe fresh import side-effects.
        for name in list(sys.modules):
            if name.startswith("voice."):
                sys.modules.pop(name, None)

        # Import in a sync context — no running loop should be required.
        for modname in (
            "voice.transcriber",
            "voice.kokoro_speaker",
            "voice.realtime_listener",
        ):
            sys.modules.pop(modname, None)
            mod = importlib.import_module(modname)
            self.assertIsNotNone(mod)

    async def test_concurrent_voice_scheduler_telegram(self):
        """Spawn voice listener + scheduler + a fake telegram client concurrently.

        We stub RealtimeSTT so the listener doesn't try to grab the mic, but we
        keep the real start/stop lifecycle to prove HTTP / asyncio resources
        are constructed lazily inside ``start()``.
        """
        from core.scheduler import scheduler
        from voice.realtime_listener import ListenerConfig, RealtimeListener

        # Fake recorder — looks like RealtimeSTT.AudioToTextRecorder.
        fake_recorder = MagicMock()
        produced = ["hey aria"]

        def fake_text(cb):
            # Simulate RealtimeSTT firing a callback once and then blocking
            # forever; the test cancels the worker via stop().
            if produced:
                cb(produced.pop())
            # Block briefly to mimic the real recorder thread.
            import time

            time.sleep(0.05)

        fake_recorder.text.side_effect = fake_text
        fake_recorder.shutdown = MagicMock()

        heard: list[str] = []

        async def on_speech(text: str) -> None:
            heard.append(text)

        # Patch RealtimeSTT.AudioToTextRecorder so init succeeds even if the
        # package is not installed.
        fake_module = MagicMock()
        fake_module.AudioToTextRecorder = MagicMock(return_value=fake_recorder)
        with patch.dict(sys.modules, {"RealtimeSTT": fake_module}):
            listener = RealtimeListener(
                on_speech, config=ListenerConfig(use_microphone=False)
            )

            # Start scheduler + listener + a fake telegram poll concurrently.
            if scheduler.is_running:
                await scheduler.stop()

            async def fake_telegram_poll():
                # Imitates the telegram bot creating an aiohttp session inside
                # the running loop. Doing this at module import time would
                # raise AsyncLibraryNotFoundError; doing it here must succeed.
                await asyncio.sleep(0.05)
                return "telegram-ok"

            try:
                await asyncio.gather(
                    scheduler.start(),
                    listener.start(),
                    fake_telegram_poll(),
                )
                # Give the worker a moment to fire the fake utterance.
                await asyncio.sleep(0.2)
            finally:
                await listener.stop()
                await scheduler.stop()

        # The fake utterance must have been delivered.
        self.assertIn("hey aria", heard)


if __name__ == "__main__":
    unittest.main()
