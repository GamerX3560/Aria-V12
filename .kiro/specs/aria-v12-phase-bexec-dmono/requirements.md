# Requirements Document

ARIA v12 — Phase B-EXEC + D-MONOLOGUE — Executive layer, Goal stack, Inner monologue, Personality engine

## Introduction

After Phase B (skill folders + verifier contract + trust ladder), ARIA still **waits for prompts**. The Director persona has nothing to dispatch when no user message arrives. Memory Tree (Phase C) will fill the tree with signal but won't make the brain *use* that signal between prompts. The five-pillar v12 vision (Knowing / Seeing / **Thinking** / Acting / Improving / Presenting) needs the Thinking pillar to ship before any of the user-facing features feel "alive".

This spec covers the smallest set of components that turn ARIA from task-runner into persistent intelligence:

* a **goal stack** (`core/goal_stack.py`) holding standing / short-term / atomic goals in SQLite, queryable by priority and freshness;
* an **executive layer** (`core/executive.py`) that wakes on the three proactive triggers (Time / Change / Message) per [proactiveagents.dev], picks one goal off the stack per tick, dispatches a single skill or persona at BATCH priority, and never blocks user-facing turns;
* an **inner monologue** (`core/inner_monologue.py`) that polls the brain at low cadence asking "anything to say right now?" with a Pydantic-gated `InnerThought` (urgency / channel / confidence) — closes the proactive-speech gap shown in [arXiv:2501.00383];
* a **personality engine** (`core/personality.py`) extension that injects the operator-set OCEAN trait vector into every system prompt and runs an anti-drift check every N turns;
* a **persona dispatch** in the brain so when `[SKILL <persona> …]` fires the persona's `system_prompt` body and `retrieval_slice` actually shape the next reply.

The phase ships two CLIs (`aria goals …`, `aria executive …`) and a `[Goals]` block in `aria diagnostics`. No new pip dependency. No new always-on background process beyond ~50 MB RSS.

## Hard constraints

* **Local-first.** Every Executive tick must work with Ollama down (status = "skipped: ollama unreachable"). No cloud calls.
* **Scheduler discipline.** Every LLM call from the Executive / inner monologue routes through `core/scheduler.py` at `Priority.BATCH`. Never preempts VOICE / USER_INPUT / SERVICE.
* **No second LLM resident.** Reuses the same `aria-qwen` runner.
* **Backward compatibility.** With the Executive disabled (`config.executive.enabled: false`), the brain behaves exactly as v11.1.
* **Persisted state.** Goal stack, inner-thought log, and trust ladder all live in SQLite under `~/aria/memory/` so a restart loses nothing.
* **Observability.** Every Executive tick records to `exec_history.jsonl` with `kind="executive.tick"` so the self-improvement daemon can study what we did.
* **Failure-closed personality.** If the OCEAN drift check fails, the brain falls back to the v11 system prompt rather than producing a degraded reply.

## Glossary

* **Goal stack** — three-level SQLite store (`standing`, `short_term`, `atomic`) with priority + recency + confidence + parent-id columns.
* **Executive tick** — one async iteration: pick top goal, decide action, dispatch through brain or skill executor, record outcome.
* **Inner thought** — Pydantic schema `{has_thought, urgency, channel, confidence, body, reasoning, references}` produced by a low-priority LLM call.
* **Confidence gate** — only thoughts with `confidence >= threshold` (default 0.7) get sent to the operator.
* **OCEAN vector** — five floats `(O, C, E, A, N)` in `[0, 1]` (Big Five personality model) stored in `identity.yaml` under `personality.ocean`.
* **Anti-drift check** — periodic (default every 12 turns) lightweight LLM call comparing the recent reply tone to the declared OCEAN vector, signaling drift when divergent.
* **Three-trigger surface** (per proactiveagents.dev): **Time** (Executive heartbeat + sleep cycle), **Change** (Memory Tree leaf added, integration delta), **Message** (existing Telegram / voice / CLI input).
* **Operator** — Mangesh, the user of this ARIA instance.

## Requirements

### Requirement 1: Goal stack schema and SQLite store

**User Story:** As ARIA's Executive layer, I want a persistent three-tier goal store I can query in milliseconds so the operator's life direction informs every tick — and any restart restores the queue intact.

#### Acceptance Criteria

