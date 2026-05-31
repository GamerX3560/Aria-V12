# Requirements Document

ARIA v12 — Phase B — Skill Folders Migration

## Introduction

ARIA today has **39 capability scripts as flat `.py` files in `~/aria/skills/`**. The brain learns about them by reading `SKILLS_REGISTRY.md` (a hand-maintained Markdown file injected into the system prompt) and dispatches by writing bash like `python3 ~/aria/skills/email_agent.py ...` into a tool block. There is no Python-level registry, no metadata, no schema, no verifier contract, no place to hang prompts/tests/scripts alongside a skill.

This is the root cause of five of the six field-test failures (2026-05-31 run, 33/39 pass): `screenshot`, `edit_yaml`, `append_note` all timed out because the brain narrates output before verification finishes; `count_lines` hallucinated a count; `git_status_aria` reported stale info.

Phase B replaces the flat layout with **Anthropic-style skill folders** (`skills/<name>/SKILL.md` + body + scripts/schemas/tests/prompts), introduces a Python-level `SkillRegistry`, binds skill output to a verifier contract that the brain quotes verbatim, and makes the SKILLS_REGISTRY.md a generated artifact instead of a hand-edited one. Everything else in v12 (Memory Tree, Executive layer, personas, metrics, self-improvement) plugs into this contract.

## Hard constraints (apply to every requirement)

- **Backward compatibility is non-negotiable.** Existing callers like `python3 ~/aria/skills/email_agent.py ...` MUST keep working unchanged. Failure of any current skill invocation pattern is a release-blocker.
- All structured data (frontmatter, verifier output, registry entries) flows through Pydantic v2.
- The registry MUST hot-reload via `importlib.invalidate_caches()` without restarting the brain.
- All vector embeddings of skill descriptions stay local (nomic-embed-text via Ollama, Qdrant collection `aria_skills`). No cloud calls.
- The migration MUST be reversible — a single `tools/skill_migrator.py --revert` brings back the flat layout.
- No skill ever calls Ollama or any LLM directly; every skill that needs reasoning routes through the scheduler or returns structured intermediate output that the brain interprets.

## Glossary

- **SKILL.md** — Anthropic-spec skill manifest: a Markdown file with YAML frontmatter (`name`, `description`, etc.) plus an optional body. Source of truth for one capability.
- **Skill folder** — `skills/<name>/` directory holding `SKILL.md`, the body file (`skill.py` by default), and optional subfolders (`schemas/`, `prompts/`, `tests/`, `scripts/`).
- **Verifier contract** — the `verifies:` block in SKILL.md frontmatter; declarative rules the executor evaluates against skill output before the brain narrates the result.
- **Trust tier** — integer 0..4 declaring the action class of a skill: read-only / reversible / outbound non-destructive / destructive / first-time-tool. Drives dry-run + confirmation behavior.
- **Backward-compat shim** — a small `runpy`-based stub left at the legacy flat path `skills/<name>.py` after migration so existing CLI invocations keep working byte-for-byte.
- **Registry** — in-memory `SkillRegistry` singleton built from disk by walking `skills/` and parsing every `SKILL.md`.
- **Persona** — a special kind of skill where `persona: true`. Carries `system_prompt`, `retrieval_slice`, `toolset` so the brain can dispatch with the right "voice" and tool subset.
- **Operator** — Mangesh, the user of this ARIA instance.

## Requirements

### Requirement 1: Skill folder schema (Anthropic spec)

**User Story:** As a skill author, I want a single canonical folder layout per skill so that metadata, code, schemas, prompts, and tests live together and the brain can discover skills automatically.

#### Acceptance Criteria

