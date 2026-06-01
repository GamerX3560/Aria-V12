# ARIA — Handoff to next session

**Last session ended:** 2026-05-31
**Operator:** Mangesh Choudhary (GamerX)
**Workspace:** `/home/gamerx/aria` on Arch Linux + Hyprland
**Local branch:** `v8.1-release` (uncommitted — see §3.1)
**Public repo:** `GamerX3560/Aria-V12` at `main` → **`65cf7a4`**
**Test suite:** **428 / 428 passing** (was 98 at v11.1, +330 across this session)

> **Read this first when you resume.** Vision lives in
> `.kiro/specs/aria-v12-vision/`. Per-phase specs in
> `.kiro/specs/aria-v12-phase-*/`. Runtime gotchas in
> `.kiro/steering/06-known-gotchas.md`. **§14 has the exact next step.**

---

## §1 What ARIA is — 60-second version

A fully local agentic OS for the operator's Arch Linux desktop:

- **One LLM** — `aria-qwen:latest` (qwen3.5:4b custom Modelfile) on
  Ollama / ROCm / RX 6600 (8 GB VRAM).
- **One brain** (`core/aria_brain.py`) reachable through Telegram,
  voice, CLI, MCP server, and now the **Web UI / PWA** at
  `127.0.0.1:8420`.
- **Single-GPU rule** — every LLM call funnels through
  `core/scheduler.py` (`Semaphore(1)`).
- **53 active skills** (incl. 7 specialist personas) at
  `skills/<name>/SKILL.md`. Phone agent v2 shipped + `enabled: false`.
- **Autonomy layer** — Goal stack + Executive + Inner monologue +
  OCEAN personality, all wired but operator-gated.
- **Memory layer** — Memory Tree (Markdown vault + FTS5), TokenJuice
  pre-LLM compression, Auto-fetch (20-min daemon with Gmail + GitHub
  adapters live), Mem0 per-turn episodic recall.
- **Self-improvement** — Phase E daily failure-clustering daemon
  with conservative auto-rollback.
- **External surfaces** — MCP, Telegram, voice (English),
  Webhook listener (HMAC), Web UI / PWA.

**Hard constraints (NEVER VIOLATE):** single LLM resident, 16 GB RAM
ceiling, no paid services in the hot path, every action verified
before the brain claims success, atomic Memory Tree writes, verifier
rules quoted verbatim.

---

## §2 What we did this session (in order)

The session covered eight phases on top of the existing v11.1 floor.
Each is fully spec'd at `.kiro/specs/aria-v12-phase-*/{requirements,design,tasks}.md`.

### 2.1 Phase B — Skill folders migration ✅
- 39 flat `skills/<name>.py` → `skills/<name>/SKILL.md` + `skill.py`.
- `core/skill_schema.py`, `core/skill_registry.py`,
  `core/skill_executor.py`, `core/skill_verifier.py`,
  `core/skill_metrics.py`, `core/trust_ladder.py`.
- Verifier-aware envelope (`[VERIFIED]/[UNVERIFIED]/[CONFIRM]/[BLOCKED]/[TIMED OUT]`).
- 5-tier trust ladder with auto-promotion + audit log.
- +43 tests.

### 2.2 Phase C — Memory Tree, TokenJuice, Auto-fetch ✅
- `core/memory_tree.py` — atomic writes, content-addressed chunk IDs,
  FTS5+vector tiered search lifted from `mraza007/echovault` (MIT,
  attributed in code).
- `core/token_juice.py` — pre-LLM compression, ≥50% reduction on
  real marketing email, failure-closed.
- `services/auto_fetch.py` — 20-min daemon with `LocalDirectoryAdapter`.
- +52 tests.

### 2.3 Phase B-EXEC + D-MONOLOGUE — Autonomy layer ✅
- `core/goal_stack.py` (3-tier SQLite).
- `core/executive.py` (autonomous tick loop @ BATCH).
- `core/inner_monologue.py` (confidence-gated speech).
- `core/personality_ocean.py` (Big Five trait vector).
- 6 standing goals seeded from `identity.yaml`.
- +56 tests.

### 2.4 v12.0-FINISH — 7 personas + TALK + EARN ✅
- 5 new specialist personas: Finance, Business, Research, Content,
  Health (joining Director + Career = 7 total).
- `core/persona_state.py` — singleton that swaps the system prompt
  for one turn after a persona dispatch (TTL=1).
- `skills/reflect_with_me/` — TALK skill grounded in real Memory
  Tree leaves.
- `skills/resume_builder/` — RenderCV-backed ATS-compliant PDF
  generation. Optional `--polish` opt-in for LLM bullet rewrites.
- +31 tests.

