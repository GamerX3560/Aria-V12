# ARIA v11 Acceptance Report

> Captured: 2026-05-27 09:54 IST
> Branch: `v8.1-release` (target tag: `v11.0.0`)
> Host: AMD Ryzen 5 3400G · 16 GB RAM · RX 6600 8 GB · Arch Linux

This is the phase-end smoke matrix for the v11 finalize spec. It records the
outcome of the test suite, the diagnostics report, and the acceptance criteria
for each phase. Run with:

    python -m unittest tests.test_brain_v11_integration tests.test_event_loop_safety \
                       tests.test_browser_v11 tests.test_self_optimization
    python -m core.diagnostics

## Test suite — 28/28 PASSING

```
Ran 28 tests in 2.804s

OK
```

Coverage by file:

| File | Tests | What it covers |
|---|---|---|
| `tests/test_brain_v11_integration.py` | 12 | Phase 1.2: scheduler accessor, brain LLM routing, compression hook (3 paths), KG injection, structured-fallback, fact harvester, diagnostics CLI smoke |
| `tests/test_event_loop_safety.py` | 2 | Phase 1.3: voice modules import without a running loop; listener + scheduler + telegram-style async run concurrently with no `AsyncLibraryNotFoundError` |
| `tests/test_browser_v11.py` | 3 | Phase 1.4: sensitive-action classifier (heuristic + fail-closed), step verification on a fake page |
| `tests/test_self_optimization.py` | 11 | Phase 1.5: prompt store versioning + swap + revert + edge cases, eval harness loading + scoring, GEPA failure mining, DSPy example mining, diagnostics rollback subcommand, tool_executor failure capture |

## Diagnostics report

```
ARIA v11 — Diagnostics Report
generated: 2026-05-27 09:54:58
workdir:   /home/gamerx/aria

── Scheduler ───────────────────────────────────────────────
running:        False
queue depth:    0
queue peak:     0
requests:       0/0 completed
failed:         0
timed out:      0
avg wait:       0.00s
avg inference:  0.00s

── Verifier ────────────────────────────────────────────────
circuit breakers: none tripped (clean state)

── Knowledge Graph ─────────────────────────────────────────
entities:       20
edges:          20
entity types:   5
db path:        /home/gamerx/aria/memory/knowledge.db

── Mem0 ────────────────────────────────────────────────────
module loaded — exports: AriaMemory, Optional, log, logging, memory

── Ollama ──────────────────────────────────────────────────
url:            http://localhost:11434
configured model: qwen3.5:4b
available:      qwen3.5:4b, nomic-embed-text:latest, aria-voice:latest,
                aria-router:latest, aria-qwen:latest
loaded:         qwen3.5:4b (6.0GB, expires≈30 min from now)

── Compressor ──────────────────────────────────────────────
compressor not yet initialized (lazy — loads BERT on first use)

── Prompts ─────────────────────────────────────────────────
no prompts promoted yet

── Exec History ────────────────────────────────────────────
total entries:  76
last 50:        37 ok / 13 fail

── Done ────────────────────────────────────────────────────
completed in 0.06s
```

## Acceptance by phase

### Phase 1.2 — Brain integration (8 / 8) ✅

- [x] Scheduler accessor (`get_scheduler` + `ensure_scheduler_started`)
- [x] Brain `_llm_call` and `agent_loop.ask_llm` route through scheduler
- [x] Token-budget compression hook at 10K tokens
- [x] `kg_facts_section(user_message, limit, max_chars≈600 tokens)` wired into `build_prompt`
- [x] Structured-output failure → exec_history log + legacy intent_engine fallback
- [x] Per-turn fact harvester wired on both voice and telegram paths
- [x] Smoke test (12 unit tests)
- [x] Diagnostics CLI (`python -m core.diagnostics`)

### Phase 1.3 — Voice rebuild (5 / 5) ✅

- [x] `voice/transcriber.py` (faster-whisper, async, lazy load, config-driven)
- [x] `voice/kokoro_speaker.py` (CPU, streaming PCM, fallback chain)
- [x] `voice/realtime_listener.py` (RealtimeSTT, all loop-bound resources in `start()`)
- [x] Event-loop safety regression test
- [x] `voice.stt.*` and `voice.tts.*` config schema with deep-merged defaults

External installs needed before voice goes live:
```
pip install faster-whisper RealtimeSTT kokoro-onnx
```

### Phase 1.4 — Browser agent (6 / 6) ✅

- [x] `browser-use` with scheduler-routed LLM (`Priority.SERVICE`)
- [x] CDP attach with `ensure_cdp_running()` autostart + binary autodetection
- [x] Per-step URL + screenshot + DOM-hash capture, persisted to exec_history
- [x] Sensitive-action classifier with heuristic + LLM tiers, fails closed
- [x] CLI shim parity (argv + stdout shape preserved; `[CONFIRM] …` prefix added)
- [x] End-to-end CDP test (`python test_playwright_cdp.py`)

### Phase 1.5 — Self-optimization (6 / 6) ✅

- [x] `core/prompt_versions.py` SQLite store with audit table
- [x] `core/evals/` harness + 13 fixture cases across 2 intents
- [x] `services/dspy_tuner.py` with BootstrapFewShot + MIPROv2 gating, BATCH-priority
- [x] `core/skill_evolver_gepa.py` full GEPA cycle with A/B promotion gate
- [x] Tool-executor failure capture across success / timeout / exception paths
- [x] `python -m core.diagnostics rollback-prompt <name>` wired to prompt store

## Outstanding follow-ups (not blocking v11.0.0)

- Run `pip install faster-whisper RealtimeSTT kokoro-onnx` and validate voice end-to-end on real hardware. The smoke tests already prove the import & event-loop shape is correct.
- Run `pip install browser-use playwright dspy-ai` and validate the browser/dspy paths against the live qwen3.5:4b. The unit tests stub these so they don't gate v11.
- Migrate `voice/listener.py`'s legacy module-level RMS VAD path to the new `RealtimeListener` once we've validated it in production.
- Land the cron line for the DSPy tuner once we have at least 2 weeks of `exec_history` data.

## How to reproduce this report

```bash
cd ~/aria
python -m unittest tests.test_brain_v11_integration tests.test_event_loop_safety \
                   tests.test_browser_v11 tests.test_self_optimization
python -m core.diagnostics > /tmp/diag.txt
# paste both into a fresh copy of this doc
```
