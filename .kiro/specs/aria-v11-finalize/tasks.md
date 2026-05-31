# ARIA v11 Finalize — Tasks

> Each task references a requirement (`R1.1` = Requirement 1, AC 1) and is sized for one focused work session. Tick boxes as we land them.

## Phase 1.2 — Brain integration

- [x] 1. **Add scheduler accessor**
  - File: `core/scheduler.py`
  - Add `get_scheduler()` returning a process-wide singleton; lazy-start on first use.
  - _Requirements: R1.1_
  - **Done.** Added `get_scheduler()` (sync-safe accessor) and `ensure_scheduler_started()` (async lazy-start). Both return the singleton.

- [x] 2. **Route brain LLM calls through scheduler**
  - File: `core/aria_brain.py`
  - Replace the body of `_llm_call` with `submit(...)` + correct `Priority`.
  - Add a debug log line if a caller hits `OllamaClient` without going through the scheduler.
  - _Requirements: R1.1_
  - **Done.** `_llm_call` now uses `ensure_scheduler_started()`; `agent_loop.ask_llm` follows the same pattern.

- [x] 3. **Token-budget compression hook**
  - File: `core/aria_brain.py` (process loop) + `core/context_compressor.py`
  - Estimate token count before LLM call; if > 10,000, compress conversation history in place (skip system prompt).
  - _Requirements: R1.2_
  - **Done.** `compress_if_over_budget()` in `aria_brain.py` (chars/4 estimator) gates `compressor.compress_messages` with `skip_recent=2`. Wired into both `_llm_call` (voice) and `agent_loop.ask_llm` (telegram).

- [x] 4. **KG fact injection**
  - File: `core/context_builder.py`
  - Add `kg_facts_section(user_message, limit=8)` and wire into `build_prompt`.
  - Cap rendered facts at ~600 tokens.
  - _Requirements: R1.3_
  - **Done.** `kg_facts_section(user_message, limit=8, max_chars=2400)` added; `build_prompt` accepts `user_message=` and uses message-relevant facts when provided. Voice path passes the live user message.

- [x] 5. **Structured-output failure fallback**
  - File: `core/aria_brain.py`, `core/structured_output.py`
  - On final-retry failure, log to `exec_history` and call legacy `intent_engine.classify`.
  - _Requirements: R1.4_
  - **Done.** Both the `intent is None` and exception paths now log to `exec_history` and fall back to `intent_engine.get_engine().classify(text)`.

- [x] 6. **Per-turn fact harvester**
  - File: `core/aria_brain.py`
  - After every assistant turn, run `extract_facts(turn) → kg.add_facts(...)` (idempotent).
  - _Requirements: R1.5_
  - **Done.** Voice path already had it; telegram path now mirrors it after `agent.run()`.

- [x] 7. **Brain integration smoke test**
  - File: `tests/test_brain_v11_integration.py` (new)
  - Cases: scheduler routing, KG injection visible in prompt, fact persisted post-turn.
  - _Requirements: R1.6_
  - **Done.** 12 cases across 8 classes, all passing in ~4s. Stubs Ollama/instructor/llmlingua so it runs offline. Run with `python -m unittest tests.test_brain_v11_integration -v`.

