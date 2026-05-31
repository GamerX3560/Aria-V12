# Implementation Plan: ARIA v12.0-FINISH

## Overview

15 tasks across four sub-phases. Persona payload first (closes Phase
B-EXEC Task 10), then the 5 specialist personas, then the
`reflect_with_me` TALK skill, then the `resume_builder` EARN skill.
Each task references its requirement (`R1.1` etc.).

No new pip dep beyond `rendercv>=2.8,<3`. ~30 new tests target.

## Notes

- All persona body files print one sentinel line so the verifier
  passes; persona dispatch is a true skill invocation, not a special
  case.
- `reflect_with_me` and `resume_builder` are the first
  v12 skills that read from the live Memory Tree (will return
  no-leaves until Phase F integrations land — both fail gracefully).
- Smoke-test hook fires after every task (`pytest test_aria.py -x -q`).

## Tasks

### F.1 — Persona dispatch payload (Phase B-EXEC Task 10 carry-over)

- [x] 1. **Extend `SkillInvocationResult` with `persona_payload`**
  - File: `core/skill_executor.py`
  - Add `persona_payload: dict | None = None` to the result dataclass
    / Pydantic model (whatever ships).
  - In `invoke()`, after the normal verifier path completes, check
    `registry.get(name).frontmatter.persona is True`; if so, attach
    `{name, system_prompt, retrieval_slice, ttl_turns: 1}`.
  - Persona dispatch SHALL bypass trust-ladder check (R1.3).
  - _Requirements: R1.1, R1.3_

- [x] 2. **`SkillRegistry.is_persona(name)` helper**
  - File: `core/skill_registry.py`
  - Tiny: `return self.get(name).frontmatter.persona == True`
    with None-safety.
  - _Requirements: R1.1_

- [x] 3. **Brain-side hook: `pending_persona` + `_apply_persona_prompt`**
  - File: `core/aria_brain.py`
  - Add `self.pending_persona: PersonaPayload | None = None` to
    `__init__`.
  - Add `_apply_persona_prompt(default)` returning either
    `pending_persona.system_prompt` (and decrementing ttl) or
    `default`.
  - Wire `_on_skill_result` (or the existing skill-result handler)
    to capture the persona payload from the executor.
  - **Failure-closed**: any attribute miss falls through to default,
    never raises.
  - _Requirements: R1.1, R1.2, R1.4_

- [x] 4. **Splice `_apply_persona_prompt` into `context_builder`**
  - File: `core/context_builder.py`
  - The function that assembles the system prompt for the next turn
    SHALL call `brain._apply_persona_prompt(default)` once.
  - When the brain isn't yet initialised (test harness, first boot),
    return default unchanged.
  - _Requirements: R1.1, R1.2_

- [x] 5. **Tests for persona dispatch**
  - File: `tests/test_persona_dispatch.py`
  - 8 cases:
    1. dispatch persona → next turn uses persona prompt
    2. ttl decrements; turn after that returns default
    3. dispatch a non-persona skill → no payload, default stays
    4. persona dispatch bypasses trust-ladder (tier-3 persona ok)
    5. brain w/ no pending_persona → default unchanged
    6. malformed persona payload → fall through to default,
       no exception
    7. legacy ARIABrain w/o `pending_persona` attr → default
    8. registry.is_persona("missing") returns False
  - _Requirements: R1.1-R1.4_

### F.2 — Specialist personas (5 of 7)

- [x] 6. **Persona scaffolding helper**
  - File: `tools/persona_scaffold.py` (new) — small dev-only utility
  - Generates `skills/personas/<name>/{SKILL.md, skill.py}` from a
    short YAML profile (slice, toolset, trust_tier, prompt-body
    file). Idempotent.
  - We use it once to generate the five persona folders, then it
    sits as a maintenance tool.
  - _Requirements: R2.1-R2.5_

- [x] 7. **`personas/finance` persona**
  - Files: `skills/personas/finance/SKILL.md`,
    `skills/personas/finance/skill.py` (one-liner sentinel),
    `skills/personas/finance/prompts/finance.md` (full body).
  - Slice: `domains/finance`, `domains/work/upwork`, `domains/work/freelance`.
  - Toolset: `finance_import` (placeholder), `earnings_finder`
    (placeholder), `file_intelligence`, `memory_agent`.
  - trust_tier 2.
  - _Requirements: R2.1_

- [x] 8. **`personas/business` persona**
  - Files: same shape.
  - Slice: `domains/business`.
  - Toolset: `file_intelligence`, `web_research`, `email_agent`,
    `memory_agent`.
  - trust_tier 2.
  - _Requirements: R2.2_

- [x] 9. **`personas/research` persona**
  - Files: same shape.
  - Slice: `domains/research`, `domains/learning`.
  - Toolset: `deep_research_agent`, `tutor_agent`, `web_research`,
    `firecrawl_scraper`.
  - trust_tier 1.
  - _Requirements: R2.3_

- [x] 10. **`personas/content` persona**
  - Files: same shape.
  - Slice: `domains/content`, `domains/social_media`.
  - Toolset: `content_studio` (placeholder), `web_research`,
    `file_intelligence`.
  - trust_tier 2.
  - _Requirements: R2.4_

- [x] 11. **`personas/health` persona**
  - Files: same shape.
  - Slice: `domains/personal/health`, `domains/personal/habits`.
  - Toolset: `memory_agent`, `file_intelligence`, `web_research`.
  - trust_tier 1.
  - _Requirements: R2.5_

