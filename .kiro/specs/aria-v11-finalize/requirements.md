# ARIA v11 Finalize — Requirements

## Introduction

ARIA Stages 0 + 0.5 are complete. The v11 foundation (verification engine, priority scheduler, structured-output Pydantic layer, SQLite knowledge graph, Mem0 + Qdrant tiered memory, LLMLingua-2 context compressor, Brain v11 routing) is in place. This spec covers the remaining work to take v11 from "foundation built" to "fully integrated, voice-capable, browser-capable, self-improving production agent" within the documented hardware constraints.

## Hard constraints (apply to every requirement)

- Single LLM resident at any time (8 GB VRAM shared with desktop).
- 16 GB RAM ceiling for all background processes combined.
- All LLM inference funneled through `core/scheduler.py` (`Semaphore(1)`).
- All LLM-derived structured data passes through `core/structured_output.py`.
- All execution claims must be backed by `core/verification.py` checks.
- No new always-on background process may exceed ~150 MB RSS.

---

## Requirement 1 — Brain integration completeness (Phase 1.2)

**User story.** As the operator of ARIA, I want the Brain orchestrator to use the full v11 stack (scheduler-gated LLM calls, KG-injected facts, automatic context compression) so that every conversation turn is fact-aware and resource-safe.

### Acceptance criteria (EARS)

1. WHEN the brain processes a turn, THE SYSTEM SHALL submit every LLM call through `RequestScheduler.submit(...)` with a correctly tagged `Priority` (`VOICE`, `USER_INPUT`, `SERVICE`, or `BATCH`).
2. WHEN the assembled context approaches the configurable threshold (default 10,000 tokens) of the model context window, THE SYSTEM SHALL invoke `ContextCompressor.compress(...)` on the conversation history before the next LLM call.
3. WHEN building the system prompt, THE SYSTEM SHALL inject the top-N facts returned by `KnowledgeGraph.query_relevant(user_message, limit=N)` (default N=8) into a clearly marked section of the prompt.
4. IF a structured-output call fails after retries, THE SYSTEM SHALL fall back to the legacy regex intent engine and log the failure to `exec_history`.
5. WHEN a voice/CLI/Telegram turn completes, THE SYSTEM SHALL run the structured fact extractor against the turn and persist new edges to the SQLite KG (idempotent on duplicates).
6. END-TO-END SMOKE TESTS SHALL pass for all three input channels (CLI, Telegram, voice) against a live Ollama daemon and confirm criteria 1–5.

---

## Requirement 2 — Voice pipeline rebuild (Phase 1.3)

**User story.** As a user, I want sub-second voice responsiveness with offline TTS and accurate STT so that ARIA feels natural to talk to without thrashing my GPU.

### Acceptance criteria (EARS)

1. WHEN the system speaks, THE TTS BACKEND SHALL be Kokoro running on CPU (no VRAM consumption) and THE FIRST AUDIO BYTE SHALL appear within 500 ms of `speak(...)` being called for sentences ≤ 25 words.
2. WHEN the system listens, THE STT BACKEND SHALL be `faster-whisper` (ROCm-enabled) using the `small` or `medium` model, configurable via `config.yaml`.
3. WHEN a microphone stream is active, REAL-TIME VAD SHALL be handled by `RealtimeSTT` such that no speech segment longer than 200 ms is dropped under normal desktop noise.
4. WHEN voice runs concurrently with the Telegram bot or a background skill, THERE SHALL BE NO `AsyncLibraryNotFoundError` and no event-loop deadlocks (regression test required).
5. THE VOICE PIPELINE SHALL not require GPU access for TTS; STT MAY use the GPU but MUST release VRAM between utterances or pin a small model that does not exceed 1.2 GB VRAM.

---

## Requirement 3 — AI browser agent (Phase 1.4)

**User story.** As a user, I want ARIA to drive a real browser session (with my login state) to complete autonomous web tasks reliably.

### Acceptance criteria (EARS)

1. WHEN the user issues a `browser_task` intent, THE SYSTEM SHALL dispatch to a `browser-use`-backed agent in `core/browser_agent.py` driven by Playwright.
2. THE BROWSER AGENT SHALL connect to an existing user-profile browser via CDP (no new disposable profile by default) so that authenticated sessions are reused.
3. WHEN the browser agent runs, IT SHALL emit progress events that flow into the `exec_history` and the verification engine such that "task complete" claims are evidence-backed (a final URL match, DOM check, or screenshot).
4. THE PUBLIC CLI ENTRYPOINT (`python3 ~/aria/skills/browser_agent.py "task"`) SHALL remain compatible so that `SKILLS_REGISTRY.md` and downstream callers do not break.
5. THE BROWSER AGENT SHALL fail safe: if the LLM proposes destructive actions (account deletion, payment, mass-message), it SHALL halt and request explicit user confirmation through the active channel.

---

## Requirement 4 — Self-optimization loop (Phase 1.5)

**User story.** As the operator, I want ARIA to automatically learn from its own failures so that prompt and skill quality improves without me hand-tuning.

### Acceptance criteria (EARS)

1. WHEN any skill or tool call fails, THE FAILURE SHALL be persisted with full context (input, output, error, prompt snapshot) to `exec_history`.
2. THE DSPy TUNING PIPELINE SHALL run on a configurable schedule (default: nightly) using `BootstrapFewShot` and/or `MIPROv2` against the failure log, producing optimized prompts that REPLACE the relevant system instructions only after passing an eval suite.
3. THE EVAL SUITE SHALL be defined in code (not just metrics) and SHALL refuse promotion of any candidate prompt that regresses against the previous best on the held-out set.
4. THE SKILL EVOLVER (`core/skill_evolver.py`) SHALL implement the GEPA-inspired loop: parse failure → reflect in natural language → propose a prompt mutation → A/B test → keep the winner.
5. ALL SELF-OPTIMIZATION LLM CALLS SHALL run at `Priority.BATCH` so that they never preempt user-facing work.
6. THE SYSTEM SHALL maintain a versioned history of system prompts so that any regression can be rolled back in one command.

---

## Cross-cutting requirement — Observability

THE SYSTEM SHALL expose a single command (e.g. `python -m aria.diagnostics`) that prints: scheduler queue depth + metrics, verification engine breaker state, KG entity/edge counts, Mem0 collection size, last 5 failures, current Ollama model + keep-alive state. This is required before any of the above phases is considered "done".