### 2.5 Phase E + F — Self-improvement + Native integrations ✅
- `services/self_improvement_daemon.py` — daily failure clustering
  with 6-lane routing + auto-rollback (≥10pp drop, ≥20 invocations,
  7-day window).
- `core/integrations/gmail_adapter.py` — incremental sync via
  `users.history.list`, 12 accounts discovered live from operator's
  vault.
- `core/integrations/github_adapter.py` — ETag conditional polling,
  2 PATs live, **HTTP 200 + real events confirmed in live probe**.
- +34 tests.

### 2.6 Phase G + L + W + T — Multi-intent + triage + grounding + webhooks ✅
- `core/multi_intent.py` — DAG decomposer for compound prompts.
  **Live qwen produces a real 3-step DAG** for "open brave then take a
  screenshot then save it to /tmp/result.png".
- `skills/email_triage/` — 6-category classifier reading from the
  Memory Tree, saves daily report leaves.
- `core/self_grounding.py` — pre-tier-3 confidence check that asks
  *targeted* clarifying questions instead of generic "are you sure?".
- `services/webhook_listener.py` — FastAPI listener with HMAC for
  GitHub, Bearer for Tasker / manual, Stripe-style HMAC for Stripe.
  **PEP 749 quirk:** routes registered via Starlette's
  `app.router.add_route` because FastAPI's `add_api_route` breaks on
  Python 3.14 lazy annotations of closure-captured `Request`.
- +50 tests.

### 2.7 Phase K — Phone agent v2 (composable, deferred) ✅
- `core/phone_bridge.py` — programmatic wrapper around
  `/tmp/aria_bridge.sock`, mirrors `~/aria/phone_skill` CLI 1:1.
  Failure-closed.
- `core/phone_ocr.py` — EasyOCR `find_text` returns `Match(x, y, ...)`
  with English + Hindi (Devanagari) so Hindi-localized apps work.
  `gpu=False` to keep the GPU free for the brain.
- `skills/phone_agent_v2/skill.py` — 9 verbs (status / open / close /
  screenshot / tap / type / scroll / find / battery). Verifier
  sentinel `phone:`. Trust tier 2.
- **Manifest ships `enabled: false, status: deferred`** — executor
  returns `[BLOCKED]` on dispatch until operator flips it.
- Webhook listener gained a phone-notif synthetic-prompt branch for
  the manual channel.
- +34 tests.

### 2.8 Phase J + R + V + P — PWA + ingest + episodic + briefing ✅
- `services/webui_server.py` — FastAPI + SSE chat at `127.0.0.1:8420`,
  Bearer-authed via `identity.yaml.webhooks.webui_secret`. PWA manifest
  + service worker so it's installable on phone via Tailscale.
- `skills/ingest_document/` — PDF (pypdf) / DOCX (python-docx) / TXT /
  MD into a Memory Tree leaf with brain summary + key facts +
  full text. Domain inference (resume → personal/career, paper →
  research/papers, etc.).
- **Phase V — long-term episodic recall** wired into
  `core/context_builder.build_prompt`: per-turn `[EPISODIC]` block
  from `core.mem0_memory.get_relevant_context`. Brain calls
  `harvest_turn(text, reply)` after every successful turn (voice +
  telegram), fire-and-forget. Failure-closed.
- `skills/daily_briefing/` — 60s TTS-friendly summary covering wttr.in
  weather, Memory Tree calendar, latest email triage counts, top-3
  standing goals, recent GitHub events. New CLI:
  `aria brief now [--speak]` and `aria brief schedule --at HH:MM`.
- +30 tests.

---

## §3 State of the repo

### 3.1 Git

**Local working tree** (`/home/gamerx/aria`):
- Branch: `v8.1-release` on `origin2/v8.1-release`.
- **232 working-tree changes, 0 commits in this session.**
  Last commit on disk: `cea426d docs: add Kiro and Claude 4.7
  handoff documentation` from the previous handoff round.
- All v12 work sits in the working tree.

**Public repo** (`/home/gamerx/aria-v12-publish`):
- Branch: `main` on `origin` → `https://github.com/GamerX3560/Aria-V12`.
- Latest commits (most recent first):
  ```
  65cf7a4  v12 Phase J + R + V + P — PWA, ingest, episodic recall, daily briefing
  cf4be37  v12 Phase K — Phone agent v2 (composable, deferred)
  ccf5414  v12 Phase G + L + W + T — multi-intent, triage, grounding, webhooks
  c4c2c18  ARIA v12.0 — initial public release
  ```
