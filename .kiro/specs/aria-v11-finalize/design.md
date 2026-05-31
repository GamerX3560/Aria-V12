# ARIA v11 Finalize — Design

## Overview

This design takes the four requirement areas (brain integration, voice rebuild, browser agent, self-optimization) and lays out the concrete module changes, sequencing, and risk mitigations. The driving principles are:

- Touch the **brain** first (small, well-bounded edits) before swapping any heavy subsystem.
- Replace voice/browser/self-optimization stacks behind **stable interfaces** so dependents (`SKILLS_REGISTRY.md`, `router.py`, Telegram handlers) don't ripple.
- Every new code path has a verification path written first.

## Architecture (target state)

```
                ┌──────────────────────────────────────────────┐
                │                router.py                      │
                │ Telegram bot / CLI dispatcher / bootstrap     │
                └──────────────────┬───────────────────────────┘
                                   │
                          ┌────────▼─────────┐
                          │  ARIABrain (v11)  │
                          │  core/aria_brain  │
                          └─┬────────┬──────┬─┘
                            │        │      │
              ┌─────────────▼─┐  ┌───▼────┐ │
              │ ContextBuilder│  │Compressor│
              │ (KG-injected) │  │ LLMLingua│
              └─────────────┬─┘  └───┬────┘ │
                            │        │      │
                          ┌─▼────────▼──────▼──┐
                          │  RequestScheduler   │   (Semaphore(1))
                          │  Priority queue     │
                          └─────────┬───────────┘
                                    │
                            ┌───────▼────────┐
                            │  OllamaClient   │
                            │  qwen3.5:4b     │
                            └─────────────────┘
                                    │
                    ┌───────────────┴────────────────┐
                    │                                 │
            ┌───────▼────────┐              ┌────────▼────────┐
            │ StructuredOut  │              │  Verification   │
            │ Pydantic +     │              │  process/file/  │
            │ instructor     │              │  service + CB   │
            └───────┬────────┘              └─────────────────┘
                    │
        ┌───────────▼────────────┐
        │  KnowledgeGraph (KG)   │
        │  SQLite + Mem0/Qdrant  │
        └────────────────────────┘
```

---

## Phase 1.2 — Brain integration

### Changes

1. **`core/aria_brain.py`**
   - Replace direct `_llm_call` body with a thin wrapper that constructs an `InferenceRequest` and submits it to `RequestScheduler.submit(...)`.
   - Pick `Priority` from the call site context: voice/Telegram → `VOICE`/`USER_INPUT`; background daemons → `SERVICE`/`BATCH`.
   - Around the LLM call, insert: (a) `context_compressor.compress` if estimated tokens > threshold, (b) post-turn `structured_output.extract_facts` → `kg.add_facts`.
2. **`core/context_builder.py`**
   - Add a `kg_facts_section(user_message: str, limit: int = 8) -> str` helper that renders relevant KG facts into a delimited block.
   - Wire that block into `build_prompt(...)`.
3. **`core/scheduler.py`**
   - Verify `RequestScheduler` is a process-wide singleton; if not, add a `get_scheduler()` accessor and a `start_on_first_use` flag.
4. **`core/exec_history.py`**
   - Ensure structured-output failures are recorded with `kind="structured_output_failure"` so the evolver can pick them up later.

### Risks & mitigations

- **Risk:** double scheduling (a caller bypasses the brain). **Mitigation:** add a debug assertion in `OllamaClient.generate(...)` that logs a warning if no `request_id` header is present. Promote to error in dev only.
- **Risk:** KG injection bloats the prompt. **Mitigation:** cap `kg_facts_section` at ~600 tokens; relevance scored by graph hops + fuzzy match.

### Tests

- New `tests/test_brain_v11_integration.py` with three cases: scheduler routing, KG injection presence, fact harvesting after turn. Marked `@pytest.mark.requires_ollama` for the live calls.

---

## Phase 1.3 — Voice rebuild

### Changes

1. **`voice/speaker.py`**
   - New `KokoroSpeaker` class (CPU). Loads the Kokoro model lazily on first `speak()`.
   - Streaming output: yields PCM frames so the audio pipeline can start playback before TTS finishes.
