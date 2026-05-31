---
inclusion: always
---

# Hardware Constraints (NEVER VIOLATE)

ARIA runs on a single local desktop. Architecture decisions must respect these limits.

| Component | Spec |
|---|---|
| CPU | AMD Ryzen 5 3400G (4C/8T, 3.7 GHz) |
| RAM | 16 GB DDR4 |
| GPU | AMD Radeon RX 6600, **8 GB VRAM** (shared with desktop) |
| OS | Arch Linux + Wayland |

## The Single-Model Constraint

Only **one** LLM may be resident in VRAM at a time. Do not introduce designs that require concurrent local LLM processes.

- **Active model:** `qwen3.5:4b` via Ollama (~3.4 GB GGUF)
- **Context window:** extended to `16384` tokens
- **Keep-alive:** model must remain VRAM-resident (`OLLAMA_KEEP_ALIVE=-1`)

## ROCm / inference tuning (already applied)

- `HSA_OVERRIDE_GFX_VERSION=10.3.0` — RX 6600 ROCm support
- `OLLAMA_FLASH_ATTENTION=1` — KV-cache efficiency, ~9% latency win
- `OLLAMA_KEEP_ALIVE=-1` — eliminate cold-start

## Memory budget rules

- 16 GB RAM is tight. Background daemons must be lean and leak-free.
- CPU is the only place to put helper models (e.g. Kokoro TTS, LLMLingua-2 BERT, sentence embeddings) — never queue them onto the GPU.
- All LLM calls go through the priority scheduler (`core/scheduler.py`) — `Semaphore(1)`, no exceptions. Multiple background callers must not bypass it.

## Qwen3.5:4b quirks (mitigations already in place)

- Thinking-mode token loops: capped via `max_tokens=800` and a prepended `/no_think` instruction in `core/structured_output.py`.
- Unconstrained free-text fact extraction is unreliable on this size. Always use Pydantic schemas via `instructor`.
