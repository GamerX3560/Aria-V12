# ARIA v12.0-FINISH — Requirements

> Close out the v12.0 milestone. Per `vision.md` § "Versioning philosophy"
> and `roadmap.md` "Sequencing notes," v12.0 ships when these are done:
> Phase B + B-EXEC + D-MONOLOGUE + C + C-PERSONAS + D + TRUST + 1 TALK +
> 1 EARN. The first six are shipped. This spec ships the rest:
>
> - C-PERSONAS — the remaining 5 specialist personas (Director +
>   Career are already live; need Finance, Operator-business,
>   Research-and-Learning, Content-Studio, Health-and-Habits).
> - TALK — one conversation-mode skill (`reflect_with_me`).
> - EARN-RESUME — one earnings-track skill (`resume_builder` via
>   RenderCV).
> - PERSONA-DISPATCH (Phase B-EXEC Task 10 carry-over) — wire the
>   verifier-aware executor's persona payload back into the brain so
>   `[SKILL <persona>]` actually changes the system prompt for the
>   next turn.
>
> Out of scope (per operator instruction this session): Phase C
> compaction (needs ≥1 night of leaves), phone reactivation. Out of
> scope by phase boundary: Phase F (integrations), Phase E (failure-
> tag remediation router), Phase H (vision routing), Phase I (Hindi
> voice), Phase J (PWA).

## R1 — Persona dispatch payload (B-EXEC Task 10 carry-over)

### R1.1 Verifier envelope carries persona system prompt
- WHEN the brain emits `[SKILL <persona-name> ...]` AND the registry
  entry has `persona: true`,
- THEN `core/skill_executor.invoke()` SHALL return a
  `SkillInvocationResult` that includes the persona's `system_prompt`
  body in a new `persona_payload` field,
- AND the brain SHALL prepend that persona system prompt to the next
  turn's context before invoking the LLM,
- AND on the turn after that, the brain SHALL revert to the default
  system prompt unless the persona was re-dispatched.

### R1.2 Default fallback when no persona dispatched
- WHEN no `[SKILL <persona>]` was dispatched in the previous turn,
- THEN the brain SHALL use the `Director` persona prompt as the
  default conversational front,
- AND when `Director` SKILL.md is missing, the brain SHALL fall back
  to the legacy `core/aria_brain` system prompt byte-identically.

### R1.3 Trust ladder ignores persona dispatch
- WHEN the executor dispatches a persona skill (`persona: true`),
- THEN the trust-ladder check SHALL be bypassed (persona dispatch is
  pure prompt swap, no side effects),
- AND `skill_metrics` SHALL still record the invocation for the
  leaderboard.

### R1.4 Persona dispatch is non-recursive
- WHEN a persona's prompt body contains text that looks like
  `[SKILL <persona>]`,
- THEN the brain SHALL NOT auto-dispatch a second persona on the
  same turn,
- AND only operator-visible turns may switch personas.

## R2 — Specialist personas (5 of 7)

### R2.1 Finance & Earnings persona
- WHEN the operator asks about finance, money, spend tracking,
  freelance / earnings ideas, invoices,
- THEN the brain SHALL be able to dispatch
  `[SKILL personas/finance ...]`,
- AND `skills/personas/finance/SKILL.md` SHALL declare a retrieval
  slice over `domains/finance/`, `domains/work/upwork/`, and
  `domains/work/freelance/`,
- AND a toolset including `finance_import`, `earnings_finder`
  (placeholder, full skill ships in Phase EARN-* later),
- AND a tier-2 default trust posture for any outbound action.

### R2.2 Business Operator persona
- WHEN the operator asks about a specific venture's status / roadmap /
  outreach,
- THEN the brain SHALL be able to dispatch
  `[SKILL personas/business ...]`,
- AND the persona SHALL declare a retrieval slice over
  `domains/business/<venture-name>/` (slug-routed).

### R2.3 Research & Learning persona
- WHEN the operator asks for paper distillation, deep research,
  domain learning, awesome-list mining,
- THEN the brain SHALL be able to dispatch
  `[SKILL personas/research ...]`,
- AND its toolset SHALL include `deep_research_agent`,
  `tutor_agent`, `web_research`, the existing skill registry's
  search tools,
- AND retrieval slice covers `domains/research/`,
  `domains/learning/`.

### R2.4 Content Studio persona
- WHEN the operator asks for video brief / script / thumbnail
  prompt / SEO description / schedule planning,
- THEN the brain SHALL be able to dispatch
  `[SKILL personas/content ...]`,
- AND retrieval slice covers `domains/content/`,
  `domains/social_media/`.
- The persona's toolset SHALL be a placeholder pointing to
  `content_studio` (future Phase EARN-CONTENT).

### R2.5 Health & Habits persona
- WHEN the operator asks about sleep / activity / mood / habits /
  nudges,
- THEN the brain SHALL be able to dispatch
  `[SKILL personas/health ...]`,
- AND retrieval slice covers `domains/personal/health/`,
  `domains/personal/habits/`.

### R2.6 Personas appear in registry
- All 5 personas SHALL parse with `core.skill_schema.parse_skill_md`
  without errors,
