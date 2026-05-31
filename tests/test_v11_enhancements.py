"""
ARIA v11 — Phase 1.6 enhancement tests.

Covers:
  * voice/listener.py — TTS dispatcher routes to Supertonic when configured
  * voice/greeting_cache.py — pre-renders greetings to WAV via fallback chain
  * skills/aider_agent.py — argv parsing, env wiring, self-bootstrap path
"""

from __future__ import annotations

import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ─── voice/listener.py — TTS dispatch ───────────────────────────────────────


class TTSDispatchTest(unittest.TestCase):
    """Verify the TTS dispatcher routes correctly to Supertonic vs Piper.

    voice/listener.py kicks off background timer threads on import (greeting
    refill, LLM keepalive). Importing it inside a unittest leaves those
    daemons alive and stalls process exit. We sidestep that by stubbing the
    heavy imports BEFORE the listener module is parsed.
    """

    @classmethod
    def setUpClass(cls):
        # Replace speech_recognition with a stub so listener import doesn't
        # block on PortAudio/ALSA discovery.
        sys.modules.setdefault("speech_recognition", MagicMock())
        sys.modules.setdefault("sounddevice", MagicMock())

    def _import_listener_isolated(self):
        """Import voice/listener as a fresh module and disable its background timers."""
        # Wipe the cached version so we get a clean import each time.
        sys.modules.pop("voice.listener", None)
        with patch("threading.Timer") as timer_mock:
            timer_mock.return_value = MagicMock()
            mod = importlib.import_module("voice.listener")
        return mod

    def test_english_dispatcher_routes_to_supertonic_when_configured(self):
        listener = self._import_listener_isolated()
        with patch.object(listener, "_speak_supertonic") as super_mock, \
             patch.object(listener, "_speak_piper_or_espeak") as piper_mock, \
             patch("core.config.get_tts_config", return_value={"engine": "supertonic"}):
            listener._speak_english("hello world", env={})
        super_mock.assert_called_once()
        piper_mock.assert_not_called()

    def test_english_dispatcher_falls_back_when_supertonic_fails(self):
        listener = self._import_listener_isolated()
        with patch.object(
            listener, "_speak_supertonic", side_effect=RuntimeError("no engine")
        ) as super_mock, patch.object(
            listener, "_speak_piper_or_espeak"
        ) as piper_mock, patch(
            "core.config.get_tts_config", return_value={"engine": "supertonic"}
        ):
            listener._speak_english("hello world", env={})
        super_mock.assert_called_once()
        piper_mock.assert_called_once()


# ─── voice/greeting_cache.py ────────────────────────────────────────────────


class GreetingCacheTest(unittest.TestCase):
    def test_warm_creates_wav_via_espeak_fallback(self):
        # Force the supertonic and piper paths to refuse so espeak runs.
        from voice import greeting_cache

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(greeting_cache, "CACHE_DIR", Path(tmp)), \
                 patch.object(greeting_cache.GreetingCache, "_render_supertonic", return_value=False), \
                 patch.object(greeting_cache.GreetingCache, "_render_piper", return_value=False), \
                 patch.object(
                     greeting_cache.GreetingCache,
                     "_render_espeak",
                     side_effect=lambda text, out: (
                         out.write_bytes(b"RIFF\x00\x00\x00\x00WAVE"), True
                     )[1],
                 ):
                cache = greeting_cache.GreetingCache()
                created = cache.warm(["Yes?", "Go ahead.", "Listening."])
                self.assertEqual(created, 3)
                self.assertEqual(set(cache.list_ready()), {"Yes?", "Go ahead.", "Listening."})

    def test_play_random_when_empty_returns_false(self):
        from voice import greeting_cache

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(greeting_cache, "CACHE_DIR", Path(tmp)):
            cache = greeting_cache.GreetingCache()
            self.assertFalse(cache.play_random())


# ─── skills/aider_agent.py ──────────────────────────────────────────────────


class AiderSkillTest(unittest.TestCase):
    def test_ollama_env_uses_local_endpoint(self):
        from skills import aider_agent

        env = aider_agent._ollama_env()
        self.assertTrue(env["OPENAI_API_BASE"].endswith("/v1"))
        self.assertEqual(env["OPENAI_API_KEY"], "ollama")
        self.assertTrue(env["ARIA_AIDER_MODEL"].startswith("ollama_chat/"))

    def test_argv_includes_no_stream_and_message(self):
        from skills import aider_agent

        ns = type(
            "NS",
            (),
            {
                "prompt": "Fix the bug",
                "no_git": True,
                "no_auto_commits": True,
                "yes": True,
                "files": ["a.py", "b.py"],
            },
        )()
        env = {"ARIA_AIDER_MODEL": "ollama_chat/qwen3.5:4b"}
        argv = aider_agent._build_argv(ns, env)
        self.assertIn("--no-stream", argv)
        self.assertIn("--message", argv)
        self.assertIn("Fix the bug", argv)
        self.assertIn("--no-git", argv)
        self.assertIn("--no-auto-commits", argv)
        self.assertIn("--yes", argv)
        # files must come last
        self.assertEqual(argv[-2:], ["a.py", "b.py"])

    def test_run_aider_refuses_non_git_dir_without_flag(self):
        from skills import aider_agent

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(aider_agent, "_find_aider", return_value="/usr/bin/aider"):
            ns = type(
                "NS",
                (),
                {
                    "prompt": "x",
                    "repo": tmp,
                    "files": [],
                    "no_git": False,
                    "no_auto_commits": False,
                    "yes": False,
                },
            )()
            rc = aider_agent._run_aider(ns)
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