- Sanitization rules (operator-private files, secrets, credentials,
  `vault/`, `memory/`, `nexus_data/`, `.venv/`, `lib/ollama/`,
  `bin/ollama`, `bin/cloudflared`, `voice/models/`, `reference_repos/`,
  `repo_sources/`, `tools/llama.cpp/`, etc.) all enforced via the
  rsync command in §15.

**Recommended local commit split for the next session** (still NOT done):
1. `v11.1: brain stabilization` — RLock deadlock, canonical Ollama
   options, aria-qwen Modelfile, browser/voice scaffolding.
2. `v12.0-B`: skill folders migration — Anthropic spec, verifier
   contract, trust ladder, personas (5+2).
3. `v12.0-C`: memory tree + tokenjuice + auto-fetch + tiered FTS5
   search.
4. `v12.0-BE+DM`: executive layer + inner monologue + personality
   engine + goal stack.
5. `v12.0-FINISH`: persona dispatch payload + 5 specialist personas
   + reflect_with_me + resume_builder.
6. `v12.0-F+E`: gmail + github adapters + self-improvement daemon
   with auto-rollback.
7. `v12.0-G+L+W+T`: multi-intent + email triage + self-grounding +
   webhook listener.
8. `v12.0-K`: phone agent v2 (deferred).
9. `v12.0-J+R+V+P`: PWA + ingest_document + episodic recall +
   daily briefing.

### 3.2 Live processes (last seen)

- `ollama serve` — user-mode, `aria-qwen:latest` may or may not be
  resident depending on when the operator last probed.
- `router.py` and `voice/listener.py` — operator-managed.
- Webhook listener and Web UI — NOT auto-started; operator runs
  them via `aria webhook run` / `aria webui run`.
- Phone bridge daemon — NOT running; phone_agent_v2 is dormant.

---

## §4 Hardware constraints (NEVER VIOLATE)

| Component | Spec |
|---|---|
| CPU | AMD Ryzen 5 3400G (4C/8T) |
| RAM | 16 GB DDR4 |
| GPU | AMD Radeon RX 6600 — **8 GB VRAM** |
| OS | Arch Linux + Hyprland (Wayland) |
| Display server | PipeWire/Wayland — `ydotool`/`grim`/`slurp`, **never xdotool** |
| ROCm | `HSA_OVERRIDE_GFX_VERSION=10.3.0` required |

Single-Model rule: only `aria-qwen:latest` may be in VRAM. Vision
(when added) hot-swaps. Helpers (LLMLingua-2 BERT, faster-whisper,
EasyOCR, Supertonic) run on CPU.

---

## §5 v12 architecture map (post-J/R/V/P)

```
                ┌──────────────────────────────────────────────────────────┐
                │                    ARIA Brain (v11.1)                    │
                │  + Phase B  : [SKILL <name>] dispatch via skill_executor │
                │  + Phase C  : memory_tree_section ahead of kg_facts      │
                │  + v12-FIN  : persona payload swap on next-turn prompt   │
                │  + Phase G  : multi-intent DAG decomposer                │
                │  + Phase V  : Mem0 [EPISODIC] block + harvest_turn        │
                └─────────────────────────────┬────────────────────────────┘
                                              │ priority-routed
                  ┌───────────────────────────▼───────────────────────────┐
                  │  core/scheduler.py — VOICE > USER_INPUT > SERVICE > BATCH │
                  └─┬───────────────┬─────────────┬─────────────┬─────────┘
                    │               │             │             │
        ┌───────────▼┐ ┌────────────▼────────┐ ┌──▼──────────┐ ┌▼────────────────┐
        │ Skill      │ │ Executive (BATCH)   │ │ Inner       │ │ Self-improve   │
        │ Executor   │ │  + persona dispatch │ │ monologue   │ │ daemon          │
        │ + Phase W  │ │  + multi-intent DAG │ │ conf ≥ 0.7  │ │ daily clusters │
        │ self-      │ └─────────┬───────────┘ └──┬──────────┘ └──┬─────────────┘
        │ grounding  │           │                │               │
        └─────┬──────┘    ┌──────▼──────┐  ┌──────▼─────────┐ ┌───▼──────────────┐
              │           │ Goal stack  │  │ inner_thoughts │ │ improvement_queue│
              │           │  goals.db   │  │  .jsonl        │ │  .jsonl          │
              │           └──────┬──────┘  └────────────────┘ └──────────────────┘
              │                  │ Change-trigger callbacks
              ▼                  ▼
        ┌──────────┐  ┌─────────────────────────────────────────────────┐
        │ exec_    │  │  services/auto_fetch.py (20m cadence)            │
        │ history  │  │  ├─ LocalDirectoryAdapter (vault/inbox/)         │
        │ skill_   │  │  ├─ GmailAdapter        (12 accounts, OAuth)     │
        │ metrics  │  │  └─ GitHubAdapter       (2 PATs, ETag polling)   │
        │ trust_   │  │     → core/token_juice.compress()                │
        │ ladder   │  │     → MemoryTree.add_leaf() (atomic)             │
        └──────────┘  └────────────────────────┬────────────────────────┘
                                               │
                                               ▼
                      ┌────────────────────────────────────────────────────┐
                      │  ~/aria/memory/tree/                                │
                      │  ├── root.md                                       │
                      │  ├── domains/<d>/_summary.md                       │
                      │  └── leaves/<yyyy>/<mm>/<dd>/<source>_<digest>.md  │
                      │  ~/aria/memory/memory_tree.db (FTS5 + embeddings)  │
                      │  ~/aria/memory/mem0_qdrant/   (Phase V long-term)  │
                      └────────────────────────────────────────────────────┘

External surfaces (operator-launched):
  ┌────────────────────────────────────────────────────────────────┐
  │ services/webhook_listener.py  →  /webhook/{github|tasker|manual|stripe}
  │ services/webui_server.py      →  / + /api/chat (SSE) + PWA  
  │ services/mcp_server.py        →  7 tools over stdio (Claude Desktop / Cursor)
  │ comms/telegram_bot.py         →  long-poll (router.py)
  │ voice/listener.py             →  STT + Supertonic TTS
  └────────────────────────────────────────────────────────────────┘
```

