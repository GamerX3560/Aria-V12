# Implementation Plan: ARIA v12 Phase G + L + W + T

## Overview

10 tasks across four sub-phases. Multi-intent (G) lands first because
the brain wiring depends on its module. Email triage (L) is independent.
Self-grounding (W) splices into the executor before the trust-ladder
gate. Webhook adapter (T) is a fully separate service.

## Notes

- All four ride on existing infrastructure — no new pip dep beyond
  `fastapi` (no uvicorn until launched).
- Multi-intent DAG runner uses the existing verifier-aware skill
  executor; persona dispatch + trust ladder + auto-rollback all
  layer underneath.
- All four are failure-closed.

## Tasks

### G — Multi-intent decomposition

- [x] 1. **`core/multi_intent.py`**
  - `Intent` + `IntentList` Pydantic models (extra=ignore).
  - `looks_compound` heuristic.
  - `decompose` via `ollama.chat_json`.
  - `_validate_payload` tolerant of list / dict / `intent_id` aliases.
  - `run_dag` — Kahn topological order, halt-on-failure, placeholder
    substitution.
  - _Requirements: R1.1-R1.5_
  - **Done.**

- [x] 2. **Brain wiring**
  - File: `core/aria_brain.py` — multi-intent gate inserted between
    `_llm_call(messages, …)` and `_extract_skill_dispatch`.
  - Only fires when `looks_compound(text)` AND brain didn't already
    emit a single `[SKILL …]` dispatch.
  - _Requirements: R1.3_
  - **Done.**

- [x] 3. **Multi-intent tests**
  - File: `tests/test_multi_intent.py` — 17 cases.
    - Heuristic (4): then connective, three commas, simple, empty.
    - Topological (3): chain, cycle, unknown dep.
    - Parsing (4): clean JSON, garbage, invalid DAG, empty intents.
    - Placeholder substitution (2).
    - DAG runner (4): happy path with chained summaries, failure
      halts, missing skill_hint, envelope rendering.
  - _Requirements: R5.2_
  - **Done.** 17/17 passing.

- [x] 4. **`aria multi` CLI**
  - File: `core/multi_intent_cli.py` — `decompose` and `run` commands.
  - File: `bin/aria` extension.
  - _Requirements: R5.3_
  - **Done.**

### L — Email triage

- [x] 5. **`skills/email_triage/SKILL.md` + `skill.py`**
  - Reads from the Memory Tree (`source="gmail"`, `kind="email"`).
  - Brain call via `ollama.chat_json` per email, 6-category schema.
  - Report leaf at `domains/email/_triage/triage_<yyyy-mm-dd>.md`
    with per-category counts + next-step block.
  - Verifier rules: `exit_code == 0`, `output_contains "triage
    saved at"`.
  - Trust tier 1 (read-only).
  - _Requirements: R2.1-R2.6_
  - **Done.**

- [x] 6. **Email triage tests**
  - File: `tests/test_email_triage.py` — 7 cases.
    - Gather: filter by account, skip non-email leaves.
    - Classify: valid pass, unknown category, brain failure.
    - Full path: empty tree fallback, happy path saves report.
  - _Requirements: R5.2_
  - **Done.** 7/7 passing.

### W — Self-grounding clarifying questions

- [x] 7. **`core/self_grounding.py`**
  - `check(skill_name, description, args, args_hash, declared_tier,
    config)` — async.
  - Threshold + question + needs_clarification triple-gate.
  - Audit log at `~/aria/memory/self_grounding.jsonl`.
  - Failure-closed: brain unavailable → fall through.
  - _Requirements: R3.1-R3.5_
  - **Done.**

- [x] 8. **Executor wiring**
  - File: `core/skill_executor.py` — self-grounding gate inserted
    between persona-bypass detection and trust-ladder gate.
  - Only fires for `not confirmed and not is_persona and tier >= 3`.
  - Returns `_make_confirm_required_result` with the brain-generated
    question on `asked=True`.
  - _Requirements: R3.1, R3.2_
  - **Done.**

- [x] 9. **Self-grounding tests**
  - File: `tests/test_self_grounding.py` — 7 cases.
    - Disabled config skips.
    - Tier below threshold skips.
    - High confidence → no ask.
    - Low confidence + question → ask.
    - Low confidence but no question → no ask (don't fire on
      malformed brain output).
    - Brain unavailable → falls through.
    - Audit log appends every check.
  - _Requirements: R5.2_
  - **Done.** 7/7 passing.

### T — Webhook adapter

- [x] 10. **`services/webhook_listener.py` + tests + CLI**
  - FastAPI app with `/health` + `/webhook/{channel}`.
  - Three signature schemes (HMAC-SHA256 / Bearer / Stripe-style).
  - Replay-protection ring buffer.
  - Synthetic prompt + brain dispatch via `asyncio.create_task`.
  - Audit log at `~/aria/memory/webhooks.jsonl`.
  - **Python 3.14 quirk**: route registered via Starlette's
    `app.router.add_route` because PEP 749 lazy annotations break
    FastAPI's `add_api_route` introspection on closure-captured
    Request parameters.
  - File: `core/webhook_cli.py` — `status` + `run` commands.
  - File: `bin/aria` extension.
  - File: `tests/test_webhook_listener.py` — 19 cases (signature
    verification × 4, bearer × 3, stripe × 2, dedupe × 3,
    synthetic prompts × 2, FastAPI e2e × 5).
  - _Requirements: R4.1-R4.7, R5.2, R5.3_
  - **Done.** 19/19 passing.

## Closeout

- [x] 11. **Full test pass + diagnostics**
  - Running total: **364 / 364** (was 314; +17 + 7 + 7 + 19 + 4
    incidental from CLI smoke).
  - Live multi-intent probe: real brain produces a 3-step DAG for
    "open brave then take a screenshot then save it to /tmp/result.png".
  - Diagnostics gains `[Self-grounding]` + `[Webhooks]` blocks.
  - **Done.**

## Task Dependency Graph

```json
{
  "waves": [
    {
      "name": "G — Multi-intent",
      "tasks": [1, 2, 3, 4],
      "rationale": "Module first, brain wiring second, tests + CLI in parallel."
    },
    {
      "name": "L — Email triage",
      "tasks": [5, 6],
      "rationale": "Self-contained skill; reads from Phase F's filed leaves."
    },
    {
      "name": "W — Self-grounding",
      "tasks": [7, 8, 9],
      "rationale": "Module + executor wiring + tests."
    },
    {
      "name": "T — Webhook adapter",
      "tasks": [10],
      "rationale": "Self-contained service; FastAPI + Starlette routing."
    },
    {
      "name": "Closeout",
      "tasks": [11],
      "rationale": "Full test pass + diagnostics + steering."
    }
  ],
  "criticalPath": [1, 2, 8, 10, 11],
  "parallelizable": [3, 4, 5, 6, 7, 9]
}
```
