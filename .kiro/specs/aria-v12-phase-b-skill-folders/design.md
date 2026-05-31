# Design Document

ARIA v12 — Phase B — Skill Folders Migration

## Overview

This design implements Anthropic-style skill folders on top of ARIA's
existing flat-skill architecture, **without** breaking any current
caller. The strategy is "shadow migration":

1. Build the new infrastructure (`core/skill_schema.py`,
   `core/skill_registry.py`, `core/skill_executor.py`,
   `core/trust_ladder.py`).
2. Run a one-shot migrator that creates `skills/<name>/SKILL.md` +
   `skills/<name>/skill.py` for every existing flat skill, leaves a
   `runpy`-shim at the legacy path, snapshots the originals.
3. Wire the brain's tool path so legacy bash dispatches still work
   unchanged, and a new `[SKILL] <name>` block (when the brain emits it)
   routes through the verifier-enforcing executor.
4. Generate `SKILLS_REGISTRY.md` from the registry going forward;
   keep the old hand-edited content as a one-time fallback.

## Architecture

```
                  ┌──────────────────────────────────────────────┐
                  │              ARIABrain (turn)                 │
                  │  emits either [BASH] or [SKILL <name> args]   │
                  └────────────────────┬──────────────────────────┘
                                       │
              ┌────────────────────────┴─────────────────────────┐
              │                                                  │
       ┌──────▼──────┐                                  ┌────────▼────────┐
       │ tool_executor│ (legacy)                        │  SkillExecutor  │ (new)
       │  bash blocks │                                 │  envelope path  │
       └──────┬──────┘                                  └──────┬──────────┘
              │                                                │
              │                                  ┌─────────────▼──────────────┐
              │                                  │  TrustLadder gate          │
              │                                  │  (tier check, dry-run,     │
              │                                  │   confirm via channel)     │
              │                                  └─────────────┬──────────────┘
              │                                                │
              │                                  ┌─────────────▼──────────────┐
              │                                  │  SkillRegistry.invoke      │
              │                                  │  (run skill.py / argv,     │
              │                                  │   capture stdout/exit)     │
              │                                  └─────────────┬──────────────┘
              │                                                │
              │                                  ┌─────────────▼──────────────┐
              │                                  │  VerifierEngine            │
              │                                  │  (run `verifies:` rules,   │
              │                                  │   build envelope)          │
              │                                  └─────────────┬──────────────┘
              │                                                │
              ▼                                                ▼
       ┌─────────────┐                          ┌────────────────────────────┐
       │ exec_history│                          │ exec_history (verified)    │
       │  + verifier │                          │ + skill_metrics.db         │
       └─────────────┘                          └────────────────────────────┘
                                                              │
                                                              ▼
                                                ┌────────────────────────────┐
                                                │  Brain quotes summary      │
                                                │  prefixed [VERIFIED] /     │
                                                │  [UNVERIFIED] / [CONFIRM]  │
                                                └────────────────────────────┘

Skills on disk:
~/aria/skills/
├── SKILL_TEMPLATE.md                  ← reference template
├── _registry_cache.json               ← built from walk(), invalidated by mtime
├── email_agent/
│   ├── SKILL.md                       ← frontmatter + body
│   ├── skill.py                       ← original code, moved here
│   ├── schemas/                       ← optional Pydantic schemas
│   ├── prompts/                       ← optional skill-specific prompts
│   ├── tests/                         ← optional pytest fixtures
│   └── scripts/                       ← optional helper scripts
├── email_agent.py                     ← BACKWARD-COMPAT SHIM (runpy)
├── personas/
│   ├── director/SKILL.md
│   └── career/SKILL.md
├── phone_agent_v2/                    ← deferred placeholder
│   └── SKILL.md                       (status: deferred, enabled: false)
└── .migration_backup/                 ← exact byte snapshot of pre-migration tree
```

## Components and Interfaces

### `core/skill_schema.py`

Pydantic v2 models. Source of truth for SKILL.md frontmatter shape.

## Data Models

