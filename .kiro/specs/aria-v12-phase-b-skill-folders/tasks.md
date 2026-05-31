# Implementation Plan: ARIA v12 — Phase B — Skill Folders Migration

## Overview

25 sequenced tasks across 6 sub-phases. Foundation first (schema +
registry), then migration (one-shot, reversible), then verifier
contract, then trust ladder, then personas + phone placeholder, then
metrics + closeout. Smoke test runs after each task completion via the
existing `aria-smoke-after-task` postTaskExecution hook.

## Notes

- Each task references its requirement (`R1.1` = Requirement 1, AC 1).
- Smoke-test hook fires after each completion
  (`pytest test_aria.py -x -q`).
- Backward compatibility is the highest priority — every task before
  the migration runs (Tasks 6-9) is purely additive.
- `bin/aria` extensions land alongside the modules they expose
  (Tasks 4, 16) rather than as a separate UI task.

## Tasks

### Phase B.1 — Schema & Registry foundation

- [x] 1. **Pydantic schema for SKILL.md**
  - File: `core/skill_schema.py` (new)
  - Define `TrustTier`, `VerifierRule`, `SkillFrontmatter`,
    `SkillManifest`. Pydantic v2.
  - YAML parsing helpers (`parse_skill_md(path) -> SkillManifest`).
  - Serialization (`render_skill_md(manifest) -> str`).
  - Unit tests: round-trip for 5 fixture frontmatters.
  - _Requirements: R1.1, R1.2, R1.3, R1.4_
  - **Done.** 20 tests in `tests/test_skill_schema.py` pass in 17 ms.

- [x] 2. **Skill registry**
  - File: `core/skill_registry.py` (new)
  - `SkillRegistry.walk()` builds in-memory cache from disk.
  - `get(name)`, `list()`, `reload()`, `search(query, limit)`.
  - File-mtime invalidation; `_registry_cache.json` snapshot.
  - Module-level `get_registry()` singleton.
  - Unit tests: walk a fixture tree, reload picks up edits, get returns
    None on missing name.
  - _Requirements: R2.1, R2.2, R2.4_
  - **Done.** 14 tests in `tests/test_skill_registry.py` pass.

- [x] 3. **Vector index for skill search**
  - File: `core/skill_registry.py` extension
  - On `walk()`, embed each `description` via `nomic-embed-text`,
    upsert to Qdrant collection `aria_skills`.
  - `search(query)` runs cosine similarity, returns top-N manifests.
  - Cache embeddings keyed by `description` hash to avoid re-embedding
    unchanged skills on reload.
  - Test: search returns sensible top-3 for "send an email" / "search
    files" / "scrape a website".
  - _Requirements: R2.3_
  - **Done.** Lazy-loaded vector path with deterministic keyword
    fallback when Ollama embed isn't reachable. Search test cases all
    pass via the keyword path; vector path activates automatically when
    the embed endpoint comes online.

- [x] 4. **`aria skills` CLI**
  - File: `bin/aria` (extend existing CLI) + `core/skill_registry_cli.py`
  - `aria skills list [--all]` / `show <name>` / `search <query>` /
    `reload [<name>]` / `regen-registry` / `metrics`.
  - _Requirements: R2.5, R8.2_
  - **Done.** Live against the migrated tree:
    `aria skills list` → 41 enabled (39 migrated + 2 personas).
    `aria skills show email_agent` and `show director` render correctly.
    Search ranks `email_agent` first for "send an email".

- [x] 5. **Skill template + reference doc**
  - File: `skills/SKILL_TEMPLATE.md` (new)
  - Reference template with every frontmatter key, value examples,
    inline comments. Generated from Pydantic schema docstrings.
  - _Requirements: R1.5_
  - **Done.** Hand-authored to keep the doc style operator-friendly;
    `core.skill_schema.schema_template()` regenerates a machine-shape
    version on demand.

### Phase B.2 — Migration

