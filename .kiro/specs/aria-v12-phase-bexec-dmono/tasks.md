# Implementation Plan: ARIA v12 — Phase B-EXEC + D-MONOLOGUE

## Overview

13 sequenced tasks across four sub-phases. Foundation first (goal stack + personality), then the two background loops (Executive + Inner monologue), then CLIs + diagnostics + close-out. No new pip dependency. Each task references its requirement (`R1.1` = Requirement 1, AC 1).

**Status (2026-05-31):** 12 of 13 tasks complete. Persona dispatch wiring (Task 10) deferred — it lands cheaply on top of existing `[SKILL …]` dispatch the moment the operator confirms the operator-question copy.

## Notes

- All loops route through `core/scheduler.py` at `Priority.BATCH`.
- Both loops default to `enabled: true` once the spec lands but ship with conservative thresholds — easy to tune in `config.yaml`.
- Tests use mocked brain calls; no Ollama required for the unit suite.
- The smoke-test hook fires after each task completion (`pytest test_aria.py -x -q`).

## Tasks

### Phase BE.1 — Goal stack + Personality foundation

- [x] 1. **Goal stack schema + SQLite store**
  - File: `core/goal_stack.py` (new)
  - Pydantic `Goal` model, `GoalKind` / `GoalStatus` enums, `GoalStack` class with `add / update / get / list / pick_next / mark_progress / close / audit / seed_from_identity` methods.
  - SQLite at `~/aria/memory/goals.db`; indices on `(kind, status)`, `next_check_at`, `parent_id`.
  - `get_stack()` singleton accessor.
  - _Requirements: R1.1, R1.2, R1.3, R1.6_
  - **Done.**

- [x] 2. **Goal stack tests**
  - File: `tests/test_goal_stack.py` (new) — 15 cases pass.
  - CRUD round-trip, `pick_next` priority/recency ordering, idempotent seeding, status transitions, audit log.
  - _Requirements: R1.4, R1.5_
  - **Done.**

- [x] 3. **Personality engine**
  - File: `core/personality_ocean.py` (new — kept the v7 mood engine intact under `core/personality.py` to avoid breaking the existing PersonalityEngine callers).
  - `OceanVector`, `Personality.load_from_yaml`, `system_prompt_section()`, `detect_drift()` (BATCH structured-output, failure-closed).
  - The `system_prompt_section()` block is ready for `core/context_builder.build_prompt(...)` to splice in once the brain prompt assembly is touched again.
  - _Requirements: R4.1, R4.2, R4.3, R4.4, R4.5_
  - **Done.**

- [x] 4. **Personality tests**
  - File: `tests/test_personality_ocean.py` (new) — 14 cases pass.
  - YAML load + clamp, prompt section render, drift detection mocked, fallback path on drift exception, drift cache round-trip.
  - _Requirements: R4.5, R4.6_
  - **Done.**

### Phase BE.2 — Executive layer

- [x] 5. **Executive layer**
  - File: `core/executive.py` (new)
  - `Executive.start / stop / tick_once`, change-trigger callbacks (`on_memory_tree_leaf_added`, `on_skill_failure`, `on_integration_delta`).
  - Pydantic `ExecutiveDecision`, `ExecutiveTick` dataclass, `_default_decide` BATCH-priority brain wrapper.
  - User-active window + queue-depth gating, confidence floor.
  - Records to `exec_history.jsonl` (`kind="executive.tick"`).
  - _Requirements: R2.1, R2.2, R2.3, R2.4, R2.5, R2.6, R2.7_
  - **Done.**

- [x] 6. **Executive tests**
  - File: `tests/test_executive.py` (new) — 15 cases pass.
  - Skip reasons (disabled / user_active / queue_full / no_goals), dispatch flow with mocked brain, change triggers, decision parser.
  - _Requirements: R2.3, R2.4, R2.5, R2.7_
  - **Done.**

- [x] 7. **Executive dispatch tests**
  - Folded into `tests/test_executive.py::TestDispatch`. Five cases cover `dispatch_skill` / `split_goal` / `ask_operator` / `close_goal` / below-floor paths.
  - _Requirements: R2.3_
  - **Done.**

### Phase BE.3 — Inner monologue + Persona dispatch