```python
class TrustTier(IntEnum):
    READ_ONLY = 0          # observe / read
    REVERSIBLE = 1         # draft, save, write to vault
    OUTBOUND = 2           # send, post draft, create event — dry-run + confirm
    DESTRUCTIVE = 3        # delete, transfer, public post — always confirm
    FIRST_TIME = 4         # new tool class — always confirm with diff

class VerifierRule(BaseModel):
    """One verifier line. e.g. {"kind": "exit_code", "op": "==", "value": 0}."""
    kind: Literal["exit_code", "output_matches", "output_contains",
                  "file_exists", "file_changed", "json_field"]
    spec: str  # rule body, kind-dependent

class SkillFrontmatter(BaseModel):
    name: str = Field(..., pattern=r"^[a-z][a-z0-9_]*$")
    description: str
    version: str = "1.0.0"
    priority: Literal["VOICE", "USER_INPUT", "SERVICE", "BATCH"] = "USER_INPUT"
    enabled: bool = True
    status: Literal["active", "experimental", "deferred", "deprecated"] = "active"
    inputs: list[str] = []
    outputs: str | None = None
    verifies: list[VerifierRule] = []
    trust_tier: TrustTier = TrustTier.REVERSIBLE
    trust_promotion_after: int = 3
    requires_confirmation: bool = False
    tos_risk: Literal["low", "medium", "high"] = "low"
    examples: list[str] = []
    cli: str | None = None         # legacy CLI invocation pattern
    body: str = "skill.py"         # default body filename
    tags: list[str] = []
    compress: dict | None = None    # TokenJuice rule overlay (Phase C)
    persona: bool = False           # this skill is itself a persona
    retrieval_slice: list[str] = []  # for personas
    toolset: list[str] = []          # for personas

class SkillManifest(BaseModel):
    """Frontmatter + filesystem context."""
    frontmatter: SkillFrontmatter
    path: Path
    body_path: Path
    body_md: str           # raw body of SKILL.md (for progressive disclosure)
    legacy_shim: Path | None
    last_loaded: datetime
```

### `core/skill_registry.py`

```python
class SkillRegistry:
    def __init__(self, skills_dir: Path = SKILLS_DIR, qdrant=None): ...
    def walk(self) -> int: ...                 # full disk scan
    def reload(self, name: str | None = None) -> int: ...  # incremental
    def list(self, *, enabled_only: bool = True) -> list[SkillManifest]: ...
    def get(self, name: str) -> SkillManifest | None: ...
    def search(self, query: str, *, limit: int = 5,
               persona_only: bool = False) -> list[SkillManifest]: ...
    def regenerate_registry_md(self, dest: Path) -> None: ...

# Module-level singleton accessor
def get_registry() -> SkillRegistry: ...
```

### `core/skill_executor.py`

```python
class SkillInvocationResult(BaseModel):
    skill_name: str
    started_at: datetime
    elapsed_ms: int
    exit_code: int
    raw_output: str           # stdout + stderr (truncated to 16k)
    verified: bool
    verifier_failures: list[str]
    summary: str              # what the brain quotes verbatim
    confirmation_required: bool = False
    confirm_payload: dict | None = None

async def invoke(skill: SkillManifest, *, args: list[str] | None = None,
                 kwargs: dict | None = None, channel: str = "cli",
                 timeout: int = 120) -> SkillInvocationResult:
    """
    Executes a skill through the verifier-aware path.
    Honors trust ladder. Records to exec_history + skill_metrics.db.
    Returns a structured result the brain quotes verbatim.
    """
```

### `core/skill_verifier.py`

Pure functions that evaluate `VerifierRule` against `(stdout, stderr,
exit_code, fs_state_before, fs_state_after)`. Bounded execution (no
arbitrary code eval — `kind` enum maps to specific Python primitives).

### `core/trust_ladder.py`

```python
class TrustLadder:
    """SQLite-backed trust store at memory/trust_ladder.db."""
    def check(self, skill_name: str, input_hash: str,
              tier: TrustTier) -> Literal["allow", "dry_run", "ask"]: ...
    def record_confirmation(self, skill_name: str, input_hash: str,
                            channel: str, decision: bool) -> None: ...
    def maybe_promote(self, skill_name: str, input_hash: str) -> bool: ...
    def audit(self, *, since: datetime | None = None) -> list[dict]: ...
```