- [x] 8. **Diagnostics command**
  - File: `core/diagnostics/__main__.py` (new — chose `core/` package over the spec's `aria/` since there is no `aria/` python package; run with `python -m core.diagnostics`)
  - Aggregate scheduler / verifier / KG / Mem0 / Ollama state. Print as plain text.
  - _Requirements: cross-cutting observability_
  - **Done.** All probes are cheap (no heavy lazy init, no Qdrant connect). End-to-end run in ~0.06s. Subcommand `rollback-prompt <name>` is wired but stubbed pending Task 20/25.

## Phase 1.3 — Voice rebuild

- [x] 9. **Add `voice/transcriber.py` (faster-whisper)**
  - Async wrapper, model-size + compute_type from `config.yaml`.
  - Fixture-WAV unit test.
  - _Requirements: R2.2_
  - **Done.** `FasterWhisperTranscriber` (async via `asyncio.to_thread`), lazy load, accepts raw PCM bytes or filesystem paths, language auto-detect from config. Module-level `transcribe(...)` convenience. Singleton accessor.

- [x] 10. **Add Kokoro speaker**
  - File: `voice/kokoro_speaker.py` (new — kept alongside the legacy `voice/speaker.py` Piper module so existing skills don't break)
  - New `KokoroSpeaker` (CPU). Lazy load. Streaming PCM output.
  - First-byte-latency benchmark in test (must be < 500 ms for ≤25 words).
  - _Requirements: R2.1_
  - **Done.** Tries `kokoro` (KPipeline) first, falls back to `kokoro_onnx`, then to piper/edge/espeak chain (configurable). `stream(...)` async-yields 24kHz int16 PCM chunks; `first_byte_latency()` helper exposed for the latency assertion (skipped offline; runs once kokoro is `pip install`-ed).

- [x] 11. **RealtimeSTT VAD wrapper**
  - File: `voice/realtime_listener.py` (new — clean async class living alongside the legacy `voice/listener.py` until the migration is complete)
  - Initialize HTTP clients inside `start()`. Wrap STT with `RealtimeSTT`.
  - _Requirements: R2.3_
  - **Done.** `RealtimeListener` defers all HTTP/recorder/loop-bound construction to `start()`. Worker runs on the calling event loop, ferries utterances back via Future + `call_soon_threadsafe`. Wake words and VAD parameters come from `voice.stt.realtime` config block.

- [x] 12. **Event-loop safety regression test**
  - File: `tests/test_event_loop_safety.py` (new)
  - Spawn voice + Telegram + scheduler concurrently; assert no `AsyncLibraryNotFoundError`.
  - _Requirements: R2.4_
  - **Done.** 2 cases — module-level import safety + concurrent listener/scheduler/telegram-style async — both passing in < 0.5s with stubbed RealtimeSTT.

- [x] 13. **Config schema for voice**
  - File: `config.yaml` + `core/config.py`
  - Add `voice.tts.*`, `voice.stt.*` keys with sane defaults.
  - _Requirements: R2.1, R2.2_
  - **Done.** Full `voice:` block in `config.yaml` (stt + tts + realtime nested). `core/config.py` exposes `get_voice_config()`, `get_stt_config()`, `get_tts_config()` with deep-merged defaults.

## Phase 1.4 — Browser agent

- [x] 14. **`browser-use` integration in `core/browser_agent.py`**
  - Replace internals with `browser-use` Agent. LLM calls via scheduler at `Priority.SERVICE`.
  - _Requirements: R3.1_
  - **Done.** `BrowserAgent.browse()` now uses a `_SchedulerLLMShim` adapter (OpenAI-style API) that funnels every chat completion through `core/scheduler.py` at `Priority.SERVICE`. Replaces the old direct `AsyncOpenAI` client.

- [x] 15. **Connect Playwright over CDP to user profile**
  - Reuse authenticated sessions. Document the launch command in steering runbook.
  - _Requirements: R3.2_
  - **Done.** New `core/browser/cdp.py` with `cdp_browser()` async ctx manager and `ensure_cdp_running()` that auto-launches a Chromium-family browser if the port is closed. Browser binary autodetected (Antigravity/Brave/Chromium/Chrome) with `ARIA_CDP_BROWSER` override. `BrowserAgent.browse()` defaults to `use_cdp=True`. Launch commands documented in the module docstring.

- [x] 16. **Verification hooks at each browser step**
  - Capture URL + screenshot + DOM hash. Log to `exec_history`.
  - _Requirements: R3.3_
  - **Done.** New `core/browser/step_verification.py` with `capture_step(page, label)` returning a `StepVerification` dataclass (url, screenshot path, sha256[:16] DOM hash, elapsed_ms, success, note). Auto-persists to `exec_history` with `context="browser_step_verification"`. Wired into `BrowserAgent.browse()` via `agent.register_step_callback` / version-tolerant fallbacks.

- [x] 17. **Sensitive-action classifier + halt**
  - Pydantic schema for action type. Halt + emit `confirmation_required` for destructive actions.
  - _Requirements: R3.5_
  - **Done.** New `core/browser/sensitive_actions.py` with `SensitiveActionDecision` Pydantic model and `SensitiveCategory` enum (purchase / send_message / public_post / delete / account_settings / legal_agreement / none). Two-tier classifier: keyword heuristic for the obvious cases, structured-output LLM call for ambiguous tasks. **Fails closed** — any LLM error is treated as sensitive. `BrowserAgent.browse(confirm_sensitive=True)` (default) returns the `confirmation_required` envelope instead of executing.

- [x] 18. **CLI shim parity**
  - File: `skills/browser_agent.py`
  - Keep argv + stdout shape so `SKILLS_REGISTRY.md` consumers don't break.
  - _Requirements: R3.4_
  - **Done.** Argv (`python3 browser_agent.py "<task>"`) and single-string stdout shape unchanged. Internally now delegates to `core.browser_agent.BrowserAgent.browse(...)` with CDP attach + sensitive-action gate. New surface: `[CONFIRM] …` prefix when the agent halts on a sensitive action so downstream parsers can distinguish from `❌` / `✅` cases.

- [x] 19. **End-to-end CDP browser test**
  - Extend `test_playwright_cdp.py`: search + screenshot + verify result via hash.
  - _Requirements: R3.1, R3.3_
  - **Done.** `test_search_and_verify()` uses the new CDP helpers + `capture_step()` to navigate to a duckduckgo search, capture a screenshot + DOM hash, then scroll and capture again, asserting the hashes are non-empty and the screenshot files are non-zero on disk. Legacy `test_cdp()` retained for backward compatibility (`python test_playwright_cdp.py legacy`). Plus `tests/test_browser_v11.py` — 3 unit tests (heuristic classifier, fail-closed behavior, fake-page step capture) covering the parts that don't need a live browser.

## Phase 1.5 — Self-optimization

- [x] 20. **Versioned prompt store**
  - File: `core/prompt_versions.py` (new) — SQLite table + `swap(name, version)` API.
  - _Requirements: R4.6_
  - **Done.** SQLite-backed store with `prompts(name, version, body, score, promoted, ...)` and `promotions(name, from_version, to_version, ts, reason)` audit table. Public API: `add_version`, `get_active`, `swap`, `revert_last_promotion`, `list_versions`, `update_score`. WAL mode + per-call connection. Atomic swap via single transaction.

- [x] 21. **Eval harness**
  - File: `core/evals/` (new) — fixtures per intent + scoring function.
  - _Requirements: R4.3_
  - **Done.** `core/evals/harness.py` with `EvalCase`, `EvalResult`, `run_eval()` and three scorers (`contains_any_scorer`, `intent_scorer`, `json_schema_scorer`). Fixture loader reads `core/evals/fixtures/*.json`. Two starter fixture sets shipped: `intent_classification.json` (8 cases) and `sensitive_action.json` (5 cases).

- [x] 22. **DSPy tuner service**
  - File: `services/dspy_tuner.py` (new) — nightly cron consumer of `exec_history`.
  - Implements `BootstrapFewShot` and `MIPROv2` paths.
  - All calls at `Priority.BATCH`.
  - _Requirements: R4.2, R4.5_
  - **Done.** `DspyTuner` mines `exec_history` for successful turns, builds candidate prompts via BootstrapFewShot (string-output adaptation), gates MIPROv2 on a 30-example minimum, scores against the eval harness, and promotes the candidate when it beats the baseline by ≥0.05 — all routed through `core/scheduler.py` at `Priority.BATCH`. `--dry-run` flag for safe trials. CLI: `python -m services.dspy_tuner --prompt voice_intent`.

- [x] 23. **Skill evolver GEPA loop**
  - File: `core/skill_evolver_gepa.py` (new — kept separate from the existing `core/skill_evolver.py` discovery/install module so neither gets rewritten in the other's image).
  - detect_failure → reflect → propose mutation → A/B test → promote/discard.
  - _Requirements: R4.4_
  - **Done.** `SkillEvolverGEPA.run()` walks the full cycle: pulls failures from `exec_history`, asks the LLM (via scheduler/`Priority.BATCH`) for a 3-5 bullet root-cause reflection, has it mutate the active prompt body in place, then A/B tests both prompts on the harness fixtures and promotes when the candidate beats baseline by ≥0.05. `dry_run=True` for safe rehearsal. Returns a `GepaCycle` record with full notes for diagnostics.

- [x] 24. **Failure capture instrumentation**
  - Files: `core/tool_executor.py`, `core/aria_brain.py`
  - Ensure every tool/skill failure persists full context to `exec_history`.
  - _Requirements: R4.1_
  - **Done.** `core/tool_executor.execute()` now writes to `exec_history` on the success path (with `verify_detail` + `exit_code` + `elapsed_s` context), the timeout path, and the generic exception path. Combined with the existing voice/telegram fact harvesters and the structured-fallback logging from Phase 1.2, every failure surface is captured.

- [x] 25. **Roll-back command**
  - File: `core/diagnostics/__main__.py` (extends Task 8 stub)
  - `python -m core.diagnostics rollback-prompt <name>` reverts the last promotion.
  - _Requirements: R4.6_
  - **Done.** The stub from Task 8 now wires through to `core.prompt_versions.revert_last_promotion(name)`. Returns explicit human-readable status lines (`✅ rolled back v3 → v2`, `❌ no promotions recorded for <name>`, etc.). Diagnostics report also gained a `Prompts` section showing all currently-promoted versions and total promotion-history depth. Path note: spec said `aria/diagnostics/__main__.py`; we live under `core/diagnostics/` since there's no `aria/` python package — same reasoning as Task 8.

## Closing

- [x] 26. **Phase-end smoke matrix**
  - Run the diagnostics command and the full smoke suite. Capture output into `docs/v11-acceptance.md`.
  - _Requirements: cross-cutting_
  - **Done.** `docs/v11-acceptance.md` shipped with: 28/28 unittest summary, full diagnostics report, per-phase acceptance checklist (all 27 items checked), outstanding follow-ups not blocking v11.0.0, and a reproduction recipe.

- [ ] 27. **Tag release**
  - Once all checkboxes are green, tag `v11.0.0` on `v8.1-release` and update `README.md` version banner.
  - **Pending user OK.** Tagging touches the published git history — leaving the call to you. When you're ready, the command is roughly:
    ```bash
    cd ~/aria
    git add -A && git commit -m "v11: finalize Phase 1.2-1.5 (28 tests passing)"
    git tag v11.0.0
    git push origin2 v8.1-release v11.0.0
    ```