2. **New `voice/transcriber.py`**
   - Wraps `faster-whisper` with `compute_type="float16"` on ROCm or `int8` on CPU fallback.
   - Exposes `async def transcribe(stream) -> str`.
3. **`voice/listener.py`**
   - Replace ad-hoc VAD with `RealtimeSTT` wrapper.
   - Initialize HTTP clients **inside** `start()`, not at import time, to fix `AsyncLibraryNotFoundError`.
4. **`config.yaml`**
   - New `voice` section: `tts.engine`, `stt.engine`, `stt.model_size`, `stt.compute_type`.

### Sequencing

1. Land `transcriber.py` + tests against a fixture WAV before touching `listener.py`.
2. Land `KokoroSpeaker` behind a feature flag; ship after a 5-minute soak test running concurrently with the Telegram bot.

### Tests

- `tests/test_voice_smoke.py`: synth + recognize a known phrase round-trip.
- `tests/test_event_loop_safety.py`: spawn voice + Telegram + scheduler simultaneously, assert no `AsyncLibraryNotFoundError`.

---

## Phase 1.4 — Browser agent

### Changes

1. **`core/browser_agent.py`**
   - Internal: replace bespoke logic with `browser-use` Agent driven by the local LLM (via the scheduler, `Priority.SERVICE`).
   - Connect Playwright over **CDP** to the user's existing browser profile.
   - Inject our verification hooks at every step: take screenshot, capture URL, log to `exec_history`.
2. **`skills/browser_agent.py`** (CLI shim)
   - Keep argv interface, just route to the new core module.
3. **Safety guard**
   - Add a sensitive-action classifier (Pydantic schema). If the action is destructive, the agent emits a `confirmation_required` event and pauses.

### Tests

- `test_playwright_cdp.py` already exists — extend with an end-to-end "search and screenshot" task that verifies via screenshot diff hash.

---

## Phase 1.5 — Self-optimization

### Components

1. **Failure log replay**
   - `services/dspy_tuner.py`: nightly job. Pulls failure rows from `exec_history`, formats as DSPy `Example`s, runs `MIPROv2` against the current system prompt.
2. **Eval suite**
   - `core/evals/` with held-out fixtures per intent type. A candidate prompt must beat the incumbent on the held-out set by ≥ X% to be promoted.
3. **Versioned prompt store**
   - `core/prompt_versions.py`: SQLite table `(id, name, version, body, created_at, score, in_use)`. `swap(name, version)` is one transaction.
4. **`core/skill_evolver.py`** (GEPA loop)
   - Steps: detect_failure → reflect (LLM @ BATCH) → propose mutation → A/B test (against same eval suite) → promote or discard.

### Cross-cutting

- All optimization runs are `Priority.BATCH`. The scheduler will starve them when user-facing work is hot — that's intentional.
- Every promotion emits a record into a `prompt_changes.log` so the operator can roll back instantly.

---

## Observability

New `aria/diagnostics/__main__.py` aggregates:

```text
[Scheduler] depth=3 avg_wait=0.42s avg_inf=1.91s coalesced=12 timeouts=0
[Verifier] breaker_open=0 last_failure=2026-05-26T12:01Z
[KG] entities=42 edges=87 last_added=2 minutes ago
[Mem0] qdrant_collection=aria points=1422
[Ollama] model=qwen3.5:4b keep_alive=-1 vram_resident=true
[ExecHistory] failures_24h=4 last={browser_task: TimeoutError}
```

Single command, fast to run, used as the gate before declaring any phase done.

---

## Open questions to resolve before / during implementation

1. **Kokoro voice selection.** Default voice id? Configurable per-user via `identity.yaml`?
2. **`browser-use` model.** Does it work usably with qwen3.5:4b, or do we need a tiny tool-calling fine-tune? If the latter, that's its own mini-spec.
3. **DSPy storage.** Where does the optimized prompt store live (SQLite alongside KG, or its own file)? Default to SQLite for now.
4. **Voice activation.** Wake word detection — in-scope here, or its own follow-up spec? Recommend follow-up.