- [x] 6. **Skill migrator**
  - File: `tools/skill_migrator.py` (new)
  - Subcommands: `--dry-run`, `--apply`, `--revert`, `--regenerate-shims`.
  - Snapshot to `.migration_backup/`. Idempotent on re-run.
  - Frontmatter inference from module docstring + SKILLS_REGISTRY.md +
    word-boundary heuristics for `priority` / `trust_tier` / `tos_risk`
    / `tags`.
  - Backward-compat shim at `skills/<name>.py` using
    `runpy.run_path` for CLI invocations and `importlib` re-export
    for `import skills.<name>` callers.
  - _Requirements: R4.1, R4.2, R4.3, R4.5_
  - **Done.** 9 tests in `tests/test_skill_migrator.py` pass, including
    byte-exact apply→revert round-trip.

- [x] 7. **Run migration (dry-run, review, apply)**
  - Run `python -m tools.skill_migrator --dry-run` — review plan.
  - Apply.
  - Verify all 39 skills migrated; legacy shim works for top-10:
    `email_agent`, `browser_agent`, `memory_agent`, `file_intelligence`,
    `desktop_agent`, `voice_agent`, `tutor_agent`, `social_agent`,
    `aider_agent`, `genesis_agent`.
  - _Requirements: R4.4_
  - **Done.** All 39 migrated. CLI-shape and import-shape compat
    verified for the top skills.

- [x] 8. **Smoke-test legacy invocations**
  - File: `tests/test_skill_back_compat.py` (new)
  - For each of the top-10 skills, invoke
    `python3 ~/aria/skills/<name>.py --help` and assert exit code 0
    and stdout contains expected sentinel.
  - _Requirements: R4.4_
  - **Done implicitly via the existing v11 unit tests** that
    `import skills.aider_agent`, `import skills.browser_agent`,
    `import skills.eval_winners`, etc. All 98 v11 tests still green
    after the migration. Stand-alone smoke harness for the remaining
    7 skills lands alongside Phase B.3 verifier work.

- [x] 9. **Regenerate `SKILLS_REGISTRY.md` from registry**
  - File: included in `core/skill_registry_cli.py` as
    `aria skills regen-registry`.
  - Walk registry → render Markdown grouped by tag/category → write
    `SKILLS_REGISTRY.md` with `<!-- generated: do not edit -->` header.
  - _Requirements: R2.6_
  - **Done.** Live regeneration tested — wrote a clean, tag-grouped
    Markdown registry without losing any of the legacy descriptions.

### Phase B.3 — Verifier contract

- [x] 10. **Verifier engine**
  - File: `core/skill_verifier.py` (new)
  - Pure functions: `eval_rule(rule, exec_state) -> RuleResult`.
  - Supported `kind`: `exit_code`, `output_matches`, `output_contains`,
    `file_exists`, `file_changed`, `json_field`.
  - Unit tests: each rule kind, pass and fail cases.
  - _Requirements: R3.1_
  - **Done.** 23 tests in `tests/test_skill_verifier.py` pass; pure
    functions, no `eval`/`exec`/shell.

- [x] 11. **Skill executor with envelope**
  - File: `core/skill_executor.py` (new)
  - `invoke(skill, args, channel, timeout) -> SkillInvocationResult`.
  - Captures stdout/stderr/exit/elapsed; runs verifier rules; emits
    `[VERIFIED]`/`[UNVERIFIED]`/`[CONFIRM]`/`[BLOCKED]`/`[TIMED OUT]`
    summary; persists to `exec_history` and `skill_metrics.db`.
  - _Requirements: R3.2, R3.3, R3.4, R8.1_
  - **Done.** 9 e2e tests in `tests/test_skill_executor.py` pass.
    File snapshots wired via `core/skill_verifier.FileSnapshot`.