- [x] 12. **Personas appear in registry + tests**
  - Run `aria skills regen-registry`.
  - File: `tests/test_personas.py` — 7 cases:
    1-5. each persona parses + appears in registry
    6. `aria skills list --personas` filter returns 7 (Director +
       Career + 5 new)
    7. each persona's `verifies` rule passes against its body's
       sentinel output
  - _Requirements: R2.6_

### F.3 — `reflect_with_me` TALK skill

- [x] 13. **`reflect_with_me` skill**
  - Files: `skills/reflect_with_me/SKILL.md`,
    `skills/reflect_with_me/skill.py`.
  - SKILL.md: trust_tier 1, verifies `[exit_code==0,
    output_contains("reflection saved at")]`, persona false,
    priority USER_INPUT.
  - skill.py: per design.md § 3.2 — gather leaves, token-juice each,
    assemble REFLECT_PROMPT, call `core.ollama_client.ollama.chat`,
    parse JSON tolerantly, save leaf via `MemoryTree.add_leaf`.
  - **Empty-tree path** prints fallback + exits 0 (verifier marks
    UNVERIFIED, brain narrates truthfully).
  - **Brain-unreachable path** prints `[reflect] brain unavailable`
    + exits 0 (same — UNVERIFIED, narrated).
  - File: `tests/test_reflect_with_me.py` — 6 cases:
    1. happy path: 3 fixture leaves, mocked brain → save leaf,
       `output_contains("reflection saved at")`.
    2. empty tree → fallback message, no save, verifier UNVERIFIED.
    3. brain mocked to raise → fallback message, exit 0.
    4. JSON parse failure → use raw text as single question,
       still saves.
    5. token budget cap → leaves trimmed at boundary.
    6. `--print-only` → questions printed, no leaf saved.
  - _Requirements: R3.1-R3.5_

### F.4 — `resume_builder` EARN skill

- [x] 14. **`resume_builder` skill**
  - Files:
    - `skills/resume_builder/SKILL.md`
    - `skills/resume_builder/skill.py`
    - `skills/resume_builder/templates/identity_to_rendercv.yaml.j2`
      (Jinja template that maps identity.yaml → RenderCV YAML)
  - Add `rendercv>=2.8,<3` to `requirements.txt`.
  - skill.py per design.md § 4. CLI:
    `python3 ~/aria/skills/resume_builder/skill.py
       --output ~/aria/out/resume.pdf
       [--theme engineeringresumes] [--polish]`
  - Verifier: `[exit_code==0,
    output_matches("^Resume rendered: .+\\.pdf$"),
    file_exists("$OUTPUT_PATH")]`.
  - Polish path: opt-in, fail-open, off by default.
  - File: `tests/test_resume_builder.py` — 9 cases:
    1. identity.yaml → rendercv yaml mapping happy path
    2. FILL_IN placeholders skipped cleanly
    3. theme override accepted
    4. `--polish` off → no brain calls (assert via mock)
    5. `--polish` on, brain returns valid rewrite → bullet replaced
    6. `--polish` on, brain returns "I'd be happy to ..." →
       original kept
    7. RenderCV missing on PATH → graceful `[UNVERIFIED]`,
       captured stderr in stdout
    8. RenderCV exit non-zero → `[UNVERIFIED]`, stderr ≤2 kB
    9. End-to-end fixture: render to a tmpdir, assert PDF exists
       and is non-empty (skipped on CI; runs locally)
  - _Requirements: R4.1-R4.7_

### F.5 — Closeout

- [x] 15. **Diagnostics + steering + full test pass**
  - File: `core/diagnostics/__main__.py` — `[Skills]` block now
    shows `personas: N` separately from `skills: M`.
  - File: `bin/aria` — `aria skills list --personas` filter wired.
  - Files: `.kiro/steering/02-architecture-map.md`,
    `06-known-gotchas.md` updated with the persona-payload TTL,
    the empty-tree fallback in `reflect_with_me`, the
    rendercv pin.
  - Run `./bin/aria test` — expect **279 / 279 passing**
    (249 prior + 30 new).
  - Update `.kiro/specs/aria-v12-vision/roadmap.md` —
    mark `B-EXEC Task 10`, `C-PERSONAS`, `TALK (reflect_with_me)`,
    `EARN-RESUME` as ✅ done.
  - Update `.kiro/HANDOFF.md` (if requested by operator) to point
    at the next phase (Phase F — Gmail adapter).
  - _Requirements: R5.2, R5.4_

## Task Dependency Graph

```json
{
  "waves": [
    {
      "name": "F.1 Persona payload",
      "tasks": [1, 2, 3, 4, 5],
      "rationale": "Executor + registry + brain + context_builder + tests. Tasks 1-2 in parallel; 3-4 wait on 1; 5 waits on 4."
    },
    {
      "name": "F.2 Personas",
      "tasks": [6, 7, 8, 9, 10, 11, 12],
      "rationale": "Scaffold helper first. The 5 personas are independent (parallel). Test wave waits."
    },
    {
      "name": "F.3 reflect_with_me",
      "tasks": [13],
      "rationale": "Independent of F.2; needs MemoryTree (already shipped)."
    },
    {
      "name": "F.4 resume_builder",
      "tasks": [14],
      "rationale": "Independent. Needs rendercv install."
    },
    {
      "name": "F.5 Closeout",
      "tasks": [15],
      "rationale": "Diagnostics + steering + full test pass + roadmap update."
    }
  ],
  "criticalPath": [1, 3, 4, 5, 12, 13, 14, 15],
  "parallelizable": [2, 6, 7, 8, 9, 10, 11]
}
```