### `core/skill_metrics.py`

Lightweight SQLite at `memory/skill_metrics.db`. Decorator
`@track_skill_metrics(skill_name)` wraps the executor and records
p50/p90/success-rate. Read API: `metrics_summary(skill_name=None)`.

### `tools/skill_migrator.py`

CLI: `python -m tools.skill_migrator [--dry-run | --apply | --revert]`.

Migration steps per skill:
1. Snapshot `skills/<name>.py` → `skills/.migration_backup/<name>.py`.
2. Infer frontmatter:
   - `name` = file basename without `.py`.
   - `description` = matched line from `SKILLS_REGISTRY.md` (parsed).
   - `cli` = CLI line from registry (preserves the legacy invocation).
   - `priority`: heuristic based on tags ("research" → SERVICE,
     "voice" → VOICE, "memory"/"email"/"github"/"file" → USER_INPUT,
     default USER_INPUT).
   - `trust_tier`: heuristic (1 by default; 2 if name contains "send"
     "post" "publish" "delete"; 3 if name contains "remove" "drop"
     "wipe" "force"; 4 for the first invocation of any skill).
   - `tos_risk`: 'high' for linkedin/social/email-send patterns; 'low'
     otherwise.
   - `verifies`: empty by default — operator/skill-author adds them
     incrementally. Migrator does NOT invent verifier rules.
   - `tags` extracted from SKILLS_REGISTRY description.
3. `mkdir skills/<name>/` and write `SKILL.md` + move original to
   `skills/<name>/skill.py` (preserve mode bits).
4. Replace original `skills/<name>.py` with a small shim:
   ```python
   #!/usr/bin/env python3
   """Backward-compat shim — see skills/<name>/skill.py."""
   import runpy, sys
   from pathlib import Path
   _here = Path(__file__).resolve().parent
   runpy.run_path(str(_here / "<name>" / "skill.py"), run_name="__main__")
   ```
   Set executable.
5. Append a one-line `<name>` entry to `skills/.migrated.txt`.

`--revert` reads `.migrated.txt`, restores from `.migration_backup/`,
removes the folder/shim, deletes the marker.

### Modifications to existing modules

- `core/aria_brain.py`: extract a `_dispatch_skill(name, args, channel)`
  helper. When the brain's emitted tool block matches `[SKILL <name>
  ...]` (a NEW marker we add to the system prompt), route through the
  executor. Bash blocks unchanged.
- `core/agent_loop.py`: same dispatch helper, same fall-through to
  legacy bash.
- `bin/aria`: new subcommands `skills list / show / search / metrics`,
  `trust list / audit / promote / demote`.
- `services/mcp_server.py`: add `aria.skills.list`, `aria.skills.run`,
  `aria.skills.metrics` MCP tools (skills.run already exists, but it
  routes through the new executor now).
- `core/diagnostics/__main__.py`: add `[Skills]` section.

### Brain prompt update

The system prompt currently injects `SKILLS_REGISTRY.md` raw. After
Phase B it injects:

```
[Skills available — top-K matches for this turn]
{registry.search(user_message, limit=10) rendered as bullets}