---

## §6 Ollama config that finally works (unchanged from v11.1)

### `~/.config/systemd/user/ollama.service`
```
HSA_OVERRIDE_GFX_VERSION=10.3.0
OLLAMA_FLASH_ATTENTION=1
OLLAMA_HOST=127.0.0.1:11434
OLLAMA_KEEP_ALIVE=24h
OLLAMA_MAX_LOADED_MODELS=1
OLLAMA_NUM_PARALLEL=1
ROCR_VISIBLE_DEVICES=0
```

### `bin/Modelfile.aria-qwen`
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
Build: `ollama create aria-qwen -f bin/Modelfile.aria-qwen`.

### Every Ollama call MUST send canonical options
- `model: aria-qwen:latest`
- `stream: false`
- `think: false` (with `/no_think` injected by `core/ollama_client.chat`)
- `keep_alive: "24h"` (NEVER `"-1"` or `-1`)
- `options.num_ctx: 16384`, `options.num_gpu: 99`, `options.num_batch: 512`
- Don't add `use_mmap` / `flash_attention` — they trigger runner reload.
- New callers: route through `core.ollama_client.ollama.chat()` /
  `chat_json()`, NOT raw `urllib.request.urlopen("/api/chat")`.

---

## §7 Test count progression

| Phase | Tests added | Cumulative |
|---|---:|---:|
| v11.1 stabilization | 98 | 98 |
| Phase B | +43 | 141 |
| Phase B-EXEC + D-MONOLOGUE | +56 | 197 |
| Phase C | +52 | 249 |
| v12.0-FINISH | +31 | 280 |
| Phase F + E | +34 | 314 |
| Phase G + L + W + T | +50 | 364 |
| Phase K | +34 | 398 |
| Phase J + R + V + P | +30 | **428** |

Run via `./bin/aria test` (full unittest discovery).

---

## §8 The 5 v12 pillars (refresher)

1. **Knowing** — Memory Tree, auto-fetch (Gmail+GitHub live),
   TokenJuice, KG, **Mem0 episodic recall (Phase V)**.
2. **Seeing** — vision routing (Phase H, queued).
3. **Thinking** — Executive + Goal stack + Inner monologue +
   Personality + 7 personas + Multi-intent (Phase G) +
   Self-grounding (Phase W).
4. **Acting** — Skill folders + verifier contract + trust ladder +
   integrations (Phase F + Webhook + Phone agent v2 deferred) +
   `reflect_with_me` + `resume_builder` + `email_triage` +
   `ingest_document` + `daily_briefing`.
5. **Improving** — Phase E daemon + auto-rollback.
6. **Presenting** — Telegram + voice (English) + MCP + Webhook +
   **Web UI / PWA (Phase J)**. Hindi voice queued (Phase I).

---

## §9 Roadmap — what's next

### Already shipped (v12.0)
✅ A, B, C, B-EXEC, D, D-MONOLOGUE, TRUST,
TALK (`reflect_with_me`), EARN-RESUME (`resume_builder`),
E (self-improvement), F (Gmail + GitHub),
G (multi-intent), L (email triage), W (self-grounding),
T (webhooks), J (PWA), R (ingest), V (episodic), P (briefing).

### Built but dormant
📦 K — Phone agent v2. Operator activation = bridge daemon start +
manifest flip. See §10.6.

