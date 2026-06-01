<div align="center">

<h1>🜂 ARIA v12</h1>

<h3><i>A persistent intelligence that knows you, sees what you see, and acts on your behalf.<br/>
Local‑first, on hardware most people own, no cloud subscription required.</i></h3>

<br/>

<a href="#-quick-start"><img src="https://img.shields.io/badge/Quick%20Start-→-blueviolet?style=for-the-badge"></a>
<a href="#-the-five-pillars"><img src="https://img.shields.io/badge/Architecture-The%205%20Pillars-1f6feb?style=for-the-badge"></a>
<a href="#-changelog-v11-→-v12"><img src="https://img.shields.io/badge/Changelog-v11%20→%20v12-2ea043?style=for-the-badge"></a>
<a href="#-roadmap"><img src="https://img.shields.io/badge/Roadmap-18%20phases-orange?style=for-the-badge"></a>

<br/>

![Tests](https://img.shields.io/badge/tests-428%20%2F%20428%20passing-brightgreen?style=flat-square&logo=pytest)
![Skills](https://img.shields.io/badge/skills-51%20(7%20personas)-purple?style=flat-square)
![LLM](https://img.shields.io/badge/LLM-aria--qwen%20(qwen3.5%3A4b)-orange?style=flat-square&logo=ollama)
![Hardware](https://img.shields.io/badge/GPU-AMD%20RX%206600%20(8GB)-red?style=flat-square&logo=amd)
![License](https://img.shields.io/badge/license-MIT-blue?style=flat-square)
![Platform](https://img.shields.io/badge/platform-Arch%20Linux%20%2B%20Hyprland-1793D1?style=flat-square&logo=arch-linux)
![Python](https://img.shields.io/badge/python-3.12%2B-3776AB?style=flat-square&logo=python)

<br/>

<sub>
Built solo by <a href="https://github.com/GamerX3560">@GamerX3560</a> · Pune, India · 2026<br/>
Better than Jarvis. Local-only. Self-evolving. Multi-language.
</sub>

</div>

---

## ✨ TL;DR

**ARIA is your second brain that runs entirely on your laptop.**
It speaks first when it has something useful to say, sees what you see, remembers what you talked about three weeks ago, and gets better while you sleep.

* **One LLM** — `aria-qwen` (qwen3.5:4b custom Modelfile) on Ollama, ROCm, single AMD RX 6600 (8GB VRAM).
* **One brain** — `core/aria_brain.py` reachable through Telegram, voice, CLI, and an MCP server.
* **One queue** — every LLM call funnels through `core/scheduler.py` (`Semaphore(1)`), so nothing collides on the GPU.
* **51 skills** — Anthropic-spec SKILL.md folders, including 7 specialist personas (Director, Career, Finance, Business, Research, Content, Health).
* **Memory Tree** — Markdown vault that gives the brain narrative life-shape without burning tokens.
* **Executive layer** — autonomous tick loop that picks tasks against goals; never sits idle.
* **Self-improvement daemon** — daily failure-clustering pass + auto-rollback on prompt regressions.
* **Native integrations** — Gmail (12 accounts) + GitHub (2 accounts), wired into the auto-fetch pipe.
* **Hard constraints (NEVER violated):** single LLM resident, 16GB RAM ceiling, no paid services in the hot path, every action verified before the brain claims success.

---

## 🎬 What it actually does

```text
You    : "Hey ARIA, what's brewing in my email this week?"
ARIA   : [SKILL personas/finance]
         "Three things stand out from your inbox in the last 7 days:

          1. Upwork sent two qualifying gig invites for Python automation
             (avg pay band ₹2.5-4.2k/hr); the second one closes Wednesday.
          2. ADYPU emailed about the Kaggle internship final list. Your name
             is on it. Confirmation deadline: Friday 5pm.
          3. The Razorpay statement for May landed. Net inflow ₹12,450,
             outflow ₹7,820 — net positive ₹4,630.

          Want me to draft the Upwork response and pre-fill the
          confirmation form for ADYPU? Both are tier-2, dry-run + confirm."

You    : "yes do it"
ARIA   : [VERIFIED] email_agent — drafted reply to Upwork (saved as DRAFT,
         not sent). Click here to review: gmail.com/mail/...
         [VERIFIED] browser_agent — pre-filled ADYPU form, screenshot at
         /tmp/adypu_form.png. Confirm to submit?
```

**No hardcoded paths. No "I'm sorry, I can't help with that." No subscription paywall.**
Every line above is a real flow ARIA's existing skills support today.

---

## 🏛️ The Five Pillars

> Most agents are reactive: prompt → plan → execute → wait. ARIA is **persistent**: it observes, thinks, remembers, and acts on its own goals continuously, with you in the loop, not driving every step.

```
┌────────────────────────────────────────────────────────────────────────────────┐
│                                                                                │
│   1. KNOWING       2. SEEING       3. THINKING      4. ACTING      5. PRESENTING│
│   ───────────      ──────────      ────────────     ─────────      ────────────│
│   Memory Tree      Vision routing  Executive layer  Skills         Voice (en+hi)│
│   Auto-fetch       Computer use    Goal stack       Integrations   Web/PWA     │
│   TokenJuice       Continuous      Inner monologue  Trust ladder   MCP         │
│   KG facts         perception      Personality      Earning packs  Webhooks    │
│   Episodic recall  (opt-in)        Conversation     Verifier       Daily brief │
│                                    modes            contract                   │
│                                                                                │
└────────────────────────────────────────────────────────────────────────────────┘
```

### 1. **Knowing** — ARIA knows you before you prompt
- **Memory Tree** (`core/memory_tree.py`): Obsidian-style Markdown vault under `~/aria/memory/tree/` with progressive zoom (root → branch → leaf). Atomic writes, content-addressed chunk IDs, FTS5+vector tiered search lifted from [echovault](https://github.com/mraza007/echovault) (MIT, attributed in code).
- **Auto-fetch loop** (`services/auto_fetch.py`): every 20 min, walks every connected source. Folds fresh data into the tree.
- **TokenJuice** (`core/token_juice.py`): pre-LLM compression — HTML→Markdown via [trafilatura](https://github.com/adbar/trafilatura), email-quote dedupe, URL shortening. ≥50% reduction on real marketing emails.
- **Knowledge Graph** stays as the atomic-fact source of truth. The tree holds compressed narrative.

### 2. **Seeing** — ARIA looks at what you're looking at *(roadmap)*
- Vision-aware routing: when an image lands, hot-swap aria-qwen out and Qwen3-VL-4B-Instruct in for the turn (~25s budget), then swap back. Fits in 8GB VRAM via the single-model rule.
- Computer-use grounding: VLM-grounded click loop on Wayland (ydotool / grim / slurp).
- Continuous perception (opt-in): screenshot + active window + calendar lookahead feed the Executive layer's tick context. Local only.

### 3. **Thinking** — ARIA has its own goals, opinions, and timing
- **Executive layer** (`core/executive.py`): a second LLM-routed loop above the brain. The brain is the operator for a single turn; the Executive is the CEO that decides what to work on, when to interrupt, how to prioritize. Routes through the scheduler at `Priority.BATCH`, never blocks user-facing turns.
- **Goal stack** (`core/goal_stack.py`): three-tier SQLite store (standing / short-term / atomic). Standing goals seeded from `identity.yaml`. Append-only audit.
- **Inner monologue** (`core/inner_monologue.py`): every ~90s while you're online, asks the brain "anything to say right now?" Confidence gate at 0.7, daily quota of 8, channel-aware. Speaks first only when worth saying.
- **Personality engine** (`core/personality_ocean.py`): Big Five OCEAN trait vector (defaults: O=0.85, C=0.85, E=0.40, A=0.75, N=0.20). Anti-drift detector is failure-closed — never blocks a real turn.
- **7 specialist personas** under `skills/personas/`: Director (default voice), Career & Reputation, Finance & Earnings, Business Operator, Research & Learning, Content Studio, Health & Habits. Each has its own retrieval slice + toolset + system prompt.
- **Conversation modes**: `reflect_with_me` (weekly reflection grounded in real Memory Tree leaves), with `brainstorm_with_me` and `plan_my_future` next.

### 4. **Acting** — ARIA does what you'd do, with full access
- **51 skills** under `skills/<name>/SKILL.md` (Anthropic spec). Browser, email, deep research, screenshot, voice, computer-use, code editing, image gen, you name it.
- **Verifier contract** (`core/skill_verifier.py`): every skill declares `verifies: [...]` rules. The executor runs every rule against captured stdout / exit / file snapshots, and the brain quotes `[VERIFIED] / [UNVERIFIED] / [CONFIRM] / [BLOCKED]` envelopes verbatim. **No paraphrase-induced hallucination.**
- **Trust ladder** (`core/trust_ladder.py`): five tiers from read-only to first-time-tool. Tier ≥ 2 dry-runs first, asks for confirmation, then runs. Tier 3 always asks. Auto-promotes after N successful confirmations.
- **Native integrations** (`core/integrations/`): Gmail (12 accounts via OAuth) + GitHub (multi-account via PAT, ETag conditional polling). Calendar / Drive / Notion / Slack / LinkedIn deferred to v12.x (need separate OAuth scopes).
- **Resume builder** (`skills/resume_builder/`): identity.yaml → [RenderCV](https://github.com/rendercv/rendercv) (Apache 2.0, Typst-backed) → ATS-compliant PDF. Optional `--polish` opt-in for LLM bullet rewrites (fail-open).

### 5. **Improving** — ARIA gets better while you sleep
- **Failure is curriculum**: every `exec_history.jsonl` row tagged with `prompt_bug / skill_bug / tool_missing / verifier_blocked / runtime_error / timeout / trust_blocked / ambiguous_input`.
- **Self-improvement daemon** (`services/self_improvement_daemon.py`): daily pass clusters failures by `(skill, tag)`, routes each cluster to its remediation lane, dedupes within 24h.
- **Auto-rollback** on prompt regressions: if a promoted prompt drops ≥10pp in success rate after ≥20 invocations within a 7-day window, revert via `prompt_versions.revert_last_promotion`.
- **GEPA + DSPy + skill discovery**: existing scaffolding from v11; the daemon now writes to its queue. `aria gepa --apply <skill>` / `aria evolve <skill>` runs the actual remediation.

### 6. **Presenting** *(partially shipped)*
- **MCP server** ([Anthropic Model Context Protocol](https://modelcontextprotocol.io)) — already done. Drives ARIA from Claude Desktop / Cursor / Aider with 7 tools.
- **Voice** — Supertonic-3 (English) shipped; IndicParler-TTS / Futurix Hindi-TTS for Hinglish in Phase I.
- **Web UI / PWA** — thin FastAPI shell at `gamerx.local:8420` in Phase J.
- **Daily briefing** — 60-second TTS at 8am in Phase P.

---

## 🛠️ Tech Stack

<div align="center">

| Layer | Tool | Why |
|---|---|---|
| **LLM runtime** | [Ollama](https://ollama.com) + custom Modelfile | Single resident model, ROCm on RX 6600 |
| **LLM** | [qwen3.5:4b](https://huggingface.co/Qwen/Qwen2.5-4B-Instruct) | Fits in 8GB, fast, multi-lingual, Apache 2.0 |
| **Schemas** | [Pydantic v2](https://github.com/pydantic/pydantic) + [instructor](https://github.com/instructor-ai/instructor) | Every structured output validated |
| **Memory Tree** | SQLite + FTS5 + on-disk Markdown | Operator-readable vault, derived index |
| **Vector store** | [Mem0](https://github.com/mem0ai/mem0) + [Qdrant](https://github.com/qdrant/qdrant) | Episodic recall |
| **Compression** | [trafilatura](https://github.com/adbar/trafilatura) + [markdownify](https://github.com/matthewwithanm/python-markdownify) + [LLMLingua-2](https://github.com/microsoft/LLMLingua) | Pre-LLM (TokenJuice) + late-stage (LLMLingua) |
| **STT** | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (planned: whisper-large-v3-turbo INT8) | CPU-only, low VRAM impact |
| **TTS** | [Supertonic-3 ONNX](https://github.com/supertone-inc/supertonic) (planned: Futurix Hindi-TTS) | CPU, multi-language |
| **Browser** | [browser-use](https://github.com/browser-use/browser-use) + Playwright | CDP-attached browsing |
| **Resume** | [RenderCV](https://github.com/rendercv/rendercv) (Apache 2.0, Typst) | ATS-compliant deterministic PDF |
| **Optimizer** | [DSPy](https://github.com/stanfordnlp/dspy) + [GEPA](https://github.com/gepa-ai/gepa) | Reflective prompt evolution |
| **Telegram** | [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot) | Long-poll daemon |
| **MCP** | Anthropic [Model Context Protocol](https://modelcontextprotocol.io) | Drives ARIA from external clients |
| **Desktop** | `ydotool`, `grim`, `slurp` (Wayland) | xdotool silently fails on Wayland |

</div>

---

## 📊 Changelog: v11 → v12

> v11 was about stabilizing the brain. v12 is about giving it a life of its own.

<details open>
<summary><b>🔥 Major additions in v12</b></summary>

### **Phase B — Skill folders migration** *(Anthropic SKILL.md spec)*
- 39 flat `skills/<name>.py` files → `skills/<name>/SKILL.md` + `skill.py` folders.
- Pydantic-typed manifests (`core/skill_schema.py`).
- Vector + keyword tiered search (`core/skill_registry.py`).
- Verifier contract (`core/skill_verifier.py`) — pure rule evaluator, no eval/exec.
- Verifier-aware executor (`core/skill_executor.py`) emits `[VERIFIED] / [UNVERIFIED] / [CONFIRM] / [BLOCKED] / [TIMED OUT]` envelopes.
- Per-skill metrics SQLite store (`core/skill_metrics.py`).
- Five-tier trust ladder (`core/trust_ladder.py`) with auto-promotion + audit log.

### **Phase C — Memory Tree, TokenJuice, Auto-fetch** *(local-first hierarchical memory)*
- `core/memory_tree.py` — Markdown vault under `~/aria/memory/tree/`, atomic writes (tmp → fsync → rename → SQL transaction), content-addressed chunk IDs.
- Tiered FTS5 + vector search (FTS first; embed only when <3 strong hits).
- Root → branch → leaf retrieve walker with token budget.
- `core/token_juice.py` — pre-LLM compression with email-specific rules (URL footer dropped). Failure-closed.
- `services/auto_fetch.py` — 20-min daemon, three triggers (Time / Change / Message), quiet hours, watermark store with atomic rename.

### **Phase B-EXEC + D-MONOLOGUE — Autonomy layer**
- `core/goal_stack.py` — 3-tier SQLite store, append-only audit, idempotent seeding from `identity.yaml`.
- `core/executive.py` — autonomous tick loop, `BATCH`-priority dispatch, change-trigger callbacks.
- `core/inner_monologue.py` — confidence-gated proactive speech, daily quota, JSONL audit.
- `core/personality_ocean.py` — Big Five trait vector + anti-drift detector.

### **Phase v12.0-FINISH — 7 personas + TALK + EARN**
- 5 new specialist personas joining Director + Career: Finance, Business, Research, Content, Health.
- Persona dispatch payload (`core/persona_state.py`) — verifier-aware persona invocation queues a system-prompt swap for the next turn (TTL=1).
- `skills/reflect_with_me/` — first conversation-mode skill, grounded in real Memory Tree leaves.
- `skills/resume_builder/` — RenderCV-backed ATS-compliant PDF generation from `identity.yaml`. Optional `--polish` opt-in for LLM rewrites (fail-open).

### **Phase F — Native integrations**
- `core/integrations/gmail_adapter.py` — incremental sync via `users.history.list` with 404 fallback to `messages.list`. Per-account state encoded as base64 JSON in the single watermark slot. 12 accounts discovered live.
- `core/integrations/github_adapter.py` — ETag conditional polling, `X-Poll-Interval` obedience, 7 event types rendered to Markdown. Stdlib + httpx, no PyGithub. Live HTTP 200 + real events confirmed.

### **Phase E — Self-improvement daemon**
- `services/self_improvement_daemon.py` — daily failure clustering by `(skill, tag)`, six-lane routing, dedupe within 24h.
- Auto-rollback for prompt regressions: ≥10pp drop, ≥20 invocations, 7-day window. Reverts via `prompt_versions.revert_last_promotion`.
- Failure-closed everywhere — never raises.

### **Phase G + L + W + T — Compound prompts, triage, grounding, webhooks**
- `core/multi_intent.py` — DAG decomposer for compound prompts. Pydantic schema, Kahn topological sort, placeholder substitution (`{{<intent_id>.output}}`). Brain wiring: only fires when `looks_compound(text)` and brain didn't already emit single `[SKILL ...]`. Live probe: real qwen produces 3-step DAG for "open brave then take a screenshot then save it to /tmp/result.png".
- `skills/email_triage/` — reads email leaves filed by Phase F's Gmail adapter, classifies into 6 categories (URGENT / ACTION_REQUIRED / INFORMATIONAL / TRANSACTIONAL / SECURITY_ALERT / NOISE) via `ollama.chat_json`, saves a daily report leaf at `domains/email/_triage/triage_<date>.md`. Read-only; no Gmail writes in v12.0.
- `core/self_grounding.py` — for tier-3 destructive skills, brain runs a confidence check **before** the trust ladder. Low-confidence + ambiguous → returns a *targeted* clarifying question instead of a generic prompt. Audit log at `~/aria/memory/self_grounding.jsonl`.
- `services/webhook_listener.py` — FastAPI listener at `/webhook/{channel}`. HMAC-SHA256 for GitHub, Bearer for Tasker / manual, Stripe-style HMAC + timestamp tolerance for Stripe. Replay-protection ring buffer. Synthetic prompt → brain dispatch via `asyncio.create_task` so 202 returns immediately.

### **Phase K — Phone agent v2 (composable, deferred)**
- `core/phone_bridge.py` — programmatic wrapper around the existing IPC bridge at `/tmp/aria_bridge.sock`. Mirrors the `~/aria/phone_skill` CLI 1:1: tap, swipe, type, screenshot, launch, force_stop, battery_level, etc. Failure-closed (returns `ERROR:` strings).
- `core/phone_ocr.py` — EasyOCR-backed `find_text` returns `Match` objects with centre-tap coordinates. English + Hindi (Devanagari) so labels in either language work. `gpu=False` to keep the GPU free for the brain.
- `skills/phone_agent_v2/` — 9-verb agentic skill (status / open / close / screenshot / tap / type / scroll / find / battery). Verifier sentinel is `phone:`. **`enabled: false`** until the operator wires the bridge daemon — flip the manifest to activate.
- `services/webhook_listener.py` extension — `/webhook/manual` recognizes `{"kind": "phone_notif", ...}` payloads and produces `[webhook:phone] notif from <app>: <title>: <body>` synthetic prompts so phone notifications flow into the brain.

</details>

<details>
<summary><b>📉 What stayed the same (v11 floor)</b></summary>

The v11 stabilization run is the floor — every v12 change is additive or behind a flag. Disabling Memory Tree, the autonomy loops, and the integrations reverts the brain to byte-identical v11.1 behaviour.

| Subsystem | Behavior |
|---|---|
| Brain orchestrator (`core/aria_brain.py`) | Untouched core flow; `[SKILL ...]` dispatch is additive |
| Single-LLM scheduler (`core/scheduler.py`) | Still the canonical chokepoint for every Ollama call |
| Verification engine (`core/verification.py`) | Process / file / service checks + circuit breaker |
| Knowledge Graph (`core/knowledge_graph.py`) | Still the source of truth for atomic facts |
| Mem0 + Qdrant | Native extractor still bypassed (qwen3.5:4b output is too noisy) |
| LLMLingua-2 compressor | Still in the late-stage pipe |
| MCP server | 7 tools, drives ARIA from Claude Desktop / Cursor / Aider |
| DSPy tuner + GEPA + skill discovery | Now fed real signal by Phase E daemon |

</details>

<details>
<summary><b>🧪 Test count</b></summary>

| Phase | Tests added | Cumulative |
|---|---:|---:|
| v11.1 stabilization | 98 | 98 |
| v12 Phase B (skill folders) | +43 | 141 |
| v12 Phase B-EXEC + D-MONOLOGUE | +56 | 197 |
| v12 Phase C (Memory Tree) | +52 | 249 |
| v12.0-FINISH (personas + reflect + resume) | +31 | 280 |
| v12 Phase F + E (integrations + self-improvement) | +34 | 314 |
| v12 Phase G + L + W + T (multi-intent + triage + grounding + webhook) | +50 | 364 |
| v12 Phase K (phone agent v2) | +34 | 398 |
| v12 Phase J + R + V + P (PWA + ingest + episodic + briefing) | +30 | **428** |

`./bin/aria test` runs full unittest discovery.

</details>

---

## 🚀 Quick start

> **Heads up:** ARIA is purpose-built for the operator's machine (Arch Linux + Hyprland + AMD RX 6600). It runs everywhere Linux + Ollama + ROCm runs, but expect to tweak `bin/Modelfile.aria-qwen` for different VRAM budgets.

### Prerequisites

```bash
# Arch / EndeavourOS
yay -S ollama-rocm python python-virtualenv ydotool grim slurp \
       qdrant ffmpeg rocm-hip-runtime tesseract \
       typst pandoc git
```

### Install

```bash
git clone https://github.com/GamerX3560/Aria-V12.git ~/aria
cd ~/aria

python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Build the canonical model
ollama create aria-qwen -f bin/Modelfile.aria-qwen

# Configure your identity (template provided)
cp identity.yaml.example identity.yaml
chmod 600 identity.yaml
$EDITOR identity.yaml      # fill in your details

# Sanity check
./bin/aria health          # Ollama + Qdrant + stuck-rg reaper
./bin/aria test            # 314 / 314 passing expected
./bin/aria diagnostics     # 14-section state report
```

### Use it

```bash
# Goals + autonomy
./bin/aria goals seed                # load standing goals from identity.yaml
./bin/aria executive run-once        # one autonomy tick
./bin/aria personality show          # OCEAN trait vector

# Memory + integrations
./bin/aria fetch register gmail      # plug in Gmail
./bin/aria fetch register github     # plug in GitHub
./bin/aria fetch run-once            # force one fetch pass
./bin/aria memory search "thesis"    # search Memory Tree

# Skills + personas
./bin/aria skills list               # all 51 skills
./bin/aria skills list --personas    # 7 personas
./bin/aria skills run reflect_with_me   # weekly reflection
./bin/aria skills run resume_builder --output ~/aria/out/resume.pdf

# Self-improvement
./bin/aria improve run-once          # daily failure-clustering pass
./bin/aria improve queue -n 20       # tail the improvement queue

# Telegram + voice
python router.py                     # starts Telegram + voice listener
```

### Plug it into Claude Desktop / Cursor / Aider

ARIA exposes 7 tools over MCP. Add to your client's `mcp.json`:

```json
{
  "mcpServers": {
    "aria": {
      "command": "/home/<you>/aria/.venv/bin/python",
      "args": ["-m", "services.mcp_server"],
      "env": {}
    }
  }
}
```

---

## 🧰 The `aria` CLI

```text
aria help                  subcommand list
aria health                Ollama + Qdrant + stuck-rg reaper
aria diagnostics           14-section state report
aria reap                  kill stuck Kiro ripgrep workers
aria test                  full unittest suite (314)

aria mcp                   start the MCP server (stdio)
aria handbook              rebuild docs/ARIA_v11_Handbook.docx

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
aria juice  <file|->                  preview compression

# v12 Phase F + E (NEW)
aria fetch register gmail|github     register a real-world adapter
aria improve status                  daemon config + 24h queue summary
aria improve run-once                trigger a daemon pass
aria improve queue [-n 20]           tail improvement_queue.jsonl

# v12 Phase G + L + W + T (NEW)
aria multi decompose <prompt>        preview a multi-intent DAG
aria multi run <prompt>              decompose AND execute a DAG
aria webhook status                  listener config + 24h audit summary
aria webhook run [--bind --port]     start the webhook listener
aria skills run email_triage         classify last 24h of email leaves
```

---

## 🗺️ Roadmap

> The full ordered list lives in [`.kiro/specs/aria-v12-vision/roadmap.md`](.kiro/specs/aria-v12-vision/roadmap.md).

### v12.0 — **shipped**

| Phase | Title |
|---|---|
| ✅ A | Live field test |
| ✅ B | Skill folders migration |
| ✅ C | Memory Tree + TokenJuice + Auto-fetch |
| ✅ B-EXEC | Executive layer + Goal stack |
| ✅ C-PERSONAS | 7 specialist personas |
| ✅ D | Per-skill metrics |
| ✅ D-MONOLOGUE | Inner monologue + personality |
| ✅ TRUST | Trust ladder + dry-run mode |
| ✅ TALK (1/3) | `reflect_with_me` |
| ✅ EARN-RESUME | RenderCV-backed resume builder |
| ✅ E | Failure-tag self-improvement daemon |
| ✅ F | Gmail + GitHub adapters |
| ✅ G | Multi-intent decomposition |
| ✅ L | Email triage |
| ✅ W | Self-grounding clarifying questions |
| ✅ T | Webhook adapter |
| ✅ J | Web UI / PWA (FastAPI + SSE + service worker) |
| ✅ R | Knowledge mining (PDF / DOCX / TXT → tree) |
| ✅ V | Long-term episodic recall (Mem0 per-turn injection + harvest) |
| ✅ P | Daily briefing |
| 📦 K | Phone agent v2 — built, tested, `enabled: false` until operator activates the bridge |

### v12.x — **queued**

| Phase | Title | Why next |
|---|---|---|
| **H** | Vision routing (Qwen3-VL hot-swap) | Debug from screenshots |
| **I** | Multi-language voice (Hindi + Hinglish) | Code-switch mid-sentence |
| **M** | Calendar awareness | Conflict detection + today's events into tree |
| **N** | Computer-use agent v2 | VLM-grounded click loop on Wayland |
| **O** | Auto-rollback on eval regression | Tighter than Phase E (uses fixtures) |
| **Q** | Continuous skill research | Daily awesome-* mining |
| **S** | Tab / browser power-user pack | Bookmark dedupe, tab cull, history search |
| **U** | Mass-IO automation pack | Batch rename, transcode, photo culling |
| **X** | Composio fallback | Long-tail integrations without native clients |

### Deferred (operator-side activation)

- 📞 **Phone agent** (Phase K) — **built and fully tested in v12.x**, parked at `skills/phone_agent_v2/` with `enabled: false`. The IPC bridge wrapper (`core/phone_bridge.py`), OCR finder (`core/phone_ocr.py`), 9-verb composable skill, and notification-mirror webhook branch are all shipped. Reactivate by starting the bridge daemon and flipping the manifest.
- 🌙 **Memory Tree compaction** (Phase C carry-over) — needs ≥1 night of leaves to test against.

---

## 🧭 Architecture map

```
                ┌──────────────────────────────────────────────────────────┐
                │                    ARIA Brain (v11.1)                    │
                │  + Phase B  : [SKILL <name>] dispatch via skill_executor │
                │  + Phase C  : memory_tree_section ahead of kg_facts      │
                │  + v12-FIN  : persona payload swap on next-turn prompt   │
                └─────────────────────────────┬────────────────────────────┘
                                              │ all calls priority-routed
                  ┌───────────────────────────▼───────────────────────────┐
                  │  core/scheduler.py — VOICE > USER_INPUT > SERVICE > BATCH │
                  └─┬───────────────┬─────────────┬─────────────┬─────────┘
                    │               │             │             │
        ┌───────────▼┐ ┌────────────▼────────┐ ┌──▼──────────┐ ┌▼────────────────┐
        │ Skill      │ │ Executive (BATCH)   │ │ Inner       │ │ Self-improve   │
        │ Executor   │ │ tick every 60s      │ │ monologue   │ │ daemon          │
        │ verifier-  │ │ picks goal,         │ │ every 90s   │ │ daily, clusters│
        │ aware      │ │ dispatches skill    │ │ conf ≥ 0.7  │ │ failures by tag│
        │ envelope   │ └─────────┬───────────┘ └──┬──────────┘ └──┬─────────────┘
        └─────┬──────┘           │                │               │
              │            ┌─────▼──────┐  ┌──────▼─────────┐ ┌───▼──────────────┐
              │            │ Goal stack │  │ inner_thoughts │ │ improvement_queue│
              │            │ goals.db   │  │  .jsonl        │ │  .jsonl          │
              │            └─────┬──────┘  └────────────────┘ └──────────────────┘
              │                  │ Change-trigger callbacks
              │                  │ (on_memory_tree_leaf_added,
              │                  │  on_skill_failure)
              │                  │
              ▼                  ▼
        ┌──────────┐  ┌─────────────────────────────────────────────────┐
        │ exec_    │  │  services/auto_fetch.py (20m cadence)            │
        │ history  │  │  ├─ LocalDirectoryAdapter (vault/inbox/)         │
        │ skill_   │  │  ├─ GmailAdapter        (12 accounts, OAuth)     │
        │ metrics  │  │  └─ GitHubAdapter       (2 PATs, ETag polling)   │
        │ trust_   │  │     → core/token_juice.compress()                │
        │ ladder   │  │     → MemoryTree.add_leaf() (atomic)             │
        └──────────┘  │     → fires Executive.on_memory_tree_leaf_added  │
                      └────────────────────────┬────────────────────────┘
                                               │
                                               ▼
                      ┌────────────────────────────────────────────────────┐
                      │  ~/aria/memory/tree/                                │
                      │  ├── root.md                                       │
                      │  ├── domains/<d>/_summary.md                       │
                      │  └── leaves/<yyyy>/<mm>/<dd>/<source>_<digest>.md │
                      │  ~/aria/memory/memory_tree.db                      │
                      │  └── chunks + chunks_fts (FTS5) + embeddings       │
                      └────────────────────────────────────────────────────┘
```

---

## ⚙️ Hardware constraints (NEVER violate)

| Component | Spec | Notes |
|---|---|---|
| CPU | AMD Ryzen 5 3400G (4C/8T) | Helper models (LLMLingua, faster-whisper) run on CPU |
| RAM | 16 GB DDR4 | Hard ceiling |
| GPU | AMD Radeon RX 6600 — **8 GB VRAM** | `HSA_OVERRIDE_GFX_VERSION=10.3.0` required |
| OS | Arch Linux + Hyprland (Wayland) | `ydotool` / `grim` / `slurp`; **no xdotool** |
| Display server | PipeWire/Wayland | Vision tasks must hot-swap models, not co-resident |

**Single-Model rule:** only one model in VRAM at a time. Vision (Qwen3-VL) and image-gen (Flux/SDXL) hot-swap; helpers stay on CPU.

---

## 🔐 Safety & Trust

ARIA is given **aggressive autonomy with aggressive guardrails.**

- **5-tier trust ladder.** Read-only ops are tier-1 (no friction). Outbound ops (sending email, posting to LinkedIn) start at tier-2 (dry-run + confirm). Destructive ops (`rm`, DROP TABLE, force-push) are tier-3 (always ask, even after auto-promotion).
- **Verifier contract.** Every skill declares what success looks like. The brain quotes the verifier envelope verbatim. No paraphrase-induced hallucination of "task succeeded".
- **Failure-closed everywhere.** TokenJuice, the executive loop, the inner monologue, the personality engine, and the self-improvement daemon all degrade to "do nothing" rather than "do the wrong thing".
- **Append-only audit logs.** Goals, trust confirmations, prompt promotions, executive ticks, inner thoughts (sent and skipped), self-improvement decisions — all immutable JSONL.
- **No paid services in the hot path.** Cloud APIs are BATCH-priority and require explicit opt-in.

---

## 📂 Repo layout

```
aria/
├── core/                        # brain, scheduler, memory, KG, browser, etc.
│   ├── aria_brain.py            # orchestrator
│   ├── scheduler.py             # priority queue + Semaphore(1)
│   ├── verification.py          # process / file / service checks
│   ├── knowledge_graph.py       # SQLite entity-edge store
│   ├── memory_tree.py           # 🆕 hierarchical Markdown vault (Phase C)
│   ├── token_juice.py           # 🆕 pre-LLM compression (Phase C)
│   ├── goal_stack.py            # 🆕 3-tier SQLite store (Phase B-EXEC)
│   ├── executive.py             # 🆕 autonomous tick loop (Phase B-EXEC)
│   ├── inner_monologue.py       # 🆕 confidence-gated speech (Phase D-MONOLOGUE)
│   ├── personality_ocean.py     # 🆕 Big Five trait vector (Phase D-MONOLOGUE)
│   ├── persona_state.py         # 🆕 persona dispatch singleton (v12.0-FINISH)
│   ├── skill_schema.py          # 🆕 Pydantic SKILL.md (Phase B)
│   ├── skill_registry.py        # 🆕 walks + searches skills/ (Phase B)
│   ├── skill_executor.py        # 🆕 verifier-aware envelope (Phase B)
│   ├── skill_verifier.py        # 🆕 pure rule evaluator (Phase B)
│   ├── skill_metrics.py         # 🆕 per-skill metrics SQLite (Phase B)
│   ├── trust_ladder.py          # 🆕 5-tier with audit (Phase B)
│   ├── integrations/            # 🆕 native integrations (Phase F)
│   │   ├── gmail_adapter.py     # 🆕 12-account incremental sync
│   │   └── github_adapter.py    # 🆕 ETag conditional polling
│   └── *_cli.py                 # argparse front-ends for each module
├── services/
│   ├── mcp_server.py            # 7-tool MCP server
│   ├── auto_fetch.py            # 🆕 20-min daemon (Phase C)
│   ├── self_improvement_daemon.py  # 🆕 daily failure clustering (Phase E)
│   ├── dspy_tuner.py            # nightly tuning
│   └── skill_discovery.py       # weekly awesome-* scanner
├── skills/                      # 🆕 51 SKILL.md folders
│   ├── personas/                # 🆕 7 specialist personas
│   │   ├── director/            # default conversational front
│   │   ├── career/              # LinkedIn / GitHub / resume
│   │   ├── finance/             # spend / earnings
│   │   ├── business/            # per-venture KPIs
│   │   ├── research/            # paper distillation
│   │   ├── content/             # YouTube / X / blog
│   │   └── health/              # sleep / habits
│   ├── reflect_with_me/         # 🆕 TALK skill (v12.0-FINISH)
│   ├── resume_builder/          # 🆕 EARN skill (v12.0-FINISH)
│   ├── phone_agent_v2/          # 🅿️ deferred (status: deferred)
│   └── <39 migrated skills>/    # browser, email, voice, desktop, etc.
├── voice/                       # listener, transcriber, supertonic_speaker
├── tests/                       # 🆕 314 unit tests (was 98 at v11.1)
├── bin/
│   ├── aria                     # CLI entrypoint
│   ├── Modelfile.aria-qwen      # canonical Modelfile
│   └── kill-stuck-rg.sh
├── docs/
│   ├── field_tests/run_*.md     # latest acceptance run
│   └── ARIA_v11_Handbook.docx
├── .kiro/                       # Kiro workspace config (specs + steering)
│   ├── specs/
│   │   ├── aria-v11-finalize/                # ✅
│   │   ├── aria-v12-vision/                  # north-star + roadmap
│   │   ├── aria-v12-phase-b-skill-folders/   # ✅
│   │   ├── aria-v12-phase-bexec-dmono/       # ✅
│   │   ├── aria-v12-phase-c-memory-tree/     # ✅
│   │   ├── aria-v12-finish/                  # ✅
│   │   └── aria-v12-phase-f-e/               # ✅
│   └── steering/                # always-loaded context for Kiro IDE
├── identity.yaml.example        # 🆕 template (real identity.yaml is gitignored)
├── config.yaml                  # runtime config (model, voice, ollama)
├── SKILLS_REGISTRY.md           # AUTO-GENERATED — `aria skills regen-registry`
├── SOUL.md / CLAUDE.md          # behavioral guidelines
└── router.py                    # entry point (Telegram + bootstrap)
```

---

## 🤝 Contributing

ARIA is primarily a personal project, but the architecture is designed to be lifted. PRs welcome for:

- New skill folders (drop `skills/<name>/SKILL.md` + `skill.py`).
- New `core/integrations/` adapters (Calendar / Notion / Slack / etc.).
- Additional persona retrieval slices.
- Bug reports for the verifier contract or the trust ladder.

**Before submitting:**

```bash
./bin/aria test            # all 314 must pass
./bin/aria diagnostics     # all sections render
ruff check core/ skills/ tests/
```

---

## 📜 Attribution

ARIA stands on the shoulders of the open-source community. Notable patterns lifted with attribution in code:

- **OpenHuman** ([tinyhumansai/openhuman](https://github.com/tinyhumansai/openhuman)) — Memory Tree gitbook design + auto-fetch loop pattern.
- **echovault** ([mraza007/echovault](https://github.com/mraza007/echovault), MIT, 2026) — tiered FTS5 + vector search.
- **napkin** ([Michaelliv/napkin](https://github.com/Michaelliv/napkin), MIT) — 4-level progressive disclosure ladder.
- **A-Mem** ([WujiangXu/A-mem](https://github.com/WujiangXu/A-mem), NeurIPS 2025) — Zettelkasten note frontmatter.
- **GEPA** ([gepa-ai/gepa](https://github.com/gepa-ai/gepa)) — reflective prompt evolution.
- **DSPy** ([stanfordnlp/dspy](https://github.com/stanfordnlp/dspy)) — programmatic prompt optimization.
- **RenderCV** ([rendercv/rendercv](https://github.com/rendercv/rendercv), Apache 2.0) — Typst-backed deterministic resume PDF.
- **proactiveagents.dev** — three-trigger model (Time / Change / Message) for the Executive layer.

Content from external sources was rephrased for compliance with licensing restrictions.

---

## 📄 License

[MIT](LICENSE) — do anything. Attribution appreciated. No warranty, the operator runs the brain at their own risk (literally — the brain has root on this machine).

---

<div align="center">

<sub>Built in Pune, India · 2026 · ARIA v12.0</sub><br/>
<sub>"Better than Jarvis. Local-only. Self-evolving. Multi-language."</sub>

</div>
