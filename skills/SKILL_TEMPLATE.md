<!-- Reference template — `python -c "from core.skill_schema import schema_template; print(schema_template())"` regenerates this file. -->

# SKILL.md template (ARIA v12 / Anthropic agent skills spec)

Every skill is a folder under `skills/<name>/` containing at minimum a
`SKILL.md` file. Anthropic's agent skills spec uses YAML frontmatter for
progressive disclosure — the registry parses just the metadata for every
skill at boot, then loads the body only when a skill is *triggered*.

ARIA extends the spec with three concepts:

1. **`priority`** — which `core/scheduler.py` queue this skill runs at
   (`VOICE` / `USER_INPUT` / `SERVICE` / `BATCH`).
2. **`trust_tier`** — `0..4`, drives dry-run + confirmation behavior
   through `core/trust_ladder.py`.
3. **`verifies:`** — declarative rules the executor evaluates against
   stdout/exit/fs *before* the brain narrates a result.

## Minimum SKILL.md

```yaml
---
name: example_skill
description: One-sentence summary the brain reads at intent time.
---

# example_skill

Body text. Loaded only once the skill triggers.
```

## Full template (every key)

```yaml
---
name: example_skill                       # required, lowercase snake_case
description: |                            # required
  Send and read emails via the Gmail API.

version: 1.0.0
enabled: true
status: active                            # active | experimental | deferred | deprecated

priority: USER_INPUT                      # VOICE | USER_INPUT | SERVICE | BATCH
body: skill.py                            # body filename inside the skill folder
cli: python3 ~/aria/skills/example_skill.py --send|--read

inputs: ["query?", "limit?"]              # informational; brain may pass them in
outputs: schemas/example_result.json      # optional Pydantic schema reference
examples:
  - "Send a self-test email"
  - "Read my latest 3 emails"

# Verifier contract — executor evaluates these BEFORE the brain narrates
verifies:
  - kind: exit_code
    spec: "0"
  - kind: output_matches
    spec: '^Sent ✓'
    description: Successful sends start with `Sent ✓`
  # Other kinds:
  #   - output_contains: spec is a substring
  #   - file_exists:     spec is a filesystem path
  #   - file_changed:    spec is a path; the executor records mtime before/after
  #   - json_field:      spec is "<jsonpath> == <value>"

# Trust ladder
trust_tier: 2                             # 0=read 1=reversible 2=outbound 3=destructive 4=first-time
trust_promotion_after: 3                  # auto-promote after N successful confirmations
requires_confirmation: false              # always ask, even after promotion
tos_risk: low                             # low | medium | high  (per-integration)

# Classification + search
tags: [communication, email, gmail]
compress:                                  # TokenJuice rule overlay (Phase C)
  email_quote_dedupe: true
  url_shorten: true

# Persona-only fields (omit unless persona: true)
persona: false
retrieval_slice: ["root", "branches"]      # which Memory Tree levels this persona reads
toolset: ["*"]                              # which other skills this persona may dispatch
system_prompt: |
  You are <persona name>. <one paragraph of voice / tone / scope>.
  ...
---

# example_skill

Body of the skill — Markdown understood by the brain. Loaded only when
the skill is triggered (progressive disclosure). Keep this short and
operational; long-form docs live alongside in `docs/` if needed.

## Inputs / Outputs / Notes

(Whatever the brain or the human author needs to know.)
```

## Folder layout

```
skills/<name>/
├── SKILL.md          # frontmatter + body (this file)
├── skill.py          # default body filename; configurable via `body:` frontmatter
├── schemas/          # optional Pydantic schemas referenced by `outputs`
├── prompts/          # optional skill-specific prompt files
├── tests/            # optional pytest fixtures
└── scripts/          # optional helper scripts the body shells out to
```

## Authoring workflow

1. Drop a `SKILL.md` into a new folder.
2. Run `aria skills regen-registry` to refresh `SKILLS_REGISTRY.md`.
3. Run `aria skills show <name>` to confirm the registry parsed it.
4. Add `verifies:` rules so the brain narrates verbatim instead of
   summarizing.
5. Wire the body — either a CLI-shaped argv interface (compatible with
   the legacy `python3 ~/aria/skills/<name>.py …` pattern) or a
   `run(**kwargs) -> SkillResult` callable, or both.
