# Design Document

ARIA v12 — Phase B-EXEC + D-MONOLOGUE — Executive layer, Goal stack, Inner monologue, Personality engine

## Overview

This phase turns ARIA from "task-runner that waits for prompts" into "persistent intelligence with its own goals". Architecture is intentionally minimal: three new modules (~250-400 LOC each), one SQLite database, two `asyncio.Task`s, and a small Pydantic schema. No new pip dependency.

The design is grounded in three pieces of recent prior art:

* **proactiveagents.dev** "three triggers" model — Time / Change / Message. We already have Message; this phase adds Time (Executive heartbeat) and Change (Memory Tree leaf-added callback). Content rephrased for compliance.
* **thunlp/ProactiveAgent** (NeurIPS 2024) — predictor + reactor + confidence-gated push pattern. We adopt the structured-output gate, skip the dataset-trained reward model (we don't fine-tune the brain).
* **Festina Lente** (arXiv:2602.01532) — risk-sensitive deliberation: decide *whether* AND *when* to intervene. Maps directly to our `InnerThought` schema's `urgency` + `channel` fields. Content rephrased for compliance.

Single-LLM-resident rule preserved. Every loop call goes through `core/scheduler.py` at `Priority.BATCH` so user turns always preempt.

## Architecture

```
                ┌────────────────────────────────────────────────────────┐
                │                       ARIA Brain                        │
                │  (existing v11.1 + persona dispatch from Phase B)       │
                └───────────────────┬─────────────────────────┬──────────┘
                                    │ user turn               │ persona-aware reply
                                    │ (preempts BATCH)        │
                                    ▼                         ▼
                ┌──────────────────────────────────────────────────────────┐
                │                  core/scheduler.py                       │
                │       VOICE > USER_INPUT > SERVICE > BATCH               │
                └─────┬─────────────────┬──────────────────┬───────────────┘
                      │                 │                  │
        ┌─────────────▼────┐  ┌─────────▼──────────┐  ┌────▼───────────┐
        │ Skill Executor   │  │  Executive (BATCH) │  │ Inner Monologue│
        │ (Phase B)        │  │  every 60s         │  │ (BATCH) every  │
        │                  │  │  Time-trigger      │  │   90s          │
        └─────────┬────────┘  └─────────┬──────────┘  └────┬───────────┘
                  │                     │                  │
                  │              ┌──────▼──────┐    ┌──────▼───────────┐
                  │              │ GoalStack   │    │ InnerThought log │
                  │              │ goals.db    │    │ jsonl            │
                  │              └──────┬──────┘    └──────────────────┘
                  │                     │
                  └─────────────────────▼ (skill_failure / leaf_added →
                                          GoalStack.add(short_term, ...))

  Personality (system_prompt section) loaded once into context_builder, anti-drift
  check fires every 12 turns at BATCH priority.

  Three-trigger surface:
    * TIME    → Executive.tick_once() / InnerMonologue.tick_once()
    * CHANGE  → Executive.on_memory_tree_leaf_added() / on_skill_failure()
    * MESSAGE → unchanged: Telegram / voice / CLI ingress (the operator)
```

## Components and Interfaces

### `core/goal_stack.py`

```python
class GoalKind(str, Enum):
    STANDING = "standing"
    SHORT_TERM = "short_term"
    ATOMIC = "atomic"

class GoalStatus(str, Enum):
    OPEN = "open"
    PAUSED = "paused"
    DONE = "done"
    DROPPED = "dropped"

class Goal(BaseModel):
    id: int
    kind: GoalKind
    title: str
    description: str = ""
    parent_id: Optional[int] = None
    priority: int = 3                 # 1..5
    confidence: float = 0.5
    status: GoalStatus = GoalStatus.OPEN
    created_at: datetime
    updated_at: datetime
    next_check_at: Optional[datetime] = None
    last_progress_at: Optional[datetime] = None
    success_metric: str = ""
    evidence_links: list[str] = []

class GoalStack:
    """SQLite-backed at ~/aria/memory/goals.db. Singleton via get_stack()."""

    def add(self, *, kind: GoalKind, title: str, **fields) -> Goal: ...
    def update(self, goal_id: int, **fields) -> Goal | None: ...
    def get(self, goal_id: int) -> Goal | None: ...
    def list(
        self,
        *,
        kind: GoalKind | None = None,
        status: GoalStatus | None = GoalStatus.OPEN,
        limit: int = 100,
    ) -> list[Goal]: ...
    def pick_next(
        self,
        *,
        kind: GoalKind | None = None,
        tau_days: float = 7.0,
    ) -> Goal | None:
        """Highest priority * exp(-age_days / tau)."""
    def descendants(self, parent_id: int) -> list[Goal]: ...
    def mark_progress(self, goal_id: int, note: str = "") -> Goal | None: ...
    def close(self, goal_id: int, *, status: GoalStatus = GoalStatus.DONE) -> Goal | None: ...
    def audit(self, *, limit: int = 20) -> list[dict]: ...
    def seed_from_identity(self, identity_yaml_path: Path) -> int:
        """Idempotent: identity.yaml `goals.standing:` becomes standing goals."""

def get_stack() -> GoalStack: ...
```

### `core/executive.py`

```python
class ExecutiveDecision(BaseModel):
    """What the brain decides at a tick."""

    action: Literal["dispatch_skill", "ask_operator", "wait", "close_goal", "split_goal"]
    skill_name: Optional[str] = None
    skill_args: list[str] = []
    new_subgoals: list[str] = []           # for split_goal
    operator_question: Optional[str] = None # for ask_operator
    confidence: float = Field(..., ge=0.0, le=1.0)
    rationale: str

@dataclass
class ExecutiveTick:
    started_at: datetime
    goal_id: Optional[int]
    decision: Optional[ExecutiveDecision]
    dispatched_skill: Optional[str]
    verified: bool
    elapsed_ms: int
    notes: list[str]
    skipped_reason: Optional[str] = None    # "user_active" / "queue_full" / "no_goals"

class Executive:
    """Time + Change-trigger autonomous tick loop. Single source of truth
    for "what should ARIA work on right now"."""

    def __init__(self, *, config, brain, scheduler, goal_stack, skill_executor): ...

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def tick_once(self) -> ExecutiveTick: ...
    def metrics(self) -> dict: ...

    # Change triggers (called from elsewhere)
    def on_memory_tree_leaf_added(self, leaf_path: Path) -> None: ...
    def on_skill_failure(self, skill: str, failure_tag: str) -> None: ...
    def on_integration_delta(self, source: str, summary: str) -> None: ...

def get_executive() -> Executive: ...
```

### `core/inner_monologue.py`

```python
class InnerThought(BaseModel):
    has_thought: bool
    urgency: Literal["now", "next_idle", "later", "skip"]
    channel: Literal["voice", "telegram", "webui", "silent"]
    confidence: float = Field(..., ge=0.0, le=1.0)
    body: Optional[str] = None
    reasoning: str
    references: list[str] = []

class InnerMonologue:
    """Proactive-speech gate. Same shape as Executive but only decides
    whether to send a message, never dispatches a skill."""

    def __init__(self, *, config, brain, scheduler, goal_stack, channels): ...

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def tick_once(self) -> InnerThought | None: ...
    def metrics(self) -> dict: ...

def get_monologue() -> InnerMonologue: ...
```

### `core/personality.py` extension

```python
class OceanVector(BaseModel):
    O: float = 0.85; C: float = 0.85; E: float = 0.40
    A: float = 0.75; N: float = 0.20

class DriftReport(BaseModel):
    drift_score: float                  # 0..1, 0 = on-vector
    nearest_dimension: str              # which OCEAN axis drifted
    suggestion: str                     # one-line reinforcement to inject

class Personality:
    @classmethod
    def load_from_yaml(cls, path: Path) -> "Personality": ...
    def system_prompt_section(self) -> str: ...
    async def detect_drift(self, recent_replies: list[str]) -> DriftReport: ...
```

## Data Models

```python
# Pydantic schemas (above) plus the SQLite table:

CREATE TABLE goals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL CHECK(kind IN ('standing','short_term','atomic')),
    title           TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    parent_id       INTEGER REFERENCES goals(id),
    priority        INTEGER NOT NULL DEFAULT 3,
    confidence      REAL NOT NULL DEFAULT 0.5,
    status          TEXT NOT NULL DEFAULT 'open',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    next_check_at   TEXT,
    last_progress_at TEXT,
    success_metric  TEXT NOT NULL DEFAULT '',
    evidence_links  TEXT NOT NULL DEFAULT '[]'   -- JSON array
);
CREATE INDEX idx_goals_kind_status ON goals(kind, status);
CREATE INDEX idx_goals_next_check ON goals(next_check_at);
CREATE INDEX idx_goals_parent ON goals(parent_id);
```

Inner-thought log is append-only `~/aria/memory/inner_thoughts.jsonl` (no schema migration burden).

## Correctness Properties

### Property 1: Scheduler discipline preserved

**Validates: Requirements 2.3, 2.4, 3.6**

Every Executive tick and InnerMonologue tick that calls the brain SHALL submit to `core/scheduler.py` with `Priority.BATCH`. Asserted by `tests/test_executive.py::test_tick_uses_batch_priority` (patches `scheduler.submit` and asserts `priority == Priority.BATCH`).

### Property 2: User active preemption

**Validates: Requirements 2.4, 3.4**

When the operator has produced a turn within `user_active_window_s`, ticks SHALL skip without calling the brain. Asserted by `tests/test_executive.py::test_skips_when_user_active`.

### Property 3: Idempotent goal seeding

**Validates: Requirements 1.5**

Calling `GoalStack.seed_from_identity` twice on the same `identity.yaml` SHALL produce the same goal-id set (no duplicates). Asserted by `tests/test_goal_stack.py::test_seed_idempotent`.

### Property 4: Failure-closed personality drift

**Validates: Requirements 4.5**

When `Personality.detect_drift` raises any exception, the brain SHALL receive the v11 system prompt (no extra reinforcement, no degraded prompt). Asserted by `tests/test_personality.py::test_drift_failure_falls_back`.

### Property 5: Confidence gating monotonicity

**Validates: Requirements 3.3**

For any `InnerThought` with `confidence < threshold`, NO message SHALL be pushed regardless of `urgency`. Asserted by `tests/test_inner_monologue.py::test_confidence_gate`.

### Property 6: Backward compatibility

**Validates: Requirements 8.2**

With `executive.enabled=false` and `monologue.enabled=false`, a single-turn brain run SHALL produce byte-identical output to the v11.1 baseline (modulo timestamps). Asserted by `tests/test_brain_v11_integration.py` re-run after this phase.

## Error Handling

* **GoalStack DB error** → `pick_next` returns `None`, the tick logs `db_error` and skips.
* **Executive brain call timeout** → tick records `{decision: None, skipped_reason: "brain_timeout"}` and continues; the next tick proceeds normally.
* **InnerThought parse error** (structured-output failure) → record `has_thought=false` to the JSONL, do not push.
* **Persona system_prompt missing** → fall back to Director's prompt, log warning.
* **Personality drift call fails** → log + skip, never block the user-facing turn.

## Testing Strategy

| Layer | Test | Asserts |
|---|---|---|
| Schema | `tests/test_goal_stack.py` | CRUD, `pick_next` ordering, idempotent seeding, status transitions |
| Time/queue gating | `tests/test_executive.py` | tick uses BATCH, skips when user active or queue full, records ExecutiveTick row |
| Decision dispatch | `tests/test_executive_dispatch.py` | mocks brain → ExecutiveDecision; asserts skill executor invoked with correct args |
| Inner monologue gate | `tests/test_inner_monologue.py` | confidence gate, channel routing, JSONL append |
| Personality | `tests/test_personality.py` | OCEAN load from YAML, system prompt section render, drift fallback |
| Persona dispatch | `tests/test_persona_dispatch.py` | persona system_prompt overrides Director on next turn |
| CLI | `tests/test_aria_goals_cli.py` | `aria goals add/list/close` round-trip |
| Backward compat | rerun the existing 141-test suite + a `test_executive_disabled.py` that asserts byte-identical reply when both loops disabled |

## Risks & mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Executive runs the brain into the ground (BATCH starvation theatre) | Med | `tick_seconds=60`, `queue_threshold=3`, user-active backoff window. Empirically tune in v12.x. |
| Inner monologue spams the operator | Med | `confidence_threshold=0.7`, `max_per_day=8`, urgency gate, JSONL log for tuning |
| Persona drift across the day | Low | Anti-drift check every 12 turns; cheap structured-output call, fail-closed |
| Goal stack thrash (many ticks, no progress) | Med | `last_progress_at` decays priority; auto-close when no progress in 14 days (handled by `aria goals prune`) |
| BATCH calls block voice / Telegram | Low | Scheduler already preempts. Tick aborts mid-decision if higher-priority arrives — that's a property of the scheduler, not new code |
