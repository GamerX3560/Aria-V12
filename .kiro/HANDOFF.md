# ARIA — Handoff to next session

**Last session ended:** 2026-05-31
**Operator:** Mangesh Choudhary (GamerX)
**Workspace:** `/home/gamerx/aria` on Arch Linux + Hyprland
**Branch:** `v8.1-release` (uncommitted changes — see "§7 Working tree")
**Test suite:** **249 / 249 passing** (was 98 at v11.1; +151 tests across Phase B / B-EXEC / D-MONOLOGUE / C)

> **Read this first when you resume.** The full vision is in
> `.kiro/specs/aria-v12-vision/`. Per-phase specs are in
> `.kiro/specs/aria-v12-phase-*/`. The runtime gotchas are in
> `.kiro/steering/06-known-gotchas.md`. **§14 has the exact next step.**

---

## §1 What ARIA is — 60-second version

A fully local agentic OS for the operator's Arch Linux desktop:

- **One LLM** — `aria-qwen:latest` (custom Modelfile wrapping qwen3.5:4b)
  served by Ollama on the AMD RX 6600 (8 GB VRAM, ROCm).
- **One brain** (`core/aria_brain.py`) reachable through Telegram, voice,
  CLI, and an MCP server (Claude Desktop / Cursor / Aider).
- **Single-GPU rule** — every LLM call funnels through `core/scheduler.py`
  (`Semaphore(1)`). No two callers can race the runner.
- **44 skills** at `skills/<name>/SKILL.md` (Anthropic spec) covering
  browser, email, phone (deferred), desktop, screenshots, deep research,
  tutor, voice, etc. Plus 2 personas: **Director** (default voice) and
  **Career & Reputation** (LinkedIn / GitHub / resume).
- **v12 autonomy layer** (NEW since the previous handoff):
  - **Goal stack** (`core/goal_stack.py`) — 3-tier SQLite store
    (standing / short_term / atomic), seeded from `identity.yaml`.
  - **Executive layer** (`core/executive.py`) — autonomous tick loop
    that dispatches skills against goals at BATCH priority.
  - **Inner monologue** (`core/inner_monologue.py`) — confidence-gated
    proactive speech (default 0.7).
  - **Personality engine** (`core/personality_ocean.py`) — Big Five
    OCEAN trait vector + anti-drift detector.
- **v12 memory layer** (NEW): **Memory Tree** + **TokenJuice** + **Auto-fetch**.
  See §5.
- **Memory** — SQLite knowledge graph (`memory/knowledge.db`),
  Mem0/Qdrant vector store, append-only `exec_history.jsonl`,
  conversation sessions, versioned prompts, LLMLingua-2 context
  compression, **Memory Tree** (`memory/memory_tree.db` + Markdown vault
  at `memory/tree/`).
- **Self-improvement** — DSPy tuner, GEPA reflection loop, eval harness,
  skill discovery scanner, prompt rollback CLI.

**Hard constraints (NEVER VIOLATE):** single LLM resident, 16 GB RAM
ceiling, no paid services in the hot path, every action verified
before the brain claims success, atomic writes for the Memory Tree,
verifier rules quoted verbatim by the brain (no paraphrase).

---

## §2 What we did THIS session (in order)

### 2.1 Phase B — Skill folders migration ✅ shipped

Migrated all 39 flat `skills/<name>.py` files to Anthropic-spec folders
(`skills/<name>/SKILL.md` + `skills/<name>/skill.py`). Built the
verifier-aware execution path so the brain quotes skill output verbatim
instead of hallucinating.

Modules added: `core/skill_schema.py`, `core/skill_registry.py`,
`core/skill_registry_cli.py`, `core/skill_executor.py`,
`core/skill_verifier.py`, `core/skill_metrics.py`,
`core/trust_ladder.py`, `tools/skill_migrator.py`. CLI:
`aria skills list / show / search / regen-registry / metrics`,
`aria trust list / audit / promote / demote / check`.

Verifier rules now bind the brain to the truth — added to
`file_intelligence` (count-lines, append-line, set-yaml-key),
`screenshot_agent` (new), `git_status_aria` (new), and the executor
itself (`exit_code == 0` is the floor). 5 of 6 field-test failures
fixed; the 6th (live email send) is a Phase F task.

Personas shipped: `skills/personas/director/SKILL.md`,
`skills/personas/career/SKILL.md`. Phone agent placeholder at
`skills/phone_agent_v2/SKILL.md` with `enabled: false, status: deferred`.

**Spec:** `.kiro/specs/aria-v12-phase-b-skill-folders/{requirements,design,tasks}.md`.
**Tests:** +43 (skill_schema, skill_registry, skill_executor, skill_verifier, trust_ladder, skill_migrator).