[How to invoke a skill]
Use [SKILL <name> arg1 arg2] for verifier-aware dispatch (preferred).
Use ```bash …``` for free-form shell when no skill fits.
```

This is progressive disclosure: only the top-K most relevant skills hit
the system prompt per turn (vs all 39 today), saving ~3-4k context
tokens.

## Correctness Properties

### Property 1: Backward compatibility

**Validates: Requirements 4.1, 4.4, 9.3**

For every skill `s` migrated, `python3 ~/aria/skills/<s>.py <argv...>` produces the same stdout + exit code as the pre-migration version. Asserted by `test_skill_back_compat.py` against recorded goldens for the top-10 skills.

### Property 2: Idempotent migration

**Validates: Requirements 4.2**

`skill_migrator --apply` followed by another `--apply` on the resulting tree leaves it unchanged. Asserted on a fixture tree.

### Property 3: Reversible migration

**Validates: Requirements 4.3**

`--apply` then `--revert` restores the byte-exact pre-migration tree. Asserted via SHA256 of the snapshot folder.

### Property 4: Registry consistency

**Validates: Requirements 2.1, 2.2, 2.4**

After `walk()`, every directory containing a parseable SKILL.md is reachable via `get(name)`, and `list()` includes every enabled manifest. The Qdrant index has one entry per enabled skill.

### Property 5: Verifier safety

**Validates: Requirements 3.1, 3.2**

`eval_rule` is a pure function with bounded execution time (no `eval`, no `exec`, no shell). Each `kind` maps to a specific Python primitive.

### Property 6: Trust ladder monotonicity

**Validates: Requirements 7.3, 7.4**

A confirmation never *increases* the tier; only `maybe_promote` decreases it. Tier 3 never auto-promotes (asserted in `test_trust_ladder.py`).

## Error Handling

- Frontmatter parse failure → log structured error tagged with the
  offending file path; SKIP that skill; continue walking the rest of
  the registry. Never crash the brain.
- Body file missing or unreadable → mark skill `enabled: false` in
  the in-memory manifest, log error, skip dispatch. Operator sees
  `[disabled: body unreadable]` in `aria skills list`.
- Verifier rule references a path that doesn't exist (e.g.
  `file_exists('/missing')`) → record as a verifier failure (not a
  crash), envelope `verified: false`, brain narrates with
  `[UNVERIFIED]`.
- Trust ladder DB unavailable → fail-closed: every tier ≥ 2 action
  asks for confirmation. Operator gets a one-liner alert in Telegram.
- Migrator failure mid-run → leave `.migration_backup/` intact;
  `--revert` brings everything back. Migrator never partially writes
  a single skill folder (uses temp dir + atomic rename).
- Qdrant unavailable → registry falls back to BM25 over descriptions
  for `search()`. Logged once.

## Testing Strategy

| Layer | Test | What it asserts |
|---|---|---|
| Schema | `tests/test_skill_schema.py` | Pydantic round-trip for 5 fixture frontmatter shapes; required-field validation; reject-on-bad-name |
| Registry | `tests/test_skill_registry.py` | walk a fixture tree; reload after edit picks up changes; `get(unknown)` returns None; `search()` returns sensible top-3 |
| Verifier | `tests/test_skill_verifier.py` | every rule kind, pass and fail cases; bounded execution |
| Executor | `tests/test_skill_executor.py` | end-to-end invoke → verify → envelope → exec_history persisted; metrics row recorded; trust ladder gates a tier-3 action |
| Trust | `tests/test_trust_ladder.py` | confirmation N times → auto-promote; tier 3 never auto-promotes; audit log entries |
| Migrator | `tests/test_skill_migrator.py` | apply + revert idempotency on fixture tree; dry-run produces no writes |
| Back-compat | `tests/test_skill_back_compat.py` | top-10 legacy CLI invocations still work via shim |
| Integration | `tools/field_test.py --suite all` | ≥ 36/39 pass after migration |

## Risks & mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Existing CLI invocations break (back-compat regression) | Med | runpy shim preserves argv + cwd + sys.path; smoke-tests the top-10 skills before declaring success; `--revert` is one command |
| `SKILLS_REGISTRY.md` re-generation drops a description we didn't capture | Low | Migrator preserves originals as `_legacy_description` field in frontmatter so nothing is lost |
| Vector embedding of 39 descriptions on first boot is slow | Low | One-time cost (~5s with nomic-embed-text); cache to `.kiro/.skill_embeddings.json`, only re-embed on description change |
| Trust ladder blocks the operator on already-trusted shapes | Low | Default tier is 1 (reversible); only `send/post/delete` verbs auto-promote to tier 2; operator can `aria trust promote <skill>` once for blanket trust |
| Field test re-run still fails on the 3 timeouts | Med | Phase B itself doesn't fix verifier coverage on those specific skills; we add `verifies:` blocks to `screenshot_agent`, `file_intelligence`, and `desktop_agent` as part of this phase |