### Queued (v12.x)
| Phase | Title | Notes |
|---|---|---|
| **H** | Vision routing — Qwen3-VL hot-swap | Operator pulls model |
| **I** | Multi-language voice — Hindi + Hinglish | Futurix-AI Hindi-TTS or IndicParler |
| **M** | Calendar awareness | Needs Calendar OAuth re-auth (current scope is gmail.modify only) |
| **N** | Computer-use agent v2 | Depends on H |
| **O** | Auto-rollback on eval regression | Tighter than Phase E |
| **Q** | Continuous skill research | Daily awesome-* mining |
| **S** | Tab / browser power-user pack |  |
| **U** | Mass-IO automation pack |  |
| **X** | Composio fallback |  |

### Deferred operator-side
- 🌙 Memory Tree compaction (Phase C carry-over) — needs ≥1 night of
  leaves to test against. Spec settled in
  `aria-v12-phase-c-memory-tree/design.md` § 6.
- Phase B-EXEC Task 10 persona-payload extension subtleties — TTL>1
  multi-turn personas; current TTL=1 is correct for v12.0.

**My recommendation for the next session:** **Phase I — Hindi voice**.
You said multi-language matters, you have the hardware budget, and
the PWA shell shipped this session means a Hindi voice loop has a
clean delivery surface (PWA mic → STT → brain → TTS).

If not I, then **H** (vision) — but H needs you to pull the
Qwen3-VL-4B-Instruct model first (~3 GB), so it's an operator-side
download.

---

## §10 Known landmines (full list in `.kiro/steering/06-known-gotchas.md`)

### v11.1 / brain
- `threading.RLock` (NOT `Lock`) on `core/memory.py`.
- `keep_alive: "24h"`, never `"-1"` or `-1`.
- Fundamental params (`num_ctx`, `num_gpu`, `num_batch`,
  `flash_attention`, `use_mmap`, `kv_cache_type`) reload Ollama.
- `/no_think` prefix injected by `core/ollama_client.chat`.
- Telegram + `nest_asyncio` — don't restructure the loop.
- HTTP clients created **after** the loop is running.
- Wayland — `ydotool`/`grim`/`slurp`, never `xdotool`.

### Phase B (skills)
- `skills/<name>.py` is a runpy shim, NOT the body.
- `SKILLS_REGISTRY.md` is auto-generated.
- `[SKILL <name>]` dispatch returns the verifier envelope verbatim.
- Trust ladder gates tier ≥ 2; tier 3 NEVER auto-promotes.

### Phase B-EXEC + D-MONOLOGUE
- Three triggers: Time/Change/Message. Both loops route through
  scheduler at BATCH.
- Goal stack append-only; close flips status.
- Inner monologue failure-closed; brain timeout → skip.

### Phase C
- On-disk Markdown is the source of truth; SQLite is a derived index.
- Atomic writes (tmp → fsync → rename → SQL transaction).
- Idempotent ingest by `sha256(body)[:12]`.
- TokenJuice failure-closed.
- Quiet hours 02:00-06:00 default.

### v12.0-FINISH
- Persona dispatch is a real verifier-aware skill (sentinel body).
- `core/persona_state.py` TTL=1; multi-turn personas re-dispatch.
- Persona override preserves auxiliary blocks (skills + tree + KG).
- Personas bypass trust ladder (pure prompt swap).

### Phase F + E
- Adapters NOT auto-registered on startup. Run
  `aria fetch register gmail|github` first.
- Gmail watermark = base64 JSON blob inside the single `gmail` slot.
- Gmail history is 7-day TTL; 404 → fall back to first-run.
- GitHub adapter uses httpx + ETag, NOT PyGithub.
- GitHub state copy-on-read (`state = dict(wm_blob.get(username) or {})`).
- Self-improvement daemon is alert-only by default; auto-rollback
  is gated at ≥10pp / ≥20 invocations / 7-day window.

### Phase G + L + W + T
- All 4 brain-call paths use `ollama.chat_json`, NOT
  `ollama.chat(messages=)` — different signatures.
- Multi-intent: brain often returns top-level list (qwen normalizes
  the wrapper); `_validate_payload` is tolerant of list/dict +
  `intent_id` aliases.
- Multi-intent timeout budget = 45s + 10s slack.
- Email triage is read-only in v12.0 (no Gmail writes).
- Email triage reads from the Memory Tree, not Gmail directly.
- Self-grounding fires BEFORE the trust ladder.
- **Webhook routes registered via `app.router.add_route`** (Starlette),
  NOT `app.add_api_route` — Python 3.14 PEP 749 lazy annotations
  break FastAPI introspection of closure-captured `Request`.
