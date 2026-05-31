#!/usr/bin/env python3
"""
ARIA v9 — Voice Listener (Robust, Always Works)

Uses sounddevice (PortAudio/PipeWire) instead of PyAudio — no ALSA noise.
Wake word = keyword in transcription (zero ML model needed).
Google STT = same engine as YouTube voice input, flawless accuracy.
Piper TTS = natural voice, interruptible.
"""

import os
import sys
import time
import signal
import logging
import threading
import subprocess
import numpy as np

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [VOICE] %(message)s", datefmt="%H:%M:%S"
)
log = logging.getLogger("VOICE")

sys.path.insert(0, os.path.expanduser("~/aria"))
sys.path.insert(0, os.path.expanduser("~/aria/voice"))
os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
# Force PortAudio to use PulseAudio (PipeWire-pulse) not raw ALSA
os.environ["PA_ALSA_PLUGHW"] = "1"
os.environ["PULSE_LATENCY_MSEC"] = "30"

# ─── Wake words ───────────────────────────────────────────────
WAKE_WORDS = ["hey jarvis", "jarvis", "hey aria", "aria"]
# Hindi transliterations of wake words (Google hi-IN STT converts English names to Devanagari)
WAKE_WORDS_HI = ["हे जारविस", "जारविस", "हे एरिया", "एरिया", "जारवीस", "हे जार्विस"]

# ─── Audio config ────────────────────────────────────────────
# Use 48000 Hz — native PipeWire rate, avoids resampling errors
SAMPLE_RATE = 48000
CHANNELS = 1
DTYPE = "int16"
BLOCK_SIZE = 2048  # frames per callback block (at 48kHz)
SILENCE_SECS = 1.0  # silence after speech = end of phrase
MAX_PHRASE = 15  # max seconds for one phrase
MIN_ENERGY = 500  # RMS energy threshold for speech detection
COOLDOWN = 0.5

# ─── Voice Settings (adjustable at runtime) ──────────────────
_speak_speed = (
    0.82  # length_scale: lower = faster (0.6=very fast, 1.0=normal, 1.3=slow)
)
_current_voice = "amy"  # amy, jenny, hfc_female, lessac
_voice_model_map = {
    "amy": "en_US-amy-medium.onnx",
    "jenny": "en_US-jenny_dioco-medium.onnx",
    "expressive": "en_US-libritts_r-medium.onnx",
    "hfc": "en_US-hfc_female-medium.onnx",
    "lessac": "en_US-lessac-medium.onnx",
}

# ─── TTS ─────────────────────────────────────────────────────
PIPER_BIN = "/opt/piper-tts/piper"
# Use hfc_female (warm, natural, less robotic than lessac)
# Falls back to amy, then lessac if unavailable
_MODELS_DIR = os.path.expanduser("~/aria/voice/models")


# Pick first model that exists on disk
def _get_piper_model():
    m = _voice_model_map.get(_current_voice, _voice_model_map["amy"])
    path = os.path.join(_MODELS_DIR, m)
    if os.path.exists(path):
        return path
    # Fallback: pick any that exists
    return next(
        (
            os.path.join(_MODELS_DIR, v)
            for v in _voice_model_map.values()
            if os.path.exists(os.path.join(_MODELS_DIR, v))
        ),
        os.path.join(_MODELS_DIR, "en_US-lessac-medium.onnx"),
    )


PIPER_MODEL = _get_piper_model()

_running = True
_speaking_proc = None


def _sig_handler(sig, frame):
    global _running
    _running = False


signal.signal(signal.SIGTERM, _sig_handler)
signal.signal(signal.SIGINT, _sig_handler)


# ─── Language helpers ───────────────────────────────────────