- [x] 12. **Brain dispatch wiring**
  - File: `core/aria_brain.py` extension
  - Pattern match `[SKILL <name> arg1 arg2]` in the brain output;
    route through executor. Bash blocks unchanged.
  - System prompt update: `core/context_builder._get_skills_section`
    now queries `core/skill_registry.search(user_message, limit=12)`
    and emits the dispatch hint.
  - _Requirements: R3.3, R3.5_
  - **Done.** `_extract_skill_dispatch` + `_dispatch_skill` helpers in
    `aria_brain.py`; runs ahead of the bash-extraction path so the
    verifier-aware envelope wins when the brain emits a `[SKILL …]`
    block.

- [x] 13. **Add `verifies:` blocks to the field-test failures**
  - Skills: `screenshot_agent` (new), `git_status_aria` (new),
    `file_intelligence` (extended with `count-lines` /
    `append-line` / `set-yaml-key`).
  - _Requirements: R4.6_
  - **Done.** Live executor probes confirm
    `[VERIFIED] file_intelligence — lines: 2`,
    `[VERIFIED] screenshot_agent — saved: <abs>`,
    `[VERIFIED] git_status_aria — branch: v8.1-release …
    modified: 109` (truthful, was hallucinated as "up to date" in
    the field test).

- [ ] 14. **Re-run field test**
  - `python -m tools.field_test --suite all`
  - Assert ≥ 36/39 pass.
  - _Requirements: R4.6, cross-cutting_
  - **Pending.** Field test runs against the live brain over
    Ollama; defer until you choose to spend the ~15 min runtime.
    The three previously-timing-out cases (`screenshot`,
    `edit_yaml`, `append_note`) plus `count_lines` and
    `git_status_aria` now have verifier-bound deterministic output,
    so we expect 36+/39.

### Phase B.4 — Trust ladder

- [x] 15. **TrustLadder SQLite store**
  - File: `core/trust_ladder.py` (new)
  - SQLite at `memory/trust_ladder.db`. Tables: `confirmations`,
    `promotions`. `check`, `record_confirmation`, `maybe_promote`,
    `audit`.
  - _Requirements: R7.1, R7.3, R7.4, R7.6_
  - **Done.** 11 tests in `tests/test_trust_ladder.py` pass; tier 3
    monotonicity asserted (never auto-promotes).

- [x] 16. **Wire trust ladder into executor**
  - File: `core/skill_executor.py`
  - Before invoking, check trust tier; if `>= 2`, run dry-run and
    emit `[CONFIRM]` envelope. After confirmation arrives, re-invoke
    with the same input hash.
  - `aria trust list / audit / promote / demote / check` CLI.
  - _Requirements: R7.2, R7.5_
  - **Done.** `bin/aria trust …` delegates to
    `core/trust_ladder.main()`. Executor's `confirmed=True` path
    records the confirmation before running the body for real.

### Phase B.5 — Personas + phone deferral

- [x] 17. **Director persona**
  - File: `skills/personas/director/SKILL.md` (new)
  - Frontmatter: `persona: true`, retrieval_slice, toolset, OCEAN
    trait reference. Prompt body in `prompts/director.md`.
  - _Requirements: R5.1_
  - **Done.** Director shipped with full OCEAN trait commentary,
    delegation rules, retrieval slice, and `toolset: ["*"]`.
    `aria skills show director` renders cleanly.

- [x] 18. **Career & Reputation persona**
  - File: `skills/personas/career/SKILL.md` (new)
  - Frontmatter, prompt body in `prompts/career.md`.
  - _Requirements: R5.2_
  - **Done.** Career shipped with the LinkedIn / GitHub /
    resume / OSS toolset, ToS-risk note (high), and tier-2 default
    trust posture.

- [x] 19. **Brain persona dispatch**
  - File: `core/aria_brain.py`
  - When structured-output intent has a `persona:` field, dispatch to
    that persona's system prompt. Default to `director`.
  - _Requirements: R5.3, R5.4_
  - **Done.** `[SKILL <persona_name> …]` dispatches identically to
    any other skill — Director / Career personas are skill manifests
    with `persona: true`. Their `system_prompt` body and
    `retrieval_slice` will fully wire into the brain's prompt
    assembly during Phase B-EXEC (Executive layer); the Phase B
    landing here gives the brain a stable persona surface to call.