- AND `aria skills list` SHALL show them under
  `skills/personas/<name>/`,
- AND `aria skills show <name>` SHALL render the prompt body and
  declared slice / toolset.

## R3 — TALK — `reflect_with_me` skill

### R3.1 Guided weekly reflection
- WHEN the operator runs `aria skills run reflect_with_me`
  (or the brain dispatches `[SKILL reflect_with_me]`),
- THEN the skill SHALL pull the last 7 days of leaves from
  `core.memory_tree.list_leaves(since=<7d>, max=20)`,
- AND ask the operator (via stdout / Telegram / voice — channel-aware)
  3 reflection questions that reference specific leaves by name,
- AND save the conversation as a new leaf at
  `domains/personal/reflections/reflect_<yyyy-mm-dd>.md`
  via `MemoryTree.add_leaf()`.

### R3.2 Failure-closed
- WHEN the Memory Tree is empty (no leaves match) OR disabled,
- THEN the skill SHALL emit a graceful fallback message ("nothing
  filed in the last 7 days yet — talk to me about what you've been
  working on instead") and run a generic reflection with no leaf
  references,
- AND SHALL NOT raise.

### R3.3 Verifier rules
- The skill SHALL declare verifies:
  - `exit_code == 0`
  - `output_contains("reflection saved at")`
- so the brain quotes the saved-leaf path verbatim instead of
  paraphrasing.

### R3.4 Trust tier
- The skill SHALL be `trust_tier: 1` (reversible — leaf can be deleted
  or rewritten).

### R3.5 Token budget
- The skill SHALL pass each leaf through
  `core.token_juice.compress(kind="markdown")` before assembling the
  reflection prompt,
- AND total prompt tokens SHALL be capped at 4 000 (configurable).

## R4 — EARN — `resume_builder` skill (RenderCV)

### R4.1 Reads from identity.yaml + Memory Tree
- WHEN the operator runs
  `aria skills run resume_builder --output ~/aria/out/resume.pdf`,
- THEN the skill SHALL load `identity.yaml` for `profile`, `education`,
  `skills`, `projects`, `experience`, `goals`,
- AND optionally pull recent leaves under `domains/work/` and
  `domains/learning/` for "recent activity" hints,
- AND assemble a RenderCV-compliant YAML payload at
  `~/aria/out/resume_data.yaml`.

### R4.2 RenderCV invocation
- WHEN the YAML is built,
- THEN the skill SHALL invoke `rendercv render <yaml> --output-folder
  <out>` via subprocess,
- AND SHALL return the absolute path of the produced PDF in stdout
  on `[VERIFIED]`.
- The skill MUST NOT call the LLM in the hot path (RenderCV is
  deterministic).

### R4.3 Theme & ATS compliance
- The skill SHALL default to the `engineeringresumes` theme
  (single-column, ATS-tested by RenderCV upstream),
- AND accept `--theme <name>` to override,
- AND fall back to the bundled default if Typst rejects the chosen
  theme.

### R4.4 Failure-closed
- WHEN RenderCV exits non-zero,
- THEN the skill SHALL emit `[UNVERIFIED]` with the captured stderr
  inline (truncated to 2 kB) so the brain quotes the real error
  instead of guessing.

### R4.5 Verifier rules
- The skill SHALL declare:
  - `exit_code == 0`
  - `output_matches("^Resume rendered: .+\\.pdf$")`
  - `file_exists("$OUTPUT_PATH")`
- so the brain quotes the path verbatim.

### R4.6 LLM-backed bullet rewrite (optional, opt-in)
- WHEN the operator passes `--polish` AND `aria-qwen` is reachable,
- THEN the skill SHALL submit each bullet through the brain at
  `Priority.BATCH` with a tight system prompt
  ("rewrite this resume bullet to be ATS-friendly, action-verb start,
  ≤ 140 chars; reply only the rewrite"),
- AND the rewrite SHALL preserve the YAML schema (skill MUST
  re-validate before passing to RenderCV),
- AND the polish path SHALL fail-open (return original text on any
  brain error or schema violation).

### R4.7 Trust tier
- `trust_tier: 1` — pure-output, no outbound network or destructive
  effect on the operator's accounts.

## R5 — Cross-cutting

### R5.1 No new pip dep beyond rendercv
- The only new pip dep this phase SHALL be `rendercv` (which pulls
  ruamel-yaml, markdown, phonenumbers, pydantic-extra-types,
  email-validator, dnspython — all small, all pure-python or
  binary wheels readily on Arch).

### R5.2 Tests
- ≥ 30 new tests SHALL cover R1 (persona dispatch payload),
  R3 (reflect_with_me), R4 (resume_builder),
- AND existing 249 tests SHALL remain green.

### R5.3 Disable knob
- A config block `personas:` in `config.yaml` (default empty) SHALL
  let the operator turn individual personas on / off,
- AND `resume_builder.polish: false` (default) SHALL keep the
  resume path 100 % offline / deterministic.

### R5.4 Diagnostics
- `aria diagnostics` `[Skills]` section SHALL show persona count
  separate from regular skill count,
- AND `aria skills list --personas` SHALL filter to persona-only
  rows.