### 2.2 Phase B-EXEC + D-MONOLOGUE — Autonomy layer ✅ shipped

**Three new modules** that turn ARIA from task-runner into "persistent
intelligence with its own goals":

- `core/goal_stack.py` — SQLite at `~/aria/memory/goals.db`, append-only
  audit, idempotent seeding from `identity.yaml`. Singleton via
  `get_stack()`.
- `core/executive.py` — `Executive.start / stop / tick_once`. Three
  triggers: Time (heartbeat default 60s), Change (`on_memory_tree_leaf_added`,
  `on_skill_failure`, `on_integration_delta`), Message (`mark_user_active`).
  Submits decisions through the scheduler at `Priority.BATCH`. Records
  to `exec_history.jsonl` (`kind="executive.tick"`).
- `core/inner_monologue.py` — same shape as Executive but only decides
  whether to speak. Confidence ≥ 0.7, urgency, daily quota cap (default
  8/day). Every thought (sent or skipped) appends to
  `~/aria/memory/inner_thoughts.jsonl`.
- `core/personality_ocean.py` — Big Five trait vector loaded from
  `identity.yaml.personality.ocean` (defaults: O=0.85, C=0.85, E=0.40,
  A=0.75, N=0.20). Anti-drift detector is failure-closed (any
  exception → zero-drift report; never blocks the brain).

CLI: `aria goals list / add / close / seed`,
`aria executive status / run-once / recent`,
`aria personality show`. Diagnostics gained `[Goals] / [Executive] /
[Personality]` blocks.

**Standing goals seeded** from `identity.yaml` (6 entries): "Ship ARIA
v12 by August", "Grow GitHub presence", "Build a sustainable side
income stream", "Strengthen public reputation", "Stay healthy and
rested", "Keep ARIA learning".

**Spec:** `.kiro/specs/aria-v12-phase-bexec-dmono/{requirements,design,tasks}.md`.
**Tests:** +56. **One task (Persona dispatch payload) deferred** —
~30 LOC + 1 test, not on the v12.0 critical path.

### 2.3 Phase C — Memory Tree, TokenJuice, Auto-fetch ✅ shipped

**The local-first hierarchical Markdown vault** that gives the brain
narrative context without burning tokens or making cloud calls.

Reference repos cloned to `reference_repos/` and read for patterns:

- **OpenHuman** ([tinyhumansai/openhuman](https://github.com/tinyhumansai/openhuman)) — Memory Tree gitbook + pipeline shape. Content rephrased for compliance.
- **echovault** ([mraza007/echovault](https://github.com/mraza007/echovault)) — tiered FTS5+vector search (lifted with attribution comments).
- **napkin** ([Michaelliv/napkin](https://github.com/Michaelliv/napkin)) — 4-level progressive disclosure ladder.
- **A-Mem** ([WujiangXu/A-mem](https://github.com/WujiangXu/A-mem)) — Zettelkasten note frontmatter (NeurIPS 2025).

Modules added:

- `core/token_juice.py` — pre-LLM compression. trafilatura HTML→MD
  (markdownify fallback ordered first for `kind="email"` so URLs
  survive precision-mode), email-quote dedupe (default depth 2), URL
  shortening with `[link-N]` (footer dropped for emails to maximize
  brain-context compression), JSON minify, line-collapse +
  table-scaffolding strip. **Failure-closed** — any internal exception
  returns the original payload with a `notes:` entry, never raises.
  ≥50% reduction on a real 1.5kB marketing email.
- `core/memory_tree.py` — SQLite + FTS5 index alongside the Markdown
  vault under `~/aria/memory/tree/` (root.md → domains/<d>/_summary.md
  → leaves/<yyyy>/<mm>/<dd>/<source>_<digest12>.md). Atomic writes
  (tmp → fsync → rename → SQL transaction; on-disk rollback on SQL
  failure). Content-addressed chunk_ids (sha256[:12]). Tiered search
  (FTS-first; embed only when fewer than 3 strong FTS hits at score
  ≥0.15). Root → branch → leaf retrieve walker with token budget that
  stops at layer boundaries.
- `services/auto_fetch.py` — 20-min daemon. Three triggers (Time +
  Change + Message). `LocalDirectoryAdapter` watches
  `~/aria/vault/inbox/` and archives processed files. Quiet hours
  (default 02:00-06:00 local). Failure isolated per source via
  `_classify_failure` → `auth` / `timeout` / `network` /
  `runtime_error`. Watermark store as JSON (atomic rename) at
  `~/aria/memory/auto_fetch_watermarks.json`.

Wired into the brain: `core/context_builder.memory_tree_section(query,
max_tokens)` slotted ahead of `kg_facts_section`. Returns `""` when
disabled, so the v11.1 path is byte-identical when
`memory_tree.enabled=false`.

CLI: `aria memory list / show / search / stats / reindex`,
`aria fetch status / run-once`, `aria juice <file|->`. Diagnostics
gained `[Memory Tree] / [Auto-fetch]` blocks.

**Spec:** `.kiro/specs/aria-v12-phase-c-memory-tree/{requirements,design,tasks}.md`.
**Tests:** +52 (15 token_juice + 15 memory_tree + 10 search + 6 retrieve + 6 auto_fetch).
**One task (compaction) deferred** — needs ≥1 night of leaves to test
against; design settled in `design.md` § 6, drop into Phase C.x.

---

## §3 State of the repo (when this doc was written)

### 3.1 Git

- Branch: `v8.1-release`
- Upstream: `origin2/v8.1-release` (the operator's `GamerX3560/Aria-V11` repo)
- **194 modified files, 0 commits made this session.** All work sits in
  the working tree. Last commit on disk: `cea426d docs: add Kiro and
  Claude 4.7 handoff documentation`.
- `.kiro/` is untracked (intentionally — IDE config).
- **Recommended commit split for the next session** (NOT yet done):
  1. `v11.1: brain stabilization — RLock deadlock, canonical Ollama
     options, aria-qwen Modelfile, browser/voice/self-improvement
     scaffolding` (covers everything in `core/`, `voice/`, `services/`,
     `tests/test_v11_*.py` from before this session).
  2. `v12.0-B: skill folders migration — Anthropic spec, verifier
     contract, trust ladder, personas, phone deferral`.
  3. `v12.0-BE+DM: executive layer + inner monologue + personality
     engine + goal stack`.
  4. `v12.0-C: memory tree + tokenjuice + auto-fetch + tiered FTS5
     search`.

### 3.2 Live processes (last seen)

- `ollama serve` (user-mode) — model `aria-qwen:latest` may or may not
  be resident depending on when the operator last ran a probe.
- Field test python process from the previous handoff is no longer
  running.
- `router.py` and `voice/listener.py` may or may not be running depending
  on when the operator last started them.

### 3.3 Files you'll touch first in the next session

- `.kiro/HANDOFF.md` — this file.
- `.kiro/specs/aria-v12-vision/roadmap.md` — pick the next phase.
- The three v12 phase specs (B / BE+DM / C) for context.
- `tests/` — 249 tests, run `./bin/aria test` to confirm green before
  starting.

---

## §4 Hardware constraints (NEVER VIOLATE)

| Component | Spec |
|---|---|
| CPU | AMD Ryzen 5 3400G (4C/8T, 3.7 GHz) |
| RAM | 16 GB DDR4 |
| GPU | AMD Radeon RX 6600 — **8 GB VRAM**, shared with desktop |
| OS | Arch Linux + Hyprland (Wayland) |
| Display server | PipeWire/Wayland — `xdotool` will silently fail; use `ydotool` and `grim`/`slurp` |
| Phone | Xiaomi Redmi Note 11 Pro (KernelSU root, Tailscale 100.91.195.94) — `~/aria/phone_skill` (deferred) |

**Single-Model rule:** only `aria-qwen:latest` may be in VRAM. Helper
models (LLMLingua-2 BERT, faster-whisper, Supertonic) run on CPU.
Vision tasks (when added) must hot-swap.

ROCm requires `HSA_OVERRIDE_GFX_VERSION=10.3.0` for the RX 6600.
Already set in the user-mode systemd unit.

---

## §5 v12 architecture map (post-Phase C)

```
                ┌────────────────────────────────────────────────────────┐
                │                   ARIA Brain (v11.1)                    │
                │  + Phase B: [SKILL <name>] dispatch via skill_executor  │
                │  + Phase B: registry-driven prompt skills_section       │
                │  + Phase C: memory_tree_section ahead of kg_facts       │
                └───────────────────────────┬────────────────────────────┘
                                            │ all calls priority-routed
                                            │
                  ┌─────────────────────────▼───────────────────────────┐
                  │  core/scheduler.py — VOICE > USER_INPUT > SERVICE > BATCH │
                  └─────┬─────────────┬─────────────┬───────────────────┘
                        │             │             │
        ┌───────────────▼┐  ┌─────────▼──────────┐ ┌▼─────────────────────────┐
        │ Skill Executor │  │  Executive (BATCH) │ │ Inner Monologue (BATCH)  │
        │ verifier-aware │  │  every 60 s        │ │  every 90 s              │
        │ envelope       │  │  picks goal,       │ │  asks "anything to say?" │
        │                │  │  dispatches skill  │ │  gates at conf ≥ 0.7     │
        └───────┬────────┘  └────────┬───────────┘ └────────┬─────────────────┘
                │                    │                      │
                │            ┌───────▼───────┐    ┌─────────▼─────────────┐
                │            │  Goal stack   │    │ inner_thoughts.jsonl │
                │            │  goals.db     │    └───────────────────────┘
                │            └───────┬───────┘
                │                    │ Change-trigger callbacks
                │                    │ (on_memory_tree_leaf_added,
                │                    │  on_skill_failure,
                │                    │  on_integration_delta)
                │                    │
                ▼                    ▼
        ┌──────────────┐   ┌────────────────────────────────────────────┐
        │ exec_history │   │  services/auto_fetch.py (20 min cadence)   │
        │ skill_metrics│   │  + LocalDirectoryAdapter (vault/inbox/)    │
        │  trust_ladder│   │  → core/token_juice.compress()              │
        └──────────────┘   │  → MemoryTree.add_leaf() (atomic)          │
                           │  → fires Executive.on_memory_tree_leaf_added│
                           └─────────────────┬──────────────────────────┘
                                             │
                                             ▼
                           ┌──────────────────────────────────────────────┐
                           │  ~/aria/memory/tree/                          │
                           │  ├── root.md                                 │
                           │  ├── domains/<d>/_summary.md                 │
                           │  └── leaves/<yyyy>/<mm>/<dd>/<source>_<id>.md│
                           │  ~/aria/memory/memory_tree.db                │
                           │  └── chunks + chunks_fts (FTS5) + embeddings │
                           └──────────────────────────────────────────────┘

Personality (OCEAN trait vector) injects into context_builder.build_prompt
on every turn; anti-drift check every 12 turns at BATCH priority.
```

---

## §6 The Ollama config that finally works (unchanged from v11.1)

This was the source of the multi-day debugging in the previous session.
Commit it to muscle memory:

### 6.1 `~/.config/systemd/user/ollama.service` env vars that matter

```
HSA_OVERRIDE_GFX_VERSION=10.3.0
OLLAMA_FLASH_ATTENTION=1
OLLAMA_HOST=127.0.0.1:11434
OLLAMA_KEEP_ALIVE=24h
OLLAMA_MAX_LOADED_MODELS=1
OLLAMA_NUM_PARALLEL=1
ROCR_VISIBLE_DEVICES=0
```

### 6.2 `bin/Modelfile.aria-qwen` bakes the canonical params

```
FROM qwen3.5:4b
PARAMETER num_ctx 16384
PARAMETER num_batch 512
PARAMETER num_gpu 99
PARAMETER temperature 0.4
PARAMETER top_k 20
PARAMETER top_p 0.95
PARAMETER repeat_penalty 1.1
```

Build with: `ollama create aria-qwen -f bin/Modelfile.aria-qwen`

### 6.3 Every Ollama call MUST send the same options

Canonical payload (see `core/ollama_client.py:chat`):

```python
{
    "model": "aria-qwen:latest",
    "messages": [...],
    "stream": False,
    "think": False,                    # /no_think also prepended to system msg
    "keep_alive": "24h",               # NEVER "-1" or -1
    "options": {
        "num_predict": <max_tokens>,
        "temperature": <T>,
        "num_ctx": 16384,              # MUST match Modelfile
        "num_gpu": 99,                 # MUST match Modelfile
        "num_batch": 512,              # MUST match Modelfile
    },
}
```

Do NOT add `use_mmap`, `flash_attention`, or other options to the
payload — the Modelfile / env-var defaults already cover them and any
mismatch re-spawns the runner.

If you add a new caller, route it through
`core.ollama_client.ollama.chat()`. Don't `urllib.request.urlopen("/api/chat")`
directly. The structured-output path uses `extra_body.options` to thread
the same trio through instructor → OpenAI v1 endpoint.

---

## §7 Working tree (194 modified, 0 committed)

The working tree contains everything from this session AND the previous
session's v11.1 stabilization. Recommended commit split is in §3.1
above. **Do not push to `master`/`main` — use `v8.1-release`** and open
a PR if you want to.

Key files added this session:

```
.kiro/specs/aria-v12-phase-b-skill-folders/{requirements,design,tasks}.md
.kiro/specs/aria-v12-phase-bexec-dmono/{requirements,design,tasks}.md
.kiro/specs/aria-v12-phase-c-memory-tree/{requirements,design,tasks}.md

core/skill_schema.py          core/skill_registry.py        core/skill_registry_cli.py
core/skill_executor.py        core/skill_verifier.py        core/skill_metrics.py
core/trust_ladder.py          tools/skill_migrator.py

core/goal_stack.py            core/goal_stack_cli.py
core/executive.py             core/executive_cli.py
core/inner_monologue.py
core/personality_ocean.py     core/personality_cli.py

core/memory_tree.py           core/memory_tree_cli.py
core/token_juice.py           core/token_juice_cli.py
services/auto_fetch.py        core/auto_fetch_cli.py

skills/<all 39>/SKILL.md + skill.py
skills/personas/director/SKILL.md
skills/personas/career/SKILL.md
skills/phone_agent_v2/SKILL.md (deferred)
skills/screenshot_agent/{SKILL.md,skill.py}    (NEW)
skills/git_status_aria/{SKILL.md,skill.py}     (NEW)

tests/test_skill_schema.py            tests/test_skill_registry.py
tests/test_skill_executor.py          tests/test_skill_verifier.py
tests/test_trust_ladder.py            tests/test_skill_migrator.py
tests/test_goal_stack.py              tests/test_personality_ocean.py
tests/test_executive.py               tests/test_inner_monologue.py
tests/test_memory_tree.py             tests/test_memory_tree_search.py
tests/test_memory_tree_retrieve.py    tests/test_token_juice.py
tests/test_auto_fetch.py

reference_repos/openhuman/       reference_repos/echovault/
reference_repos/napkin/          reference_repos/A-mem/

# Steering updated:
.kiro/steering/02-architecture-map.md (v12 autonomy + memory layer sections)
.kiro/steering/06-known-gotchas.md (Phase B + B-EXEC + C gotchas)
.kiro/specs/aria-v12-vision/{vision,roadmap,backlog}.md (refreshed)

# Identity / config seeded:
identity.yaml — appended `personality.ocean:` + `goals.standing:` blocks
SKILLS_REGISTRY.md — regenerated from the new SKILL.md tree
```

---

## §8 The 5 v12 pillars (refresher)

1. **Knowing** — Memory Tree, auto-fetch, TokenJuice, KG, episodic recall.
   Phase C foundations LANDED. Real integrations (Gmail, GitHub,
   Calendar) come in Phase F.
2. **Seeing** — vision-aware routing, computer-use grounding,
   continuous perception. Phase H + N + PERCEIVE on the roadmap.
3. **Thinking** — Executive layer, goal stack, inner monologue,
   personality, conversation modes (`reflect_with_me`,
   `brainstorm_with_me`, `plan_my_future`). Phase B-EXEC + D-MONOLOGUE
   LANDED. TALK skills are next.
4. **Acting** — skill folders + verifier contract + trust ladder
   (LANDED in Phase B), native integrations top-12 (Phase F),
   specialist-skill packs for resume / LinkedIn / GitHub polish /
   earnings finder (Phase EARN-*).
5. **Improving** — failure-tag clustering daemon, per-skill metrics
   leaderboard, auto-rollback. Phase D + E. Self-improvement
   scaffolding from v11 is wired but starved of signal until Phase F
   integrations feed it.
6. **Presenting** — Hindi/Hinglish voice (Phase I), Web UI / PWA
   (Phase J), MCP everywhere (already done), webhook adapter
   (Phase T), daily briefing (Phase P).

**Non-goals:** no second LLM resident, no paid cloud in the hot path,
no skipping verification or scheduler, no phone agentic layer in v12.0
(deferred), no auto-skip of operator confirmation on tier ≥ 2 actions.

---

## §9 Roadmap (next phases — from `roadmap.md`)

The four highest-leverage candidates for the next session:

| Phase | Title | Effort | Why next |
|---|---|---|---|
| **Phase F** | Native integrations top-11 (Gmail, GitHub, Calendar, Drive, Notion, Slack, LinkedIn, YouTube, X, Stripe, Linear) | M | Auto-fetch is hungry; the Executive needs real-life signal |
| **Phase D / E (rest)** | Failure-tag self-improvement daemon | M | Closes the loop now that `exec_history` has real data |
| **Phase H** | Vision routing (Qwen3-VL hot-swap) | M | Multimodal turn-by-turn |
| **Compaction (C.9 carry-over)** | Nightly leaf → branch summary patch | S | Settled in `design.md` § 6; needs a week of leaves first |

**My recommendation when resuming:** **Phase F — Gmail adapter first**.
The auto-fetch surface is locked, the `LocalDirectoryAdapter` proves
the pipe works end-to-end. Wiring Gmail gives the Memory Tree its
first real signal, which makes the Executive's tick stop guessing.

The full 18-phase roadmap (A → R) lives at
`.kiro/specs/aria-v12-vision/roadmap.md`.

---

## §10 Known landmines (read `.kiro/steering/06-known-gotchas.md`)

The full list is in steering. Highlights:

**v11.1 / brain landmines (still apply):**
- `threading.RLock` (not `Lock`) on `core/memory.py` — self-deadlock
  if you change to plain `Lock`.
- `keep_alive: "-1"` is invalid — use `"24h"`.
- Ollama runner reload triggers — `num_ctx`, `num_gpu`, `num_batch`,
  `flash_attention`, `use_mmap`, `kv_cache_type` are fundamental params;
  any mismatch reloads the runner.
- `/no_think` prefix injected by `core/ollama_client.chat`.
- Telegram + `nest_asyncio` — don't restructure the loop.
- HTTP clients must be created **after** the loop is running.
- Wayland — `ydotool`/`grim`/`slurp`, never `xdotool`.

**Phase B (skill folders) landmines:**
- `skills/<name>.py` is a runpy shim, NOT the body. The real body lives
  at `skills/<name>/skill.py`. Editing the shim is a no-op (regen wipes it).
- `SKILLS_REGISTRY.md` is **auto-generated** — `<!-- generated -->`
  header. Edit SKILL.md frontmatter, then `aria skills regen-registry`.
- `[SKILL <name>]` dispatch in the brain returns the verifier envelope
  the brain quotes verbatim. Bash blocks still work (legacy path).
- Trust ladder gates tier ≥ 2 actions. Tier 3 NEVER auto-promotes.

**Phase B-EXEC + D-MONOLOGUE landmines:**
- Three triggers: Time / Change / Message. Both autonomy loops route
  through `core/scheduler.py` at `Priority.BATCH` — they never preempt
  user-facing turns.
- Single shared `asyncio.Lock` between Executive and Inner monologue —
  only one BATCH brain call at a time on the single-LLM-resident host.
- Goal stack is append-only — `aria goals close` flips status, never
  deletes.
- Inner monologue is failure-closed: brain timeout → skip with logged
  reason, never crashes.

**Phase C (memory tree) landmines:**
- **The on-disk Markdown is the source of truth.** SQLite is a derived
  index — `aria memory reindex` rebuilds it from disk.
- Atomic writes — tmp → fsync → rename → SQL transaction; on-disk
  rollback if SQL fails.
- Idempotent ingest — `chunk_id = sha256(body)[:12]`, byte-identical
  re-ingest is a no-op.
- TokenJuice is **failure-closed** — never raises.
- TokenJuice URL footer is dropped for `kind="email"` (the brain reads
  link text, not URLs).
- Tiered search — FTS first; embed only when fewer than 3 strong hits.
- Auto-fetch quiet hours default 02:00-06:00 local; manual `--source`
  does NOT bypass.

---

## §11 The `aria` CLI — your daily driver (now 14+ subcommands)

```
aria help                  # subcommand list
aria health                # Ollama + Qdrant + stuck-rg reaper
aria diagnostics           # full state report (now 13 sections)
aria reap                  # kill stuck Kiro ripgrep workers
aria rollback <name>       # revert last prompt promotion
aria tune <name>           # nightly DSPy tuning pass
aria gepa <name>           # one GEPA cycle (dry-run)
aria gepa --apply <name>   # GEPA cycle that promotes
aria mcp                   # start the MCP server (stdio)
aria discover              # walk reference_repos for skill candidates
aria handbook              # rebuild docs/ARIA_v11_Handbook.docx
aria test                  # full unittest suite (249 tests)

# v12 Phase B
aria skills list / show / search / reload / regen-registry / metrics
aria trust list / audit / promote / demote / check

# v12 Phase B-EXEC + D-MONOLOGUE
aria goals list / add / close / seed
aria executive status / run-once / recent
aria personality show

# v12 Phase C (NEW this session)
aria memory list / show / search / stats / reindex
aria fetch  status / run-once
aria juice  <file|->                  # preview compression
```

CLI auto-detects venv at `~/aria/.venv/bin/python`.

---

## §12 Operator preferences (still calibrated)

- **Free local first.** No paid services in the hot path.
- **Stick with qwen3.5:4b.** Operator confirmed; don't swap models
  without explicit OK.
- **Safety:** the only commands operator wants refused are catastrophic
  ones (`rm -rf /`, `dd to /dev/sda`, fork bombs). The trust ladder
  handles everything else with dry-run + confirm.
- **Voice testing:** operator does it manually; don't try to invoke the
  voice path automatically.
- **Communication style:** direct, concise, technical. Don't
  over-explain. Show the work, name the bug, name the fix. Don't agree
  just to agree.
- **Phone is deferred** — the agentic layer is parked at
  `skills/phone_agent_v2/` with `enabled: false`. Reactivation path in
  `.kiro/specs/aria-v12-vision/research-2026-05-31-part2.md` § 3.

---

## §13 Identity / secrets (READ-ONLY in this doc)

The operator runs 12 email accounts with purpose tags (primary, college,
github, social, etc.), 4 GitHub accounts, 1 Android phone, 1 PC.
Routing rules in `identity.yaml` tell the brain which account to use
for which task.

**Updated this session:** `identity.yaml` now also has:
- `personality.ocean: { O: 0.85, C: 0.85, E: 0.40, A: 0.75, N: 0.20 }`
- `goals.standing: [...]` (6 entries — see §2.2)

**Don't reference passwords or tokens in any reply or doc; they're in
`~/aria/identity.yaml` (chmod 600) only.**

---

## §14 The exact next step when you resume

1. **Reap stuck rg first** if needed: `./bin/kill-stuck-rg.sh --apply`
2. **Verify everything still green:**
   ```
   aria health
   aria test           # expect 249/249 passing
   aria diagnostics    # all 13 sections render
   ```
3. **Sanity-check the v12 layer with no work to do yet:**
   ```
   aria goals list                    # 6 standing goals
   aria executive run-once            # tick (no goals → returns "no_goals" skip)
   aria memory stats                  # 0 leaves so far
   aria fetch status                  # disabled, 0 sources
   ```
4. **Decide commit strategy** (see §3.1 — recommended 4-commit split).
   I have NOT committed any of this work; the 194 modified files sit
   in the working tree.
5. **Pick the next phase from §9.** My strong recommendation is
   **Phase F — Gmail adapter first** because the auto-fetch surface is
   locked and waiting. Without it, the Memory Tree never sees real
   signal and the Executive's tick keeps guessing.
6. **If the operator wants compaction first**, it's a one-spec
   sub-task (~250 LOC + 4 tests). Spec exists already in
   `.kiro/specs/aria-v12-phase-c-memory-tree/design.md` § 6.
7. **If the operator wants the deferred persona dispatch payload**
   (Phase B-EXEC Task 10), it's ~30 LOC + 1 test.

---

## §15 Quick map of where everything lives

```
~/aria/
├── core/                        # brain, scheduler, memory, KG, browser, etc.
│   ├── browser/                 # cdp, sensitive_actions, step_verification, tracing
│   ├── diagnostics/             # python -m core.diagnostics  (13 sections)
│   ├── evals/                   # eval harness + fixtures
│   ├── skill_schema.py          # NEW Phase B
│   ├── skill_registry.py        # NEW Phase B
│   ├── skill_executor.py        # NEW Phase B
│   ├── skill_verifier.py        # NEW Phase B
│   ├── skill_metrics.py         # NEW Phase B
│   ├── trust_ladder.py          # NEW Phase B
│   ├── goal_stack.py            # NEW Phase B-EXEC
│   ├── executive.py             # NEW Phase B-EXEC
│   ├── inner_monologue.py       # NEW Phase D-MONOLOGUE
│   ├── personality_ocean.py     # NEW Phase D-MONOLOGUE
│   ├── memory_tree.py           # NEW Phase C
│   ├── token_juice.py           # NEW Phase C
│   └── *_cli.py                 # 6 new argparse front-ends
├── voice/                       # listener, transcriber, supertonic_speaker, …
├── skills/                      # 44 skill folders (was 39 flat .py files)
│   ├── <name>/SKILL.md + skill.py + (optional schemas/, prompts/, tests/)
│   ├── <name>.py                # back-compat runpy shim
│   ├── personas/director/       # NEW Phase B
│   ├── personas/career/         # NEW Phase B
│   ├── phone_agent_v2/          # NEW Phase B (deferred)
│   ├── screenshot_agent/        # NEW Phase B (verifier-aware)
│   └── git_status_aria/         # NEW Phase B (verifier-aware)
├── services/
│   ├── mcp_server.py            # 7-tool MCP server (v11)
│   ├── dspy_tuner.py            # nightly tuning (v11)
│   ├── skill_discovery.py       # weekly scanner (v11)
│   └── auto_fetch.py            # NEW Phase C
├── tools/
│   ├── build_aria_handbook.py
│   ├── field_test.py
│   └── skill_migrator.py        # NEW Phase B
├── bin/
│   ├── aria                     # extended this session
│   └── kill-stuck-rg.sh
├── tests/                       # 249 unit tests (was 98 at v11.1)
├── docs/
│   ├── field_tests/run_*.md     # last full run 2026-05-31
│   ├── v11-acceptance.md
│   └── ARIA_v11_Handbook.docx
├── memory/                      # KG, exec_history, conversations, prompt_versions
│   ├── memory_tree.db           # NEW Phase C (SQLite + FTS5)
│   ├── tree/                    # NEW Phase C (Markdown vault)
│   │   ├── root.md
│   │   ├── domains/<d>/_summary.md
│   │   └── leaves/<yyyy>/<mm>/<dd>/<source>_<digest>.md
│   ├── goals.db                 # NEW Phase B-EXEC
│   ├── trust_ladder.db          # NEW Phase B
│   ├── skill_metrics.db         # NEW Phase B
│   ├── auto_fetch_watermarks.json  # NEW Phase C
│   ├── inner_thoughts.jsonl     # NEW Phase D-MONOLOGUE
│   └── personality_drift.json   # NEW Phase D-MONOLOGUE
├── reference_repos/             # cloned this session for design study
│   ├── openhuman/               # OpenHuman (GPL-3.0; we don't fork code, only ideas)
│   ├── echovault/               # echovault (MIT; tiered search lifted with attribution)
│   ├── napkin/                  # napkin (MIT; progressive disclosure ladder pattern)
│   └── A-mem/                   # A-Mem (NeurIPS 2025; Zettelkasten frontmatter)
├── .kiro/
│   ├── README.md
│   ├── HANDOFF.md               # ← THIS FILE
│   ├── steering/                # 7 always-loaded steering docs (02 + 06 updated this session)
│   └── specs/
│       ├── aria-v11-finalize/   # the v11 spec (DONE)
│       ├── aria-v12-vision/     # vision.md + roadmap.md + backlog.md + research-*.md
│       ├── aria-v12-phase-b-skill-folders/             # NEW
│       ├── aria-v12-phase-bexec-dmono/                  # NEW
│       └── aria-v12-phase-c-memory-tree/                # NEW
├── identity.yaml                # operator + email + github + phone (chmod 600)
│                                # NOW also: personality.ocean + goals.standing
├── config.yaml                  # runtime config (model, voice, ollama)
├── SKILLS_REGISTRY.md           # AUTO-GENERATED — `aria skills regen-registry`
├── SOUL.md / CLAUDE.md          # behavioral guidelines
└── router.py                    # entry point (Telegram + bootstrap)
```

---

## §16 If something goes wrong

- **Tests fail after pull:** `./bin/aria test` is the canary. Expected
  count is **249**. If it's lower, something broke in the working tree.
- **Brain hangs again:** check `aria diagnostics` for stuck scheduler,
  check `journalctl --user -u ollama` for runner-reload spam, check
  `cat /sys/class/drm/card1/device/mem_info_vram_used`.
- **Ollama VRAM sawtooth back:** every Ollama call site MUST use the
  canonical options. Run
  `grep -rn "num_ctx" core/ skills/ services/ voice/` and audit.
- **Memory Tree disagrees with disk:** `aria memory reindex` rebuilds
  from on-disk Markdown.
- **Trust ladder blocking everything:** `aria trust list` shows
  promotions; `aria trust demote <skill>` resets.
- **Executive ticking too fast / too slow:** `executive.tick_seconds`
  in `config.yaml`. The loop only auto-starts when wired into
  `router.py` (currently NOT wired — `aria executive run-once` for
  manual ticks).
- **Voice doesn't work:** that's expected — operator does voice
  manually because it needs a real mic.
- **You're confused about a module:**
  `.kiro/steering/02-architecture-map.md` is the index. Don't glob —
  read it first.

---

## §17 Live system snapshot (when this doc was written)

```
Tests:               249 / 249 passing (was 98 at v11.1)
Skills (registry):    44 (39 migrated + 2 personas + 1 phone deferred + 2 new verifier-aware)
Standing goals:        6 (seeded from identity.yaml)
Memory Tree leaves:    0 (auto_fetch is enabled=false by default)
Trust ladder rows:     0 (no skill confirmations recorded yet)
Executive tick_count:  0 (loop not auto-started)
Personality drift:     never checked (no live brain calls yet)

Working tree:        194 files modified, 0 commits
Branch:              v8.1-release  (origin2/v8.1-release)
Last commit:         cea426d  docs: add Kiro and Claude 4.7 handoff documentation

Diagnostics sections (13):
  Scheduler / Verifier / Knowledge Graph / Mem0 / Ollama / Compressor
  Prompts / Skills / Goals / Executive / Personality / Memory Tree
  Auto-fetch / Exec History
```

That's the handover. Welcome back, future you.

**The exact next step lives at §14. Phase F — Gmail adapter — is my
recommendation when you resume, but the operator picks.**