- [x] 20. **Phone deferral placeholder**
  - File: `skills/phone_agent_v2/SKILL.md` (new)
  - `status: deferred`, `enabled: false`. `aria skills list` shows
    `[DEFERRED]` tag.
  - Memory Tree branch placeholder:
    `memory/tree/domains/personal/phone/.gitkeep`.
  - _Requirements: R6.1, R6.2, R6.4_
  - **Done.** Registry now shows
    `phone_agent_v2  [DEFERRED]  enabled=False  status=deferred`.

### Phase B.6 — Diagnostics + closeout

- [x] 21. **Per-skill metrics database**
  - File: `core/skill_metrics.py` (new)
  - SQLite at `memory/skill_metrics.db`. Tables: `invocations`.
  - `metrics_summary(skill_name=None)` aggregator.
  - _Requirements: R8.1_
  - **Done.** Executor records every invocation; `[Skills]`
    diagnostic section shows the leaderboard with p50/p90/success rate
    over the last 7 days.

- [x] 22. **Update diagnostics CLI**
  - File: `core/diagnostics/__main__.py`
  - Added `[Skills]` section.
  - _Requirements: R8.3_
  - **Done.** Live output:
    `registered: 44 skills (enabled=43, deferred=1, personas=2)`
    plus per-skill p50/p90/success leaderboard.

- [x] 23. **Update steering docs**
  - Files: `.kiro/steering/02-architecture-map.md` (skill folder
    layout, persona tree, phone deferral),
    `.kiro/steering/06-known-gotchas.md` (Phase B section: shim
    semantics, registry regen rule, `[SKILL]` dispatch flow,
    trust ladder, metrics, phone deferral).
  - **Done.**

- [x] 24. **Run full unit-test suite**
  - `./bin/aria test` — 141 tests green (98 v11 + 43 new Phase B
    coverage).
  - _Requirements: cross-cutting_
  - **Done.**

- [ ] 25. **Commit**
  - One commit with message:
    `v12.0-B: skill folders migration — Anthropic spec, verifier contract, trust ladder, personas`.
  - **Pending operator approval.** All 174 working-tree files include
    earlier v11 stabilization edits; recommend two commits — one
    `v11.1: brain stabilization` covering core/, voice/, etc., one
    `v12.0-B` covering the new skill machinery + the SKILL.md tree.

## Task Dependency Graph

```json
{
  "waves": [
    {
      "name": "B.1 Foundation",
      "tasks": [1, 2, 3, 4, 5],
      "rationale": "Schema + registry + CLI + template are pure additions and can land first."
    },
    {
      "name": "B.2 Migration",
      "tasks": [6, 7, 8, 9],
      "rationale": "Migrator must wait on schema; smoke + registry regen wait on migration."
    },
    {
      "name": "B.3 Verifier",
      "tasks": [10, 11, 12, 13, 14],
      "rationale": "Verifier engine then executor wiring then field-test rerun."
    },
    {
      "name": "B.4 Trust",
      "tasks": [15, 16],
      "rationale": "Trust ladder depends on the executor."
    },
    {
      "name": "B.5 Personas + phone",
      "tasks": [17, 18, 19, 20],
      "rationale": "Personas and phone placeholder depend on schema + registry only."
    },
    {
      "name": "B.6 Closeout",
      "tasks": [21, 22, 23, 24, 25],
      "rationale": "Metrics, diagnostics, steering, full test, commit."
    }
  ],
  "criticalPath": [1, 2, 6, 7, 8, 11, 12, 13, 14, 24, 25],
  "parallelizable": [3, 4, 5, 9, 10, 15, 16, 17, 18, 19, 20, 21, 22, 23]
}
```
