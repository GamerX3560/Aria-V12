"""
ARIA — Centralized Configuration
═══════════════════════════════════════════════════════
The ONLY source of truth for configuration values.
ALL modules must import from here instead of loading config.yaml themselves.

Usage:
    from core.config import get_config, get_ollama_url, get_model, ARIA_DIR
"""

import functools
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger("ARIA.config")

ARIA_DIR = Path.home() / "aria"
CONFIG_FILE = ARIA_DIR / "config.yaml"
IDENTITY_FILE = ARIA_DIR / "identity.yaml"
MEMORY_DIR = ARIA_DIR / "memory"
VAULT_DIR = ARIA_DIR / "vault"

# ─── Defaults ────────────────────────────────────────────────────────────────
_DEFAULTS = {
    "ollama_url": "http://localhost:11434",
    "brain_model": "aria-qwen:latest",
    "num_ctx": 16384,
    "num_gpu": 99,
    "use_mmap": True,
    "heartbeat_interval": 30,
    "self_talk_interval": 300,
    "dashboard_host": "0.0.0.0",
    "dashboard_port": 8420,
    "primary_email": "mangeshchoudhary35@gmail.com",
}


# ─── Config Loader ───────────────────────────────────────────────────────────


@functools.lru_cache(maxsize=1)
def get_config() -> dict:
    """
    Load and cache config.yaml. Call reload_config() to refresh.

    Returns merged config with defaults — no key will ever be missing.
    """
    try:
        import yaml

        with open(CONFIG_FILE, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        log.debug(f"Loaded config from {CONFIG_FILE}")
        # Merge with defaults (config values override defaults)
        merged = {**_DEFAULTS, **data}
        return merged
    except FileNotFoundError:
        log.warning(f"Config file not found: {CONFIG_FILE}, using defaults")
        return dict(_DEFAULTS)
    except Exception as e:
        log.error(f"Failed to load config: {e}, using defaults")
        return dict(_DEFAULTS)


def reload_config() -> dict:
    """Clear config cache and reload from disk."""
    get_config.cache_clear()
    return get_config()


# ─── Convenience Accessors ───────────────────────────────────────────────────


def get_ollama_url() -> str:
    """Get the Ollama API URL. Always use this instead of hardcoding."""
    return get_config()["ollama_url"]


def get_model() -> str:
    """Get the brain model name. Always use this instead of hardcoding."""
    return get_config()["brain_model"]


def get_value(key: str, default: Any = None) -> Any:
    """Get any config value by key with optional default."""
    return get_config().get(key, default)


def get_num_ctx() -> int:
    """Get the context window size."""
    return int(get_config().get("num_ctx", 8192))


def get_ollama_options() -> dict:
    """Get Ollama inference options from config."""
    cfg = get_config()
    return {
        "num_ctx": int(cfg.get("num_ctx", 8192)),
        "num_gpu": int(cfg.get("num_gpu", 99)),
        "use_mmap": cfg.get("use_mmap", True),
    }


# ─── Voice helpers (v11) ─────────────────────────────────────────────────────

_VOICE_DEFAULTS = {
    "stt": {
        "enabled": True,
        "model_size": "small",
        "compute_type": "int8",
        "device": "cpu",
        "language": "auto",
        "beam_size": 3,
        "vad_filter": True,
        "download_root": "~/aria/voice/models/whisper",
        "realtime": {
            "enabled": True,
            "silence_secs": 0.8,
            "min_recording_secs": 0.4,
            "wake_words": ["hey jarvis", "jarvis", "hey aria", "aria"],
            "use_microphone": True,
            "sample_rate": 16000,
        },
    },
    "tts": {
        "enabled": True,
        "engine": "supertonic",
        "voice": "default",
        "speed": 1.0,
        "sample_rate": 24000,
        "streaming": True,
        "first_byte_target_ms": 500,
        "download_root": "~/aria/voice/models/supertonic",
        "fallbacks": ["piper", "edge", "espeak"],
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursive dict merge: override wins for scalars, recurse for dicts."""
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def get_voice_config() -> dict:
    """Return the merged voice config (defaults overlaid with config.yaml)."""
    raw = get_config().get("voice", {}) or {}
    return _deep_merge(_VOICE_DEFAULTS, raw)


def get_stt_config() -> dict:
    return get_voice_config().get("stt", _VOICE_DEFAULTS["stt"])


def get_tts_config() -> dict:
    return get_voice_config().get("tts", _VOICE_DEFAULTS["tts"])