1. `core/goal_stack.py` SHALL expose a `GoalStack` class backed by SQLite at `~/aria/memory/goals.db`.
2. THE STORE SHALL have one `goals` table with columns: `id`, `kind` ∈ {`standing`, `short_term`, `atomic`}, `title`, `description`, `parent_id`, `priority` (int 1..5), `confidence` (float 0..1), `status` ∈ {`open`, `paused`, `done`, `dropped`}, `created_at`, `updated_at`, `next_check_at`, `last_progress_at`, `success_metric`, `evidence_links` (JSON array of memory-tree paths).
3. THE STORE SHALL expose `add(...)`, `update(...)`, `pick_next(kind=...)`, `descendants(parent_id)`, `mark_progress(id, note)`, `close(id, status)`, `audit(limit)` methods.
4. `pick_next` SHALL choose the open goal with the highest `priority * recency_decay` where `recency_decay = exp(-(now - last_progress_at) / tau)` and `tau` is configurable (default 7 days).
5. WHEN `identity.yaml` declares `goals.standing: [...]`, the store SHALL idempotently seed those entries on first walk.
6. ALL state SHALL survive process restart; closing a goal SHALL be append-only via the `status` field, not a row delete.

### Requirement 2: Executive layer (Time + Change triggers)

**User Story:** As the operator, I want ARIA to make autonomous decisions between my prompts — surfacing things I'd want to know, drafting things I'd want to do — without getting in my way during real work.

#### Acceptance Criteria

1. `core/executive.py` SHALL expose a `class Executive` with `start()`, `stop()`, `tick_once()`, `metrics()` methods.
2. `start()` SHALL spawn an `asyncio.Task` that calls `tick_once()` every `config.executive.tick_seconds` (default `60`) until `stop()` is called.
3. EACH TICK SHALL: (a) pick a goal via `GoalStack.pick_next`, (b) call the brain at `Priority.BATCH` with a structured-output schema describing what to do (`ExecutiveDecision`), (c) dispatch the decision through `core/skill_executor.invoke` if it specifies a skill, (d) record the tick outcome to `exec_history` with `kind="executive.tick"`.
4. THE TICK SHALL skip silently if the scheduler queue depth exceeds `config.executive.queue_threshold` (default `3`) or if the brain has handled a VOICE / USER_INPUT turn within the last `config.executive.user_active_window_s` seconds (default `120`).
5. `tick_once()` SHALL return an `ExecutiveTick` dataclass with `started_at`, `goal_id`, `decision`, `dispatched_skill`, `verified`, `elapsed_ms`, `notes`. Tests SHALL exercise this without Ollama by patching the brain call.
6. THE EXECUTIVE SHALL emit Change-trigger callbacks: `on_memory_tree_leaf_added`, `on_integration_delta`, `on_skill_failure`. Each callback SHALL enqueue a follow-up goal of `kind=short_term` and `next_check_at=now+30s` so the next tick picks it up.
7. WHEN `config.executive.enabled` is `false`, the Executive SHALL not start. `aria executive status` SHALL report this state.

### Requirement 3: Inner monologue (proactive speech gate)

**User Story:** As the operator, I want ARIA to speak first when she has something genuinely worth saying — not on a fixed schedule, not as notification spam.

#### Acceptance Criteria

1. `core/inner_monologue.py` SHALL expose a `class InnerMonologue` with the same `start() / stop() / tick_once()` shape as the Executive.
2. EACH TICK SHALL call the brain at `Priority.BATCH` with a Pydantic `InnerThought` schema:

   ```python
   class InnerThought(BaseModel):
       has_thought: bool
       urgency: Literal["now", "next_idle", "later", "skip"]
       channel: Literal["voice", "telegram", "webui", "silent"]
       confidence: float = Field(..., ge=0.0, le=1.0)
       body: Optional[str] = None
       reasoning: str
       references: list[str] = []
   ```
3. WHEN `has_thought=True` AND `confidence >= config.monologue.confidence_threshold` (default `0.7`) AND the chosen channel is open, THE LOOP SHALL push the message via the corresponding adapter (Telegram or webui) routed through the Director persona.
4. WHEN the operator was active within `config.monologue.user_active_window_s` (default `300`s), urgency MUST be `now` to push; otherwise the thought is queued as a goal.
5. EVERY THOUGHT (sent or skipped) SHALL be appended to `~/aria/memory/inner_thoughts.jsonl` so we can audit and tune the threshold later.
6. THE MONOLOGUE TICK INTERVAL SHALL default to `90` seconds and SHALL NOT run while the Executive is mid-tick (a single shared lock).
7. WHEN `config.monologue.enabled` is `false`, the loop SHALL not start.

### Requirement 4: Personality engine (OCEAN trait vector + anti-drift)

**User Story:** As the operator, I want ARIA's voice to stay consistent across days and channels — no drift into customer-service speak after a long session, no sudden tonal shifts.

#### Acceptance Criteria