def _is_hindi(text: str) -> bool:
    """True if text contains Devanagari characters (Hindi)."""
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def _clean_for_tts(text: str) -> str:
    """Strip markdown/code for spoken output."""
    import re

    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]+`", "", text)
    text = re.sub(r"\*+", "", text)
    text = re.sub(r"https?://\S+", "", text)
    return re.sub(r"\s+", " ", text).strip()[:500]


# ─── TTS ─────────────────────────────────────────────────────
_speak_lock = threading.Lock()


def speak(text: str, lang: str = "auto"):
    """
    Unified bilingual TTS. Thread-safe: only one speech at a time.
    New speech interrupts old speech first.
    """
    global _speaking_proc
    text = _clean_for_tts(text)
    if not text:
        return

    with _speak_lock:
        log.info(f"[ARIA says] {text[:120]}")
        interrupt_speech()
        _set_visual_state("speaking")

        env = {**os.environ, "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
        use_hindi = (lang == "hi") or (lang == "auto" and _is_hindi(text))

        if use_hindi:
            _speak_hindi(text, env)
        else:
            _speak_english(text, env)

        _set_visual_state("idle")


def _speak_hindi(text: str, env: dict):
    """Hindi TTS via edge-tts (proper Indian accent) → mp3 → ffmpeg→wav → paplay."""
    global _speaking_proc
    import tempfile

    mp3 = tempfile.mktemp(suffix=".mp3")
    wav = tempfile.mktemp(suffix=".wav")
    try:
        # Use edge-tts directly (fast, high quality Indian female voice)
        subprocess.run(
            [
                "/home/gamerx/aria/.venv/bin/edge-tts",
                "--voice",
                "hi-IN-SwaraNeural",
                "--text",
                text,
                "--write-media",
                mp3,
            ],
            capture_output=True,
            timeout=15,
            env=env,
        )
        if not os.path.exists(mp3) or os.path.getsize(mp3) == 0:
            raise RuntimeError("edge-tts failed to generate mp3")

        # mp3 → wav so paplay can play it
        subprocess.run(
            ["ffmpeg", "-y", "-i", mp3, "-ar", "22050", "-ac", "1", wav],
            capture_output=True,
            timeout=10,
            env=env,
        )
        p = subprocess.Popen(["paplay", wav], stderr=subprocess.DEVNULL, env=env)
        _speaking_proc = p
        p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        interrupt_speech()
    except Exception as e:
        log.error(f"Hindi TTS error: {e}")
        try:
            p = subprocess.Popen(
                ["espeak-ng", "-v", "hi", "-s", "140", text[:300]],
                stderr=subprocess.DEVNULL,
                env=env,
            )
            _speaking_proc = p
            p.wait(timeout=15)
        except Exception:
            pass
    finally:
        _speaking_proc = None
        for f in [mp3, wav]:
            try:
                os.unlink(f)
            except Exception:
                pass


def _speak_english(text: str, env: dict):
    """English TTS dispatcher — v11 picks the configured engine, with
    Piper / espeak as fallbacks. Honors voice.tts.engine in config.yaml."""
    global _speaking_proc

    # v11: route to Supertonic when configured. Failures fall through to Piper.
    try:
        from core.config import get_tts_config

        tts_cfg = get_tts_config()
        engine = (tts_cfg.get("engine") or "supertonic").lower()
    except Exception:
        engine = "supertonic"

    if engine == "supertonic":
        try:
            _speak_supertonic(text, env)
            return
        except Exception as e:
            log.debug(f"Supertonic unavailable, falling back to Piper: {e}")

    _speak_piper_or_espeak(text, env)


def _speak_supertonic(text: str, env: dict):
    """Speak via the SupertonicSpeaker singleton (CPU ONNX, 31 langs)."""
    global _speaking_proc
    from voice.supertonic_speaker import get_speaker

    speaker = get_speaker()
    if not speaker._ensure_engine():
        raise RuntimeError("supertonic backend unavailable")
    # Run the async speaker synchronously since this listener thread is sync.
    import asyncio as _asyncio

    try:
        loop = _asyncio.new_event_loop()
        try:
            loop.run_until_complete(speaker.speak(text))
        finally:
            loop.close()
    except Exception:
        raise


def _speak_piper_or_espeak(text: str, env: dict):
    """Original Piper-then-espeak path. Kept verbatim as the v8/v10 fallback."""
    global _speaking_proc
    import tempfile

    wav = tempfile.mktemp(suffix=".wav")
    try:
        if os.path.exists(PIPER_BIN) and os.path.exists(PIPER_MODEL):
            p1 = subprocess.run(
                [
                    PIPER_BIN,
                    "--model",
                    _get_piper_model(),
                    "--output_file",
                    wav,
                    "--length_scale",
                    str(_speak_speed),
                    "-q",
                ],
                input=text.encode("utf-8"),
                capture_output=True,
                timeout=15,
                env=env,
            )
            if p1.returncode != 0:
                raise RuntimeError(f"Piper failed: {p1.stderr[:100]}")
            p2 = subprocess.Popen(["paplay", wav], stderr=subprocess.DEVNULL, env=env)
            _speaking_proc = p2
            p2.wait(timeout=30)
        else:
            p = subprocess.Popen(
                ["espeak-ng", "-v", "en+f3", "-s", "155", text[:400]],
                stderr=subprocess.DEVNULL,
                env=env,
            )
            _speaking_proc = p
            p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        interrupt_speech()
    except Exception as e:
        log.error(f"English TTS error: {e}")
        try:
            subprocess.run(
                ["espeak-ng", text[:200]], timeout=8, env=env, capture_output=True
            )
        except Exception:
            pass
    finally:
        _speaking_proc = None
        try:
            os.unlink(wav)
        except Exception:
            pass


# ─── Visual State (shared with aria_visual.py) ───────────────────
_VISUAL_STATE_FILE = os.path.expanduser("~/aria/memory/visual_state.json")


def _set_visual_state(state: str, level: float = 0.0):
    """Update state for the visual animation app."""
    try:
        import json

        os.makedirs(os.path.dirname(_VISUAL_STATE_FILE), exist_ok=True)
        with open(_VISUAL_STATE_FILE, "w") as f:
            json.dump({"state": state, "level": level, "ts": time.time()}, f)
    except Exception:
        pass


def interrupt_speech():
    """Interrupt TTS playback. Call only when we actually need to cut."""
    global _speaking_proc
    if _speaking_proc:
        try:
            _speaking_proc.terminate()
            time.sleep(0.05)
            _speaking_proc.kill()
        except Exception:
            pass
        _speaking_proc = None
    subprocess.run(["pkill", "-9", "-f", "paplay"], capture_output=True)


# ─── STT ─────────────────────────────────────────────────────


def transcribe_bytes(raw_bytes: bytes) -> str:
    """
    Bilingual STT: tries Hindi (hi-IN) first, then English (en-US).
    Google STT is multilingual — passing hi-IN picks up both Hindi and Hinglish.
    If the Hindi result looks English (no Devanagari), return as-is (Hinglish/English accepted).
    """
    import speech_recognition as sr

    r = sr.Recognizer()
    audio = sr.AudioData(raw_bytes, SAMPLE_RATE, 2)

    # Try English first (faster for wake word "Hey Jarvis" + common commands)
    # Then try Hindi (for Hindi speech that English STT misses)
    en_result = ""
    hi_result = ""
    try:
        en_result = r.recognize_google(audio, language="en-US").strip()
    except sr.UnknownValueError:
        pass
    except sr.RequestError:
        return transcribe_local(raw_bytes)

    # If English result looks good (has letters), use it
    if en_result and any(c.isalpha() and c.isascii() for c in en_result):
        return en_result

    # Try Hindi for Devanagari speech
    try:
        hi_result = r.recognize_google(audio, language="hi-IN").strip()
    except sr.UnknownValueError:
        pass
    except sr.RequestError:
        return transcribe_local(raw_bytes)

    return hi_result or en_result


def transcribe_local(raw_bytes: bytes) -> str:
    """Offline fallback: faster-whisper."""
    try:
        import tempfile
        import wave

        wav = tempfile.mktemp(suffix=".wav")
        with wave.open(wav, "wb") as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(raw_bytes)
        from faster_whisper import WhisperModel

        model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
        segs, _ = model.transcribe(wav, beam_size=3)
        text = "".join(s.text for s in segs).strip()
        os.unlink(wav)
        return text
    except Exception as e:
        log.error(f"Local STT: {e}")
        return ""


# ─── Wake word ────────────────────────────────────────────────


def has_wake_word(text: str) -> bool:
    t = text.lower().strip()
    # English wake words
    if any(t.startswith(ww) or f" {ww}" in t for ww in WAKE_WORDS):
        return True
    # Hindi transliterations (Google hi-IN STT converts "Hey Jarvis" → "हे जारविस")
    return any(ww in text for ww in WAKE_WORDS_HI)


def strip_wake(text: str) -> str:
    t = text.lower()
    for ww in sorted(WAKE_WORDS, key=len, reverse=True):
        for pfx in [ww + ", ", ww + " ", ww]:
            if t.startswith(pfx):
                return text[len(pfx) :].strip(" ,.")
    return text.strip()


# ─── Dynamic Greetings (fast, pre-cached) ────────────────────
import random

_greeting_pool = [
    "Yes?",
    "Go ahead.",
    "I'm here.",
    "What's up?",
    "Listening.",
    "Hey there.",
    "What do you need?",
    "At your service.",
    "Ready.",
]
_greeting_lock = threading.Lock()


def _refill_greetings():
    """Background: generate fresh greetings via LLM and cache them."""
    global _greeting_pool
    try:
        sys.path.insert(0, os.path.expanduser("~/aria"))
        from core.ollama_client import ollama

        resp = ollama.chat(
            "Generate 10 short (2-5 words) varied acknowledgments for an AI assistant. "
            "One per line. Examples: Yes?, Go ahead., Listening., What do you need?",
            max_tokens=80,
            timeout=8,
            num_ctx=512,
        )
        if resp:
            ll = [
                l.strip().lstrip("-*0123456789.) ")
                for l in resp.split("\n")
                if l.strip()
            ]
            ll = [l for l in ll if 2 < len(l) < 40]
            if len(ll) >= 3:
                with _greeting_lock:
                    _greeting_pool = ll
                log.info(f"Refreshed {len(ll)} wake greetings")
    except Exception:
        pass


threading.Timer(15.0, _refill_greetings).start()


def _dynamic_wake_greeting() -> str:
    """Instant wake response from pre-cached pool."""
    with _greeting_lock:
        return random.choice(_greeting_pool)


def _try_play_cached_greeting() -> bool:
    """Try to play a pre-rendered greeting WAV (sub-100ms first byte).

    v11: ``voice/greeting_cache.py`` pre-synthesizes the whole greeting pool
    on startup. When the cache is warm, ``paplay`` of an existing WAV is
    instant compared to a full TTS round-trip. Returns True if a cached
    greeting was played; the caller is expected to fall back to live TTS
    when this returns False.
    """
    try:
        from voice.greeting_cache import get_cache

        return get_cache().play_random()
    except Exception:
        return False


def _dynamic_startup_greeting() -> str:
    """Generate a dynamic startup greeting via LLM."""
    try:
        from datetime import datetime

        hour = datetime.now().hour
        time_greeting = (
            "Good morning"
            if hour < 12
            else "Good afternoon"
            if hour < 17
            else "Good evening"
        )
        sys.path.insert(0, os.path.expanduser("~/aria"))
        from core.ollama_client import ollama

        resp = ollama.chat(
            f"You are ARIA, a personal AI assistant. You just started up. It's {time_greeting} time. "
            f"Say a natural, warm greeting (1 sentence, 8-15 words). Be varied. "
            f"Include time-appropriate greeting. Don't be robotic.",
            max_tokens=30,
            timeout=8,
            num_ctx=512,
        )
        if resp and len(resp) < 120:
            return resp.strip("\"' ")
    except Exception:
        pass
    return "ARIA online. All systems ready."


_STARTUP_GREETINGS = []  # Not used anymore — dynamic greetings instead


# Conversation state
_in_conversation = False
_conversation_expires = 0.0
CONVERSATION_TIMEOUT = 180.0  # seconds to stay active after wake word (3 min)


def handle_command(text: str):
    """Route voice command through the unified ARIA brain."""
    global _in_conversation, _conversation_expires, _speak_speed, _current_voice
    if not text:
        return
    cmd = strip_wake(text)
    if not cmd:
        _in_conversation = True
        _conversation_expires = time.time() + CONVERSATION_TIMEOUT
        # v11: instant cached greeting if available; fall back to live TTS.
        if not _try_play_cached_greeting():
            speak(_dynamic_wake_greeting())
        return

    cmd_lower = cmd.lower().strip()
    log.info(f"[USER] {cmd}")
    _in_conversation = True
    _conversation_expires = time.time() + CONVERSATION_TIMEOUT

    # ─── Voice control commands (handled locally, no LLM needed) ──
    if any(
        p in cmd_lower for p in ["change voice", "switch voice", "change your voice"]
    ):
        # Cycle through available voices
        voices = list(_voice_model_map.keys())
        idx = voices.index(_current_voice) if _current_voice in voices else 0
        _current_voice = voices[(idx + 1) % len(voices)]
        speak(f"Voice changed to {_current_voice}.")
        return
    if any(
        p in cmd_lower
        for p in ["speak faster", "talk faster", "speed up", "increase speed"]
    ):
        _speak_speed = max(0.5, _speak_speed - 0.1)
        speak(f"Speed increased. Now at {_speak_speed:.1f}.")
        return
    if any(
        p in cmd_lower
        for p in [
            "speak slower",
            "talk slower",
            "slow down",
            "decrease speed",
            "reduce speed",
        ]
    ):
        _speak_speed = min(1.5, _speak_speed + 0.1)
        speak(f"Speed decreased. Now at {_speak_speed:.1f}.")
        return
    if "use voice" in cmd_lower:
        for vname in _voice_model_map:
            if vname in cmd_lower:
                _current_voice = vname
                speak(f"Switched to {vname} voice.")
                return
        speak(f"Available voices: {', '.join(_voice_model_map.keys())}")
        return
    if any(p in cmd_lower for p in ["normal speed", "reset speed", "default speed"]):
        _speak_speed = 0.82
        speak("Speed reset to default.")
        return

    try:
        sys.path.insert(0, os.path.expanduser("~/aria"))
        from core.aria_brain import ARIABrain

        resp = ARIABrain.get().process_sync(cmd, source="voice")
        if resp:
            # Strip markdown for voice (brain may still output some)
            import re as _re

            resp = _re.sub(r"```.*?```", "", resp, flags=_re.DOTALL)
            resp = _re.sub(r"`[^`]+`", "", resp)
            resp = _re.sub(r"[*#_]+", "", resp)
            resp = _re.sub(r"\s+", " ", resp).strip()
        speak(resp or "Done.")
    except Exception as e:
        log.error(f"Brain error: {e}")
        speak("I ran into an error. Please try again.")


# ─── Main sounddevice loop ───────────────────────────────────


def listen_loop():
    import sounddevice as sd

    log.info("\u2550" * 45)
    log.info("  ARIA v9 — Voice Interface (sounddevice/PipeWire)")
    log.info(f"  Wake: {', '.join(WAKE_WORDS)}")
    log.info("  STT: Google → Whisper fallback")
    log.info("\u2550" * 45)

    # List all input devices for debug
    devs = sd.query_devices()
    input_devs = [(i, d) for i, d in enumerate(devs) if d["max_input_channels"] > 0]
    log.info("Available input devices:")
    for i, d in input_devs:
        log.info(
            f"  [{i}] {d['name']} ({d['max_input_channels']}ch, {d['default_samplerate']:.0f}Hz)"
        )

    # Prefer PipeWire or pulse device for best compatibility
    device_idx = None
    for i, dev in input_devs:
        name = dev["name"].lower()
        if "pipewire" in name or "pulse" in name:
            device_idx = i
            log.info(f"Using PipeWire device [{i}]: {dev['name']}")
            break

    if device_idx is None:
        # Fallback: use system default
        try:
            default = sd.query_devices(kind="input")
            log.info(f"Using default input: {default['name']}")
        except Exception:
            pass

    # Use native device sample rate to avoid resampling errors
    if device_idx is not None:
        native_sr = int(sd.query_devices(device_idx)["default_samplerate"])
    else:
        native_sr = SAMPLE_RATE
    log.info(f"Sample rate: {native_sr} Hz")

    # State for VAD (voice activity detection)
    frames_buffer = []
    in_speech = False
    silence_count = 0
    speech_block_count = (
        0  # how many blocks of real speech (prevents TTS self-interrupt)
    )
    silence_blocks_needed = int(SILENCE_SECS * SAMPLE_RATE / BLOCK_SIZE)
    max_blocks = int(MAX_PHRASE * SAMPLE_RATE / BLOCK_SIZE)
    REAL_SPEECH_THRESHOLD = 4  # need ≥4 speech blocks before interrupting ARIA

    def callback(indata, frames, time_info, status):
        nonlocal in_speech, silence_count, frames_buffer, speech_block_count
        if not _running:
            return

        # Calculate RMS energy
        samples = indata[:, 0].astype(np.float32)
        rms = np.sqrt(np.mean(samples**2)) * 32768  # scale to int16 range

        if rms > MIN_ENERGY:
            speech_block_count += 1
            if not in_speech:
                # Only interrupt ARIA if this is REAL sustained speech (not a click/pop)
                if _speaking_proc and speech_block_count >= REAL_SPEECH_THRESHOLD:
                    log.debug(
                        f"Real speech detected — interrupting ARIA (RMS={rms:.0f})"
                    )
                    interrupt_speech()

            in_speech = True
            silence_count = 0
            frames_buffer.append(indata.copy())
            # Sync visual state — listening with audio level
            _set_visual_state("listening", level=float(rms) / 32768.0)

        elif in_speech:
            speech_block_count = 0
            # Silence after speech
            frames_buffer.append(indata.copy())
            silence_count += 1

            if (
                silence_count >= silence_blocks_needed
                or len(frames_buffer) >= max_blocks
            ):
                # Phrase complete — process it
                audio_data = np.concatenate(frames_buffer, axis=0)
                raw = (audio_data[:, 0] * 32767).astype(np.int16).tobytes()
                frames_buffer.clear()
                in_speech = False
                silence_count = 0

                # Process in background thread
                threading.Thread(target=_handle_audio, args=(raw,), daemon=True).start()

    # Open stream
    try:
        with sd.InputStream(
            device=device_idx,
            samplerate=native_sr,
            channels=CHANNELS,
            dtype="float32",
            blocksize=BLOCK_SIZE,
            callback=callback,
        ):
            log.info("Calibrating for 2s...")
            time.sleep(2)
            log.info(
                f"✅ READY — say 'Hey Jarvis' to activate. Energy threshold: {MIN_ENERGY}"
            )

            # Pre-warm LLM so first query is instant (keep_alive=60m keeps it loaded)
            def _do_prewarm():
                import json
                import urllib.request
                from core.config import get_model

                _model_name = get_model()
                log.info(f"Pre-warming LLM ({_model_name} with 60min keep_alive)...")
                try:
                    payload = {
                        "model": _model_name,
                        "think": False,
                        "messages": [{"role": "user", "content": "hi"}],
                        "stream": True,
                        "keep_alive": "60m",
                        "options": {"num_predict": 5, "num_ctx": 8192, "num_gpu": 99},
                    }
                    req = urllib.request.Request(
                        "http://localhost:11434/api/chat",
                        data=json.dumps(payload).encode(),
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=90) as r:
                        r.read()
                    log.info(
                        "✅ LLM warm — stays loaded 60 min, instant replies enabled"
                    )
                except Exception as e:
                    log.warning(f"LLM pre-warm skipped: {e}")

            threading.Thread(target=_do_prewarm, daemon=True).start()

            # Start background keepalive pinger (pings every 20min so model never unloads)
            def _keepalive_thread():
                import json
                import urllib.request
                from core.config import get_model

                _m = get_model()
                while True:
                    time.sleep(20 * 60)  # 20 minutes
                    try:
                        p = {
                            "model": _m,
                            "think": False,
                            "messages": [{"role": "user", "content": "ping"}],
                            "stream": True,
                            "keep_alive": "60m",
                            "options": {
                                "num_predict": 1,
                                "num_ctx": 8192,
                                "num_gpu": 99,
                            },
                        }
                        rq = urllib.request.Request(
                            "http://localhost:11434/api/chat",
                            data=json.dumps(p).encode(),
                            headers={"Content-Type": "application/json"},
                        )
                        with urllib.request.urlopen(rq, timeout=30) as rr:
                            rr.read()
                        log.debug("🔥 LLM keepalive ping sent")
                    except Exception:
                        pass

            threading.Thread(target=_keepalive_thread, daemon=True).start()

            # v11: warm the wake-greeting cache so the first 'hey aria'
            # acknowledgment is sub-100ms.
            def _warm_greetings():
                try:
                    from voice.greeting_cache import get_cache

                    with _greeting_lock:
                        pool = list(_greeting_pool)
                    get_cache().warm(pool)
                except Exception as e:
                    log.debug(f"greeting cache warm failed: {e}")

            threading.Thread(target=_warm_greetings, daemon=True).start()
            speak(_dynamic_startup_greeting())

            while _running:
                time.sleep(0.1)

    except Exception as e:
        log.error(f"Audio stream error: {e}")
        log.error("Try: pactl list sources | grep -A3 'Name'")


def _handle_audio(raw: bytes):
    """Process captured audio — respects conversation mode."""
    global _in_conversation, _conversation_expires
    text = transcribe_bytes(raw)
    if not text:
        return

    log.info(f"Heard: '{text}'")

    # Check if we are in active conversation (no wake word needed)
    if _in_conversation and time.time() < _conversation_expires:
        log.info(f"[CONVO] '{text}'")
        threading.Thread(target=handle_command, args=(text,), daemon=True).start()
        return

    if _in_conversation and time.time() >= _conversation_expires:
        _in_conversation = False
        log.info("Conversation ended — say 'Hey Jarvis' to activate again")

    if has_wake_word(text):
        log.info("✅ Wake word detected!")
        threading.Thread(target=handle_command, args=(text,), daemon=True).start()
    else:
        log.debug("(idle — say 'Hey Jarvis')")


# ─── Entry ────────────────────────────────────────────────────

if __name__ == "__main__":
    listen_loop()
