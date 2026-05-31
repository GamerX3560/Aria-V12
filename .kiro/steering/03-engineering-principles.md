---
inclusion: always
---

# Engineering Principles

These are the non-negotiable rules for every change in this repo.

## 1. Verification before claims

If a tool, command, or change has not been **executed and observed** in this session, it is not "done". Use `core/verification.py` patterns (process / file / service checks) for runtime claims. Never write "the browser opens" without a `pgrep` or equivalent confirmation.

When implementing features, write the verification path **before** the success path.

## 2. Schemas everywhere LLM output flows

Any LLM output that becomes structured data flows through Pydantic via `core/structured_output.py`. Do not regex-parse model output. If a new structured shape is needed, add a schema there with a doctest-quality docstring.

## 3. Single LLM, one queue

All LLM calls go through `core/scheduler.py`. Never call `ollama_client` directly from a background daemon. Tag the priority correctly:

- `VOICE` — user is speaking, blocking on response
- `USER_INPUT` — Telegram / CLI typed input
- `SERVICE` — background skill, polling, heartbeat
- `BATCH` — self-improvement, evolver, deep research

## 4. Async-first, event-loop-aware

The codebase is async-first. Respect:

- Telegram + `nest_asyncio` — don't restructure the loop.
- HTTP clients (httpx / aiohttp) must be created **after** the event loop is running.
- Voice listener has a known `AsyncLibraryNotFoundError` if HTTP clients init too early.
- Long-running CPU work goes in `asyncio.to_thread` or a `ProcessPoolExecutor`. Never block the loop.

## 5. Hot-reload safety

Skill engine uses `importlib`. Always call `invalidate_caches()` before reload. Do not cache module references across reloads.

## 6. Failure → reflection → mutation

When a skill or tool fails, log the trace into the exec history (`core/exec_history.py`). The skill evolver consumes these as training signal. Do not silently swallow exceptions.

## 7. Memory hygiene

- New facts go into the SQLite KG via the structured `ConversationFact` schema (not Mem0's native extractor).
- Mem0 vector recall is fine for fuzzy retrieval; KG is the source of truth.
- Long histories must be compressed via `context_compressor.py` when active context > ~10k tokens.

## 8. Token frugality

- Don't read the whole repo. Use `.kiro/steering/02-architecture-map.md` and `router.py` as the index.
- Read targeted files. Use `readCode` (signatures only) for files > 10k chars unless you need a specific symbol.
- Long sessions: compact proactively.

## 9. Tests that match the runtime

If you add behavior that depends on Ollama, verification, or the scheduler, the test must run against the **live local stack** (Ollama daemon, Qdrant) — there is no cloud fallback. Mark heavy tests with `@pytest.mark.slow` so the smoke suite stays fast.

## 10. No silent destructive ops

Never `rm -rf`, drop tables, force-push, or rewrite git history without explicit confirmation in the chat. The user runs this on their personal machine.