- GitHub uses `X-Hub-Signature-256`. Stripe uses `t=,v1=` with 300s
  tolerance. Tasker/manual uses `Authorization: Bearer`.
- All HMAC verifies use `hmac.compare_digest`.

### Phase K
- Skill ships `enabled: false`; executor returns `[BLOCKED]` until
  operator flips it.
- OCR (not UI Automator) is the find-by-text engine.
- EasyOCR cold-start ~3-4s; reader cached per-process.
- `gpu=False` for EasyOCR (keep GPU free for the brain).
- Hindi (Devanagari) supported.
- Bridge socket: `/tmp/aria_bridge.sock`.
- `phone_bridge.PhoneBridge` is failure-closed (`ERROR:` strings).
- Verifier sentinel: `phone:`.
- Phone-notif rides the `manual` webhook channel (don't add a new
  channel).

### Phase J + R + V + P
- Web UI Bearer secret comes from `identity.yaml.webhooks.webui_secret`.
- Web UI also uses Starlette's `add_route` for the API endpoints
  (same Python 3.14 quirk).
- Web UI does NOT auto-start with the brain; operator runs
  `aria webui run`.
- Ingest skill: `pypdf` for vector PDFs (already installed); image
  PDFs would need OCR fallback (not shipped).
- Ingest domain inference is keyword-based; operator can override
  with `--domain <slug>`.
- Phase V `[EPISODIC]` block injection is gated by
  `mem0.recall_enabled: true` (default true).
- Phase V `harvest_turn` is fire-and-forget; failures NEVER block
  a user-facing reply.
- Daily briefing skips sections silently when their data source
  fails (wttr down, no calendar leaves, etc.).
- Daily briefing uses stdlib `urllib.request` to wttr.in — no API
  key, no new dep.

---

## §11 The `aria` CLI — full surface as of this session

```
aria help / health / diagnostics / reap / test / mcp / handbook

# v12 Phase B
aria skills list / show / search / reload / regen-registry / metrics
aria skills list --personas
aria trust list / audit / promote / demote / check

# v12 Phase B-EXEC + D-MONOLOGUE
aria goals list / add / close / seed
aria executive status / run-once / recent
aria personality show

# v12 Phase C
aria memory list / show / search / stats / reindex
aria fetch  status / run-once / register <gmail|github|local>
aria juice  <file|->

# v12 Phase E + F
aria fetch register gmail|github
aria improve status / run-once / queue [-n 20]

# v12 Phase G + T
aria multi   decompose <prompt>
aria multi   run <prompt>
aria webhook status / run [--bind --port]

# v12 Phase J + P (NEW this session)
aria webui   status / run [--bind --port]
aria brief   now [--speak]
aria brief   schedule --at HH:MM [--speak]

# Skills with their own CLIs
aria skills run reflect_with_me
aria skills run resume_builder --output ~/aria/out/resume.pdf [--polish]
aria skills run email_triage [--since-hours N] [--account ADDR]
aria skills run ingest_document --file <path> [--domain <slug>]
aria skills run daily_briefing [--speak]
```

---

## §12 Operator preferences (calibrated)

- **Free local first.** No paid services in hot path.
- **Stick with qwen3.5:4b.** Don't swap models without explicit OK.
- **Research first before coding.** Standing rule — applied every
  phase this session.
- **Phone deferral done now** — phone agent v2 built and tested,
  `enabled: false`. Operator activates the bridge daemon when ready.
- **Multi-language Hindi+English** — recommended next phase
  (Phase I).
- **Direct, concise, technical communication.** No filler.
- **Branch is `v8.1-release` locally**, push to `origin2`. Public
  repo is `GamerX3560/Aria-V12` on `main`.
- **All work uncommitted locally.** Operator gates commits;
  recommended 9-way split documented in §3.1.

---

## §13 Identity / secrets (READ-ONLY)

`~/aria/identity.yaml` has:
- 12 email accounts (purpose-tagged) — OAuth tokens at
  `vault/token_<addr>.json` (chmod 600).
- 4 GitHub accounts (2 with PATs, 2 placeholders).
- 1 Android phone (Tailscale 100.91.195.94, KernelSU root) —
  primitives at `~/aria/phone_skill`.
- `personality.ocean` block (Big Five trait vector).
- `goals.standing` block (6 entries).
- **NEW**: should add `webhooks: {github_secret, tasker_secret,
  manual_secret, webui_secret}` for Phase T + Phase J — operator
  picks the secrets, none have been added yet.

**Don't reference passwords/tokens in any reply or doc.**

---

## §14 The exact next step when you resume

