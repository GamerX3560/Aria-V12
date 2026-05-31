---
name: reflect_with_me
description: Guided weekly reflection driven by recent Memory Tree leaves
priority: USER_INPUT
trust_tier: 1
tos_risk: low
enabled: true
verifies:
- kind: exit_code
  spec: "0"
- kind: output_contains
  spec: "reflection saved at"
inputs:
- days
- print_only
outputs: domains/personal/reflections/reflect_<yyyy-mm-dd>.md
tags:
- conversation
- reflection
- memory_tree
examples:
- run a weekly reflection with me
- reflect on what i've been working on this week
---

# reflect_with_me

Weekly reflection driven by what's actually in the operator's Memory
Tree, not generic prompts. Pulls the last N days of leaves, asks the
brain for three reflection questions that reference specific leaves
by name, then saves the conversation as a new leaf at
`domains/personal/reflections/reflect_<date>.md`.

## CLI

```
python3 ~/aria/skills/reflect_with_me/skill.py [--days N] [--print-only]
```

* `--days N` — how far back to pull leaves (default 7).
* `--print-only` — generate the questions but skip saving the leaf.

## Behaviour

* When the Memory Tree is empty for the time window, prints a
  graceful fallback ("nothing filed yet — talk to me about what
  you've been working on instead") and exits 0. The verifier marks
  the run as `[UNVERIFIED]` (no "reflection saved at" line) and the
  brain narrates that truthfully.
* When the brain (Ollama) is unreachable, prints
  `[reflect] brain unavailable` and exits 0. Same UNVERIFIED outcome.
* When everything works, prints the three questions, saves the
  reflection leaf, and prints `reflection saved at <path>`.

## Token budget

Each leaf passes through `core.token_juice.compress(kind="markdown")`
before assembly. Hard cap of ~3 500 tokens (≈ 14 kB) before the brain
call.