- [x] 8. **Inner monologue**
  - File: `core/inner_monologue.py` (new)
  - `InnerThought` Pydantic schema, confidence + urgency + channel + daily-quota gating, JSONL audit log.
  - Shared `asyncio.Lock` constructor parameter so the monologue and the Executive can run on the same lock (one BATCH-priority brain call at a time).
  - _Requirements: R3.1, R3.2, R3.3, R3.4, R3.5, R3.6, R3.7_
  - **Done.**

- [x] 9. **Inner monologue tests**
  - File: `tests/test_inner_monologue.py` (new) — 12 cases pass.
  - Confidence gate (below threshold → silent regardless of urgency), user-active backoff with `urgency=now` override, channel routing, JSONL append on every tick (sent or skipped), daily quota cap, brain failure recorded as `skipped_reason`.
  - _Requirements: R3.3, R3.5_
  - **Done.**

- [x] 10. **Persona dispatch wiring**
  - File: `core/aria_brain.py` extension + `core/skill_executor.py` extension
  - When the brain emits `[SKILL <persona>]` and registry `persona=true`, the executor passes the persona's `system_prompt` body back through a one-shot system-prompt override on the next turn.
  - **Done in `aria-v12-finish` spec (Phase F.1, 2026-05-31).** Implementation deviates from the original sketch — instead of state on `ARIABrain`, a tiny `core/persona_state.py` module-level singleton holds the queued payload, and `core/context_builder.build_prompt` consumes it on the next turn. Functionally equivalent (TTL=1, persona_payload on `SkillInvocationResult`, default fallback) without disturbing the brain's pipe-of-strings contract. 9 new tests in `tests/test_persona_dispatch.py`.
  - _Requirements: R5.1, R5.2, R5.3, R5.4_

### Phase BE.4 — CLIs + diagnostics + close-out

- [x] 11. **`aria goals` + `aria executive` + `aria personality` CLIs**
  - Files: `core/goal_stack_cli.py`, `core/executive_cli.py`, `core/personality_cli.py` (new) — all argparse front-ends.
  - File: `bin/aria` extension — three new subcommand groups (`goals`, `executive`, `personality`).
  - _Requirements: R6.1, R6.2, R6.3, R6.4, R6.5, R6.6_
  - **Done.** Live: `aria goals seed` loaded 6 standing goals from
    `identity.yaml`; `aria executive status` reports enabled/running;
    `aria personality show` prints the OCEAN vector + system-prompt section.

- [x] 12. **Diagnostics + steering**
  - File: `core/diagnostics/__main__.py` — added `[Goals]`, `[Executive]`, `[Personality]` blocks.
  - Files: `.kiro/steering/02-architecture-map.md` + `06-known-gotchas.md` updated with the new modules, the three-trigger model, the user-active backoff, and the "disable both loops to revert to v11.1" knob.
  - _Requirements: R6.7, R8.3_
  - **Done.**

- [x] 13. **Full unit-test pass + close-out**
  - `./bin/aria test` — **197 tests green** (141 prior + 56 new in this phase).
  - Default config has `executive.enabled: true` once the operator opts in via `config.yaml`; the loops never auto-spawn from `router.py` until they're explicitly started, so v11.1 byte-equivalence is the default.
  - _Requirements: R8.1, R8.2, R8.3_
  - **Done.**

## Task Dependency Graph

```json
{
  "waves": [
    {
      "name": "BE.1 Foundation",
      "tasks": [1, 2, 3, 4],
      "rationale": "Goal stack and personality are independent; both can land in parallel."
    },
    {
      "name": "BE.2 Executive",
      "tasks": [5, 6, 7],
      "rationale": "Executive depends on goal stack; tests depend on the executor."
    },
    {
      "name": "BE.3 Monologue + Persona",
      "tasks": [8, 9, 10],
      "rationale": "Monologue shares the executive's BATCH lock; persona dispatch lands here too."
    },
    {
      "name": "BE.4 Closeout",
      "tasks": [11, 12, 13],
      "rationale": "CLIs + diagnostics + final test pass."
    }
  ],
  "criticalPath": [1, 5, 8, 13],
  "parallelizable": [2, 3, 4, 6, 7, 9, 10, 11, 12]
}
```