1. **Reap stuck rg if needed:** `./bin/kill-stuck-rg.sh --apply`
2. **Verify everything still green:**
   ```
   aria health
   aria test           # expect 428/428
   aria diagnostics    # 16 sections render
   ```
3. **Sanity-check the new surfaces with no work to do yet:**
   ```
   aria skills list --personas       # 7 personas
   aria fetch register gmail         # 12 accounts
   aria fetch register github        # 2 accounts
   aria fetch run-once               # one tick (writes Memory Tree leaves)
   aria brief now                    # one briefing
   aria webui status                 # secret presence check
   aria improve run-once             # daemon dry-run
   ```
4. **If operator wants to use the PWA on phone:**
   - Add `webhooks: { webui_secret: "<long random>" }` to
     `identity.yaml`.
   - `aria webui run --bind 0.0.0.0` (or bind to Tailscale IP).
   - Open `http://gamerx-pc:8420` in phone browser, paste the secret
     when prompted, install as PWA.
5. **Decide commit strategy** (see §3.1 — recommended 9-commit split).
   The 232 working-tree files are sanitized for the public repo
   already (`/home/gamerx/aria-v12-publish` at `65cf7a4`).
6. **Pick the next phase from §9.** Recommended **I (Hindi voice)**
   or **H (vision)**.

---

## §15 Where everything lives

```
~/aria/
├── core/
│   ├── aria_brain.py            # orchestrator + Phase G/V hooks
│   ├── scheduler.py             # priority queue + Semaphore(1)
│   ├── verification.py          # process / file / service checks
│   ├── knowledge_graph.py       # SQLite KG
│   ├── memory_tree.py           # Phase C
│   ├── token_juice.py           # Phase C
│   ├── goal_stack.py            # Phase B-EXEC
│   ├── executive.py             # Phase B-EXEC
│   ├── inner_monologue.py       # Phase D-MONOLOGUE
│   ├── personality_ocean.py     # Phase D-MONOLOGUE
│   ├── persona_state.py         # v12.0-FINISH
│   ├── skill_*.py               # Phase B (registry, executor, schema, verifier, metrics)
│   ├── trust_ladder.py          # Phase B
│   ├── multi_intent.py          # Phase G
│   ├── self_grounding.py        # Phase W
│   ├── self_improvement_cli.py  # Phase E
│   ├── phone_bridge.py          # Phase K
│   ├── phone_ocr.py             # Phase K
│   ├── webhook_cli.py           # Phase T
│   ├── webui_cli.py             # Phase J (NEW)
│   ├── brief_cli.py             # Phase P (NEW)
│   ├── mem0_memory.py           # +harvest_turn (Phase V)
│   ├── context_builder.py       # +[EPISODIC] block (Phase V)
│   └── integrations/            # Phase F
│       ├── gmail_adapter.py
│       └── github_adapter.py
├── services/
│   ├── auto_fetch.py            # Phase C
│   ├── self_improvement_daemon.py  # Phase E
│   ├── webhook_listener.py      # Phase T (+phone_notif branch)
│   ├── webui_server.py          # Phase J (NEW)
│   ├── mcp_server.py            # v11
│   ├── dspy_tuner.py            # v11
│   └── skill_discovery.py       # v11
├── skills/                      # 53 active + 1 deferred (94 dirs incl. legacy)
│   ├── personas/                # 7 (director + career + finance + business + research + content + health)
│   ├── reflect_with_me/         # v12.0-FINISH
│   ├── resume_builder/          # v12.0-FINISH
│   ├── email_triage/            # Phase L
│   ├── ingest_document/         # Phase R (NEW)
│   ├── daily_briefing/          # Phase P (NEW)
│   ├── phone_agent_v2/          # Phase K — enabled: false
│   └── ... (browser, email, voice, desktop, etc.)
├── tests/                       # 428 unit tests
├── voice/                       # listener, transcriber, supertonic_speaker
├── bin/aria                     # extended this session (improve / multi / webhook / webui / brief)
├── memory/                      # KG, exec_history, conversations, prompt_versions
│   ├── memory_tree.db           # Phase C
│   ├── tree/                    # Phase C
│   ├── goals.db                 # Phase B-EXEC
│   ├── trust_ladder.db          # Phase B
│   ├── skill_metrics.db         # Phase B
│   ├── auto_fetch_watermarks.json  # Phase C
│   ├── inner_thoughts.jsonl     # Phase D-MONOLOGUE
│   ├── personality_drift.json   # Phase D-MONOLOGUE
│   ├── improvement_queue.jsonl  # Phase E
│   ├── self_grounding.jsonl     # Phase W
│   ├── webhooks.jsonl           # Phase T
│   └── mem0_qdrant/             # Phase V (long-term episodic)
├── identity.yaml                # operator + email + github + phone (chmod 600)
└── .kiro/
    ├── HANDOFF.md               # ← THIS FILE
    ├── steering/                # always-loaded (02 + 06 updated this session)
    └── specs/
        ├── aria-v11-finalize/                # ✅
        ├── aria-v12-vision/                  # 5 pillars + roadmap + backlog
        ├── aria-v12-phase-b-skill-folders/   # ✅
        ├── aria-v12-phase-c-memory-tree/     # ✅
        ├── aria-v12-phase-bexec-dmono/       # ✅
        ├── aria-v12-finish/                  # ✅
        ├── aria-v12-phase-f-e/               # ✅
        ├── aria-v12-phase-g-l-w-t/           # ✅
        ├── aria-v12-phase-k/                 # ✅ (deferred)
        └── aria-v12-phase-jrvp/              # ✅ (NEW this session)
```