1. EVERY skill SHALL live at `skills/<name>/` containing at minimum a `SKILL.md` file.
2. SKILL.md SHALL contain YAML frontmatter (parsed by `core/skill_schema.py`) with the following required keys: `name`, `description`, `priority`, `version`. Optional keys: `inputs`, `outputs`, `verifies`, `trust_tier`, `tos_risk`, `enabled`, `status`, `examples`, `cli`, `tags`, `compress`, `metrics`, `requires_confirmation`.
3. The skill body file (`skill.py` by default, configurable in frontmatter) SHALL be a normal Python module that exposes either (a) a CLI argv interface compatible with the legacy invocation pattern, or (b) a `run(**kwargs) -> SkillResult` callable, or both.
4. WHEN frontmatter validation fails for a skill, THE LOADER SHALL log a structured error and skip the skill — the rest of the registry SHALL load unaffected.
5. THE SCHEMA SHALL be documented in `skills/SKILL_TEMPLATE.md` (a reference template generated from the Pydantic schema's docstrings).

---

### Requirement 2: Skill Registry

**User Story:** As the brain, I want to query "which skills can do X" without globbing the filesystem on every turn.

#### Acceptance Criteria

1. `core/skill_registry.py` SHALL expose a `SkillRegistry` singleton with `walk()`, `get(name)`, `list()`, `search(query, limit=N)`, `reload()` methods.
2. AT BOOT, the registry SHALL walk `~/aria/skills/`, parse every `SKILL.md` it finds, and cache the result keyed by `name`.
3. `search(query)` SHALL return the top-N skills ranked by cosine similarity between the query embedding and the cached `description` embedding (Qdrant collection `aria_skills`, `nomic-embed-text` model, 768-dim).
4. WHEN a SKILL.md is added, removed, or modified on disk, `reload()` SHALL refresh the in-memory cache and the Qdrant index incrementally (only touched skills re-embedded).
5. `aria skills list` SHALL read from the registry. `aria skills show <name>` SHALL print the parsed frontmatter + verifier contract. `aria skills search <query>` SHALL print the top-5 matches.
6. THE REGISTRY SHALL be the single source of truth for `SKILLS_REGISTRY.md`. A new utility `tools/regen_skills_registry.py` SHALL write `SKILLS_REGISTRY.md` from the registry; the file SHALL carry a `<!-- generated: do not edit -->` header.

---

### Requirement 3: Verifier contract

**User Story:** As the operator, I want the brain to quote skill output verbatim instead of summarizing it, so that I never see a hallucinated line count or a stale git status.

#### Acceptance Criteria

1. SKILL.md frontmatter SHALL support a `verifies:` array, each entry being one of:
   - `"exit_code == 0"` (or any other comparator)
   - `"output.matches('<regex>')"` (Python `re.search`)
   - `"output.contains('<substring>')"`
   - `"file_exists('<path>')"` / `"file_changed('<path>')"`
   - `"json_field('<jsonpath>') == <value>"`
2. WHEN a skill is invoked through the registry's `invoke(...)` path (vs raw bash), THE EXECUTOR SHALL:
   - Capture stdout + stderr + exit code + elapsed_ms.
   - Run every entry in `verifies:` against the output.
   - Persist the resulting `SkillInvocationResult` to `exec_history.jsonl` BEFORE returning to the brain.
   - Return a structured envelope `{verified: bool, summary: str, raw_output: str, verifier_failures: [...]}` to the caller.
3. THE BRAIN SHALL be modified to quote the `summary` field verbatim when narrating tool output, prefixed with a `[VERIFIED]` or `[UNVERIFIED]` tag based on `verified`.
4. WHEN a verifier rule fails, THE BRAIN SHALL prefer the structured failure list over its own summarization.
5. LEGACY raw-bash invocations (without the registry path) SHALL continue to work unchanged — the verifier contract is opt-in per skill via the `verifies:` block. Skills without a `verifies:` block behave exactly as today.

---

### Requirement 4: Migration of all 39 existing skills (backward-compatible)

**User Story:** As the operator, I want to land Phase B without breaking any of the 39 existing skill invocations or downstream callers.

#### Acceptance Criteria

1. `tools/skill_migrator.py` SHALL produce, for each existing `skills/<name>.py`:
   - `skills/<name>/SKILL.md` with frontmatter inferred from (in order) the file's module docstring, the matching entry in `SKILLS_REGISTRY.md`, sane defaults.
   - `skills/<name>/skill.py` containing the original file content unchanged.
   - A backward-compat shim at the legacy path `skills/<name>.py` that uses `runpy.run_path` to execute `skills/<name>/skill.py` so legacy callers (`python3 ~/aria/skills/email_agent.py …`) continue to work.
2. THE MIGRATOR SHALL be idempotent — re-running it on a partially-migrated tree SHALL leave a fully-migrated tree.
3. THE MIGRATOR SHALL support `--dry-run` (print plan, don't write), `--apply` (write), and `--revert` (restore the flat layout from a `.migration_backup/` snapshot).
4. AFTER a full migration, ALL 39 existing CLI invocations from `SKILLS_REGISTRY.md` SHALL produce output identical to pre-migration when invoked with `python3 ~/aria/skills/<name>.py …` (verified by a smoke test).
5. THE MIGRATOR SHALL preserve file mode bits (executables stay executable).
6. THE FIELD-TEST RERUN after migration SHALL show ≥ 36/39 pass (≥ +3 over the 33/39 baseline). The 3 timeouts (`screenshot`, `edit_yaml`, `append_note`) and the `count_lines` hallucination MUST flip to pass once the verifier contract is added to those skills.

---

### Requirement 5: Two specialist persona Skill folders for v12.0

**User Story:** As the operator, I want at least the Director and one specialist persona shipped with v12.0 so the executive layer in the next phase has personas to dispatch to.

#### Acceptance Criteria

1. `skills/personas/director/SKILL.md` SHALL ship with:
   - `description` describing the friendly conversational front.
   - A `system_prompt` field (or pointer to `prompts/director.md`) that defines the OCEAN trait vector, tone, verbosity defaults.
   - `retrieval_slice: ["root", "branches"]` (which Memory Tree levels it reads — placeholder until Phase C lands the tree).
   - `toolset: ["*"]` (the Director can call any tool).
2. `skills/personas/career/SKILL.md` (Career & Reputation) SHALL ship with:
   - Same shape as Director plus `retrieval_slice: ["domains/work/*", "domains/reputation/*"]`.
   - `toolset` listing exactly: github skill, linkedin skill (placeholder, gated), resume_builder skill (Phase EARN-RESUME), social_agent.
3. EACH persona SHALL be loadable through the registry and dispatchable from the brain via a `persona:` hint in the structured-output intent.
4. THE BRAIN SHALL default to `Director` when no persona is specified — preserving existing user-facing behavior.

---

### Requirement 6: Phone deferral placeholder

**User Story:** As the operator, I want the phone agent capability to remain visible-but-disabled in the registry so I can re-enable it later without surgery.

#### Acceptance Criteria

1. `skills/phone_agent_v2/SKILL.md` SHALL exist with `status: deferred` and `enabled: false`.
2. `aria skills list` SHALL show the entry tagged as `[DEFERRED]` and SHALL NOT route any intent to it.
3. THE EXISTING `~/aria/phone_skill` CLI scripts SHALL continue to work manually if invoked directly (no migration applied).
4. `domains/personal/phone/` SHALL be created as an empty Memory Tree branch (Phase C will fill it once reactivated).

---

### Requirement 7: Trust ladder integration

**User Story:** As the operator, I want skills with destructive side effects to dry-run + ask for confirmation by default until I've approved that exact shape N times.

#### Acceptance Criteria

1. SKILL.md frontmatter SHALL support `trust_tier: 0|1|2|3|4`. Default is 1 (reversible side effect).
2. WHEN `trust_tier >= 2`, THE EXECUTOR SHALL run a dry-run pass first (calling `skill.dry_run(**kwargs) -> str` if defined, otherwise echoing the planned argv) and emit a `[CONFIRM]` envelope through the active channel.
3. WHEN the same skill is invoked with the same input shape that has been confirmed N times (default N=3, configurable per skill via `trust_promotion_after: 3`), THE EXECUTOR SHALL auto-promote that shape one tier lower in `core/trust_ladder.py`'s SQLite store.
4. `trust_tier == 3` SHALL never auto-promote — confirmation always required.
5. `trust_tier == 4` (first-time-tool) SHALL always emit a one-line summary of "what this tool will touch" before confirmation.
6. THE TRUST STORE SHALL log every confirmation with timestamp, input hash, channel, decision; readable via `aria trust audit`.

---

### Requirement 8: Diagnostics + per-skill metrics scaffolding

**User Story:** As the operator, I want `aria diagnostics` and `aria skills metrics` to show real numbers from day one of v12.

#### Acceptance Criteria

1. EVERY skill invocation through the registry SHALL record an entry to `memory/skill_metrics.db` (SQLite): `skill_name`, `started_at`, `elapsed_ms`, `verified`, `verifier_failures`, `exit_code`, `input_hash`.
2. `aria skills metrics [--top N]` SHALL print: invocation count, p50/p90 latency, success rate, last 5 failure modes per skill, sorted by total invocations.
3. `aria diagnostics` SHALL gain a `[Skills]` section showing total skills, enabled count, deferred count, last failure timestamp.

---

### Requirement 9: Cross-cutting: no regression in v11 baseline

**User Story:** As the operator, I require that the Phase B migration leaves the existing v11 acceptance state intact so that nothing the Brain or any skill already does well stops working.

#### Acceptance Criteria

1. THE FULL `./bin/aria test` SUITE (55 tests as of 2026-05-31) SHALL pass after the migration.
2. ANY test failure caused by the migration SHALL block the phase from being marked complete.
3. ALL legacy CLI invocations listed in pre-migration `SKILLS_REGISTRY.md` SHALL produce stdout shape and exit code identical to a recorded golden for the top-10 skills.