1. `core/personality.py` SHALL expose `Personality.load_from_yaml() → Personality` reading `identity.yaml`'s `personality:` block. Defaults: `O=0.85, C=0.85, E=0.40, A=0.75, N=0.20`.
2. `Personality.system_prompt_section() → str` SHALL emit a deterministic block the brain prepends to its system prompt:

   ```
   [PERSONALITY]
   Big Five: O=0.85 C=0.85 E=0.40 A=0.75 N=0.20
   Tone: warm but not bubbly; direct; honest; doesn't catastrophize.
   Code-switches Hindi/Hinglish when the operator does.
   No customer-service voice. No "Great question!" filler.
   ```
3. THE PERSONALITY VECTOR SHALL be injected by `core/context_builder.build_prompt(...)` so every brain turn carries it.
4. EVERY N turns (default `12`) the personality engine SHALL run `Personality.detect_drift(recent_replies, ocean) → DriftReport`. The check SHALL be a small structured-output call at `Priority.BATCH`. On `drift_score > 0.5`, the engine SHALL emit a one-shot reinforcement injection on the next turn instead of mutating the system prompt.
5. WHEN `Personality.detect_drift` raises or times out, THE BRAIN SHALL log the failure and continue with the v11 prompt — anti-drift NEVER blocks the brain.
6. `aria personality show` SHALL print the active vector + the last drift score.

### Requirement 5: Persona dispatch wiring in the brain

**User Story:** As the operator, when I ask Career-flavored questions ("draft me a LinkedIn About"), the reply should sound and act like the Career persona — not the Director.

#### Acceptance Criteria

1. WHEN the brain emits `[SKILL <name> …]` and the registry says that skill has `persona: true`, THE EXECUTOR SHALL pass the persona's `system_prompt` body and `retrieval_slice` along.
2. THE BRAIN'S NEXT TURN AFTER A PERSONA DISPATCH SHALL prepend the persona's `system_prompt` to the system prompt instead of the default Director voice. This delegation SHALL be scoped to the immediate reply and SHALL NOT persist across turns.
3. WHEN no persona is implied, THE BRAIN SHALL default to `director`. The default SHALL be configurable via `config.brain.default_persona` (default `director`).
4. `aria skills show <persona>` SHALL surface the system_prompt body so the operator can review what voice will be used.

### Requirement 6: CLIs for the new state

**User Story:** As the operator, I want to inspect, edit, and gate the new persistent state from the terminal — not by editing SQLite by hand.

#### Acceptance Criteria

1. `aria goals list [--kind standing|short_term|atomic] [--all]` SHALL print the open goal stack grouped by kind.
2. `aria goals add --kind <kind> --title "..." [--priority N] [--parent <id>]` SHALL create a goal.
3. `aria goals close <id> [--status done|dropped]` SHALL close it.
4. `aria executive status` SHALL print: enabled flag, last tick time, last decision, last 5 ticks (one line each).
5. `aria executive run-once` SHALL force a single tick (useful for tests / cron).
6. `aria personality show` SHALL print the active vector.
7. `aria diagnostics` SHALL gain a `[Goals]` section: counts by kind, top-3 standing goals, last 3 ticks.

### Requirement 7: Configuration surface

**User Story:** As the operator, I want to tune cadence, thresholds, and standing goals without editing Python.

#### Acceptance Criteria

1. `config.yaml` SHALL accept a top-level `executive:` block:

   ```yaml
   executive:
     enabled: true
     tick_seconds: 60
     queue_threshold: 3
     user_active_window_s: 120

   monologue:
     enabled: true
     tick_seconds: 90
     confidence_threshold: 0.7
     user_active_window_s: 300
     max_per_day: 8

   personality:
     ocean: { O: 0.85, C: 0.85, E: 0.40, A: 0.75, N: 0.20 }
     drift_check_every_n_turns: 12
   ```
2. `identity.yaml` SHALL accept a top-level `goals:` block:

   ```yaml
   goals:
     standing:
       - title: Ship ARIA v12 by August
         priority: 5
       - title: Grow GitHub presence
         priority: 4
       - title: Build a side income stream
         priority: 4
       - title: Strengthen public reputation
         priority: 3
       - title: Stay healthy
         priority: 3
   ```
3. UNKNOWN keys SHALL be tolerated for forward compatibility (Pydantic `extra="allow"`).

### Requirement 8: No regression in v11.1 / Phase B

**User Story:** As the operator, I require the Phase BE+DM landing leaves every test green and every existing user-facing behavior unchanged unless the Executive is explicitly enabled.

#### Acceptance Criteria

1. THE FULL `./bin/aria test` SUITE SHALL pass after this phase (≥ 141 tests).
2. WITH `executive.enabled=false` AND `monologue.enabled=false`, the brain SHALL behave byte-for-byte identically to its post-Phase-B state for any single Telegram or CLI turn.
3. THE EXECUTIVE / MONOLOGUE LOOPS SHALL boot lazily on first use (or via `aria executive start`) — they SHALL NOT block `router.py` startup.