---

## §16 Public repo sync — exact rsync command

When you next make changes locally, sync to the public repo via:

```bash
rsync -av \
  --exclude='.git/' \
  --exclude='.venv/' --exclude='vault/' --exclude='memory/' --exclude='nexus_data/' \
  --exclude='reference_repos/' --exclude='repo_sources/' --exclude='tools/llama.cpp/' \
  --exclude='_rendercv_probe/' --exclude='.migration_backup/' \
  --exclude='__pycache__/' --exclude='*.pyc' \
  --exclude='*.db' --exclude='*.db-shm' --exclude='*.db-wal' \
  --exclude='*.token' --exclude='*.credential' \
  --exclude='identity.yaml' --exclude='security.json' --exclude='memory.json' --exclude='vault.json' \
  --exclude='exec_history.jsonl' --exclude='inner_thoughts.jsonl' --exclude='improvement_queue.jsonl' \
  --exclude='self_grounding.jsonl' --exclude='webhooks.jsonl' \
  --exclude='personality_drift.json' --exclude='auto_fetch_watermarks.json' \
  --exclude='get-pip.py' --exclude='downloads/' --exclude='out/' \
  --exclude='aria-enterprise/src-tauri/target/' --exclude='aria-enterprise/dist/' \
  --exclude='node_modules/' --exclude='.pytest_cache/' --exclude='.ruff_cache/' --exclude='.mypy_cache/' \
  --exclude='HANDOFF_*.md' \
  --exclude='lib/' --exclude='voice/models/' --exclude='voice/cache/' --exclude='voice/*.wav' \
  --exclude='research/' --exclude='study/' --exclude='virtualenvs/' --exclude='visual/' \
  --exclude='distributed-llm/' --exclude='aria-dashboard/' --exclude='dashboard/' --exclude='aria-enterprise/' \
  --exclude='.kiro/secrets/' \
  --exclude='bin/ollama' --exclude='bin/cloudflared' \
  --delete \
  /home/gamerx/aria/ /home/gamerx/aria-v12-publish/

cd /home/gamerx/aria-v12-publish
unset GITHUB_TOKEN  # or use gh's keyring auth
git add -A
git commit -m "<phase summary>"
git push
```

The public repo's `.gitignore` and pinned commit history mean the
sanitization is enforced at sync time, not at Git time.

---

## §17 Live system snapshot

```
Tests:                  428 / 428 passing
Skills (active):        53 (51 in registry + 1 deferred + 1 dormant phone)
Personas:               7 (director, career, finance, business, research, content, health)
Standing goals:         6 (seeded from identity.yaml)
Memory Tree leaves:     0 (auto_fetch is enabled=false by default; register adapters first)
Trust ladder rows:      live data depends on operator runs
Executive tick_count:   0 (loop not auto-started)
Personality drift:      operator-side observation pending
Mem0 episodic:          live (per-turn injection enabled by default)

Working tree (local):   232 files modified, 0 commits in this session
Local last commit:      cea426d  docs: add Kiro and Claude 4.7 handoff documentation
Local branch:           v8.1-release  (origin2/v8.1-release)

Public repo:            GamerX3560/Aria-V12 → main → 65cf7a4
Public last commit:     v12 Phase J + R + V + P — PWA, ingest, episodic recall, daily briefing

Diagnostics sections (16):
  Scheduler / Verifier / Knowledge Graph / Mem0 / Ollama / Compressor
  Prompts / Skills / Goals / Executive / Personality / Memory Tree
  Auto-fetch / Self-improvement / Self-grounding / Webhooks / Exec History
```

---

That's the handover. Welcome back, future you.

**The exact next step lives at §14.** My recommendation when you resume
is **Phase I — Hindi voice**, since the PWA shell is now a clean
delivery surface for it. Phase H (vision) is a strong second if you
want to pull the Qwen3-VL model first.
