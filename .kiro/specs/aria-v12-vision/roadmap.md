# ARIA v12 — Roadmap

> Ordered list of phases from "highest leverage right now" to "long
> horizon". Each phase is small enough to ship in one focused session.
> Each phase has a "definition of done" that is testable.
>
> **Reordered 2026-05-31** twice — first after the OpenHuman /
> self-evolving research (foundation phases first), then after the
> autonomy / human-presence / persona research (executive layer +
> personas + inner monologue inserted, phone deferred). See the
> `research-2026-05-31.md` and `research-2026-05-31-part2.md` for the
> reasoning.

## Reading the table

- **Phase** — order we ship in. Lower = higher leverage.
- **Title** — what we're building.
- **Effort** — XS / S / M / L
- **Risk** — Low / Med / High
- **Depends on** — earlier phases that must already be done.

| Phase | Title | Effort | Risk | Depends on |
|-------|-------|--------|------|------------|
| **A** | Live field test (run + triage) | XS | Low | — |
| **B** | Skill folders migration (Anthropic spec) | M | Low | A |
| **C** | Memory Tree + auto-fetch + TokenJuice | L | Med | B |
| **B-EXEC** | Executive layer + Goal stack | M | Med | B, C |
| **C-PERSONAS** | Specialist sub-agent personas (Director + 6) | M | Low | B, C |
| **D** | Per-skill metrics + diagnostics | S | Low | B |
| **D-MONOLOGUE** | Inner monologue + personality engine | S | Low | B-EXEC, C-PERSONAS |
| **TRUST** | Trust ladder + dry-run mode | S | Low | B |
| **TALK** | Conversation-mode skills (reflect / brainstorm / plan) | S | Low | C-PERSONAS |
| **EARN-RESUME** | Resume builder + GitHub polish skills | S | Low | B, C, F |
| **E** | Self-improvement daemon (failure tags + remediation router + sleep consolidation) | M | Med | B, C, D |
| **F** | Native integrations top-11 (no phone) | M | Low | B, C |
| **G** | Multi-intent decomposition | M | Med | B |
| **H** | Vision routing (Qwen3-VL hot-swap) | M | Med | B |
| **I** | Multi-language voice (Hindi + Hinglish) | M | Low | — |
| **J** | Web UI / PWA front-end | M | Med | B |
| **PERCEIVE** | Continuous perception loop (opt-in) | S | Med | B-EXEC |
| **EARN-LINKEDIN** | LinkedIn enricher | S | High (ToS) | F, EARN-RESUME |
| **EARN-CONTENT** | Content studio bundle (YouTube + image gen) | M | Med | F, H |
| **EARN-FINANCE** | Manual finance import (no bank API) | XS | Low | C |
| **EARN-EARNINGS** | Earnings idea finder (research-persona-backed) | S | Low | C-PERSONAS |
| **EARN-BIZ** | Business operator skill folders (per-venture) | S | Low | C-PERSONAS, F |
| **L** | Email triage agent | M | Low | F |
| **M** | Calendar awareness | S | Low | F |
| **N** | Computer-use agent v2 (UI-aware click) | L | High | H |
| **O** | Auto-rollback on eval regression | S | Low | E |
| **P** | Daily briefing | XS | Low | F, M |
| **Q** | Continuous skill research | S | Low | E |
| **R** | Knowledge mining (PDF/docx → Memory Tree) | S | Low | C |
| **S** | Tab / browser power-user pack | S | Low | B |
| **T** | Webhook adapter | XS | Low | B |
| **U** | Mass-IO automation pack | S | Low | B |
| **V** | Long-term episodic recall | M | Med | C |
| **W** | Self-grounding clarifying questions | S | Low | B |
| **X** | Composio fallback (opt-in) | S | Med | F |
| **(deferred) K** | Phone agent v2 — moved to `backlog.md` | — | — | — |

---

## Phase A — Live field test (DONE 2026-05-31)

Already shipped. 33/3/3 of 39. Failures map to Phase B's verifier
contract. The 3 "Empty response from Ollama" warnings get a dedicated
mitigation in Phase E (heartbeat + restart).

---

## Phase B — Skill folders migration

**Why now.** Every other phase depends on this. Today skills are flat
`.py` files; the brain has no metadata for filtering, no place for
schemas / tests / verifiers, no per-skill metrics, no progressive
disclosure. The field-test failures (`screenshot`, `edit_yaml`,
`append_note`, `count_lines` hallucination, stale `git_status_aria`)
all trace to "skill body and brain narration aren't bound by a
contract."

**Ships.**
- `skills/<name>/SKILL.md` per Anthropic open spec. YAML frontmatter,
  body, optional `scripts/`, `schemas/`, `tests/`, `prompts/`.
- `core/skill_registry.py` walks `skills/` at boot, parses frontmatter,
  builds an in-memory registry. Re-walks on
  `importlib.invalidate_caches()`.
- Vector embeddings of every skill description into Qdrant
  (`aria_skills` collection). Intent routing queries top-3 by similarity.
- **Verifier contract:** every skill declares `verifies: [...]`.
  Output captured to `exec_history.jsonl` *before* the brain narrates.
  Brain quotes verbatim, no paraphrase-induced hallucination.
- All 39 existing skills migrated with minimum viable SKILL.md +
  verifier; body stays as existing `.py`.

**SKILL.md frontmatter shape:**

```yaml
name: email_triage
description: Sweep configured email accounts, classify, summarize, propose actions
priority: SERVICE              # VOICE | USER_INPUT | SERVICE | BATCH
inputs: ["account?", "since?"]
outputs: schemas/triage_result.json
verifies:
  - "exit_code == 0"
  - "output.matches('^Triaged \\d+ messages$')"
trust_tier: 2                  # 0..4 (see TRUST phase)
tos_risk: low                  # low | medium | high
metrics:
  p50_latency_ms: null
  success_rate: null
  last_5_failures: []
```

**DoD.** All 39 skills have a SKILL.md. `aria skills list` reads from
registry. Intent router uses vector search over descriptions. The 3
field-test timeouts pass on rerun. `count_lines` returns the real count.

---

## Phase C — Memory Tree + auto-fetch + TokenJuice

The OpenHuman-inspired core. Without it, ARIA is reactive. With it,
ARIA already has compressed context of every email thread, GitHub PR,
calendar event, and document the operator's touched in the last week.

**Ships.**
- `core/memory_tree.py` — Markdown vault under `~/aria/memory/tree/`
  with hierarchical structure (root / domain branches / leaves) +
  SQLite index.
- `core/token_juice.py` — wraps tool output before LLMLingua-2:
  HTML→MD, email-quote dedupe, URL shortening, JSON minify,
  multi-byte safe.
- `services/auto_fetch.py` — daemon, default 20-min schedule. Walks
  enabled integrations, fetches incremental delta, TokenJuice, writes
  leaves with metadata tags. Battery-aware, quiet hours respected.
- `core/context_builder.py` gains `memory_tree_section(query,
  max_tokens)` that walks root → branches → leaves picking
  `(similarity * recency_decay) / token_cost`. Replaces
  `kg_facts_section` as primary context source; KG facts stay for
  atomic facts.

**DoD.** After 24 h of auto-fetch, > 200 leaves and ~6 branch
summaries. "What did Pranay email me last Tuesday" works without
context paste. Token compression demonstrably halves bytes before
LLMLingua-2. Vault round-trips through Obsidian / vim.

---

## Phase B-EXEC — Executive layer + Goal stack

**Why now.** This is the piece that makes ARIA *alive*. Without it,
even with a great Memory Tree and skill folders, ARIA still waits for
prompts.

**Ships.**
- `core/executive.py` — second LLM-routed loop above the brain.
  Ticks every 60 s + on event signals. BATCH priority, never blocks
  user-facing turns. Picks 0..N atomic dispatches per tick.
- `core/goal_stack.py` — three-level SQLite-backed stack: standing
  (months), short-term (days/weeks), atomic (tasks). Each goal has
  parent, priority, confidence, `next_check_at`, `last_progress_at`,
  `success_metric`, `evidence_links` to Memory Tree leaves.
- `aria goals list / add / promote / archive` — CLI surface for the
  operator to inspect / edit / nudge the stack.
- Standing goal seeds in `identity.yaml` so the operator can declare
  intent: ship v12, grow GitHub, earn ₹X, stay healthy.

**DoD.** Executive runs as `systemd --user`. After 48 h, has dispatched
≥ 5 useful tasks unprompted (verified by operator review). Goal stack
shows realistic short-term goals descending from standing goals.

---

## Phase C-PERSONAS — Specialist sub-agent personas

Patterned on Google PHA + Anthropic sub-agent convention.

**Ships.**
- `core/personas/director.py` (default conversational front).
- `core/personas/career.py`, `finance.py`, `business.py`,
  `research.py`, `content.py`, `health.py`.
- Each persona is a SKILL.md folder under `skills/personas/<name>/`
  with own system prompt, retrieval slice (which tree branches it
  reads), and toolset (which integration skills it can call).
- Persona dispatch: the brain's intent classifier first picks a
  persona, then a tool. Personas can call each other ("Director, ask
  Research what last week's papers said about LangGraph 1.1").

**DoD.** Asking "draft me a LinkedIn About section" routes to Career.
Asking "should I pick this freelance gig?" routes to Finance + Career
in dialog. Director re-takes the mic to reply.

---

## Phase D — Per-skill metrics + diagnostics

Cheap once Phase B exists. `@track_skill_metrics` decorator. p50/p90,
success rate, last 5 failures. `aria skills metrics [--top N]`.
Telegram `/health` shows leaderboard. **DoD:** every skill decorated;
diagnostics shows the leaderboard.

---

## Phase D-MONOLOGUE — Inner monologue + personality engine

**Ships.**
- `core/inner_monologue.py` — every ~90 s while operator is online,
  asks brain at BATCH priority "anything to say right now?". Pydantic
  `InnerThought` schema. Confidence gate at 0.7.
- `core/personality.py` extension — Big Five OCEAN trait vector in
  `identity.yaml`, anti-drift check every N turns, Hindi/Hinglish
  tone preset. Trait vector influences tone, verbosity, initiative
  threshold.
- Channel routing: Telegram for proactive, voice if listener is open
  and operator is not in a meeting (calendar check), webui if the PWA
  has an active session.

**DoD.** ARIA volunteers a useful message at least once a day for a
week without being prompted. No spam. Operator describes the voice as
"sounds like Mangesh's friend would talk", not customer-service.

---

## Phase TRUST — Trust ladder + dry-run mode

**Ships.**
- `core/trust_ladder.py` — five tiers (read / reversible / outbound
  non-destructive / outbound destructive / first-time-tool). Tier ≥ 2
  dry-runs first, asks for confirmation, then runs. Tier 3 always
  asks. After N successful identical confirmations, auto-promote one
  tier lower.
- Audit log + **undo manifest** for every tier ≥ 2 action.
- `aria trust list / promote / demote / audit` CLI.

**DoD.** Sending a real email goes through dry-run + confirm the first
time, after which "send a self-test" auto-runs. Deleting a file always
asks. Audit log readable.

---

## Phase TALK — Conversation-mode skills

**Ships.**
- `skills/reflect_with_me/SKILL.md` — guided weekly reflection driven
  by recent Memory Tree branches.
- `skills/brainstorm_with_me/SKILL.md` — divergent thinking with
  Research persona backing.
- `skills/plan_my_future/SKILL.md` — long-form future planning,
  outputs goal stack updates.

**DoD.** Operator runs each at least once and rates as "actually
useful, not generic". Each session writes a leaf in
`memory/tree/sessions/<date>_<mode>.md`.

---

## Phase EARN-RESUME — Resume + GitHub polish

**Ships.**
- `skills/resume_builder/SKILL.md` — pulls KG facts, Memory Tree
  leaves, GitHub commits, draft sections. Pandoc → DOCX/PDF. ATS-aware.
- `skills/github_polish/SKILL.md` — ranks repos by neglect/signal,
  drafts README improvements, organizes pinned repos, drafts release
  notes, suggests OSS contribution opportunities matching profile.

**DoD.** Operator generates a resume.docx that's actually shippable.
GitHub polish suggests ≥ 3 concrete improvements per repo.

---

## Phase E — Self-improvement daemon

`services/self_improvement_daemon.py` runs nightly. Tags every
`exec_history.jsonl` row by failure mode (`prompt_bug`, `skill_bug`,
`tool_missing`, `verifier_blocked`, `runtime_error`,
`ambiguous_input`). Dispatches to:
- `prompt_bug` → GEPA
- `skill_bug` → Genesis (rewrites the skill body)
- `tool_missing` → skill-discovery proposes install candidate
- `verifier_blocked` → review/loosen the verifier rule
- `runtime_error` → log + alert
- `ambiguous_input` → triggers Phase W self-grounding

**Plus sleep-time consolidation:** at ~02:30 local, walks new leaves,
deduplicates, resolves contradictions, surfaces patterns as
short-term goals. Anthropic Dreams + Letta sleeptime + NREM/REM
neuroscience pattern.

**Plus runner-stall mitigation:** scheduler heartbeat every 30 s; N
consecutive empty Ollama replies → kill + relaunch. Closes the
field-test "Empty response from Ollama" warnings.

**DoD.** Daemon installed as `systemd --user`. Promotes ≥ 1 fix per
week from real signal. The 3 field-test runner-stall warnings stop
reproducing. Sleep consolidation produces useful new short-term
goals after one night.

---

## Phase F — Native integrations top-11 (no phone)

The auto-fetch's data sources, made first-class.

**Ships.** `core/integrations/` package with one Pydantic-typed client
per service:
1. Gmail / Google Workspace (already partial)
2. GitHub (4 accounts per `identity.yaml`)
3. Google Calendar
4. Google Drive
5. Notion
6. Telegram (already done)
7. Slack
8. LinkedIn (read-only at first; ToS risk: high — gated by tier-3)
9. YouTube
10. Twitter/X
11. Optional: Stripe / Linear / Jira (operator picks)

Each is a Skill folder under `skills/integrations/<name>/` with native
SKILL.md, schemas, verifier, ToS-risk tag.

**Phone removed** from this phase per operator instruction. Reactivate
via the deferred Phase K when ready.

**DoD.** 11 integrations live. Each has at least one read tool and one
write tool. Auto-fetch produces tree leaves for each.

---

## Phase G — Multi-intent decomposition

`core/multi_intent.py` — LLM call with Pydantic `IntentList` schema.
DAG with dependencies. Brain runs in topological order, per-intent
verification.

**DoD.** "Open Brave, search benchmarks, screenshot top result, email
to me" runs as 4 sequential intents from one prompt with no rewording.

---

## Phase H — Vision routing (Qwen3-VL hot-swap)

`core/vision_routing.py` — image-in-message classification + hint to
system prompt. Scheduler hot-swap: aria-qwen out, qwen3-vl:4b-instruct
in, run, swap back. 25 s budget. Fallback to easyocr + text routing.

**DoD.** Paste a Python error screenshot to Telegram → ARIA reads the
error and proposes a fix. VRAM stays in budget.

---

## Phase I — Multi-language voice

`voice/lang_id.py` (fastText 176-lang). `voice/indic_parler_speaker.py`
(ONNX, lazy-loaded). `voice/transcriber.py` swap to whisper-large-v3-
turbo INT8. `voice/listener.py` dispatcher: en → Supertonic, hi/mr/ta
→ IndicParler. Config: `voice.languages: [en, hi]`.

**DoD.** "हाय आरिया, मेरा कैलेंडर खोलो" works hands-free. Code-switch
("ARIA, गिटहब का status दिखाओ") works.

---

## Phase J — Web UI / PWA front-end

`services/webui.py` — thin custom FastAPI shell at
`http://gamerx.local:8420`. Streams replies. Static frontend: HTML +
JS + Service Worker for PWA. ~400 LOC total.

**DoD.** Open URL on phone browser. Send prompt. Same reply as
Telegram.

---

## Phase PERCEIVE — Continuous perception loop (opt-in)

`services/perception_loop.py` — every 60-90 s: screenshot (grim),
active window title, mood proxy from recent text, calendar lookahead,
network state. Local only. Lives in `memory/tree/state/recent.md`,
rolls into branch summaries during sleep consolidation. Off by default;
opt-in via `identity.yaml`.

**DoD.** When enabled, the Executive layer's tick reflects what the
operator was actually doing. Inner monologue's first useful unprompted
message references screen context.

---

## Phase EARN-LINKEDIN — LinkedIn enricher

`skills/linkedin_enrich/SKILL.md` — drafts/schedules/posts content;
refreshes About; suggests connections. **ToS risk: high.** Tier-3
trust on every action — operator confirms each post. Uses the
signed-in browser session via Phase H+CDP, never headless scraping.
Rate-limited to natural human cadences.

**DoD.** Operator approves and ships ≥ 1 post drafted by ARIA. About
section refresh approved.

---

## Phase EARN-CONTENT — Content studio bundle

`skills/content_studio/SKILL.md`:
- Script outliner.
- Video brief generator.
- Thumbnail prompt generator.
- SEO description writer (tags, chapters, keywords).
- Schedule manager (YouTube API).
- Local image gen via Flux/SDXL hot-swap (60 s budget tracked alongside
  Phase H vision swap).

**DoD.** End-to-end: video file → ARIA produces script summary, brief,
thumbnail, SEO desc, scheduled upload (private). Operator publishes
manually.

---

## Phase EARN-FINANCE — Manual finance import

`skills/finance_import/SKILL.md`. Operator drops CSV/PDF in
`vault/finance/inbox/`. Skill parses, categorizes via structured-output,
files into Memory Tree under `domains/finance/<account>/<month>.md`.
Reversible. **No bank API integration in v12.0.**

**DoD.** Drop one statement, get one categorized leaf, summary in
Telegram. "What was my biggest spend in May?" answers correctly.

---

## Phase EARN-EARNINGS — Earnings idea finder

`skills/earnings_finder/SKILL.md` — Research persona scans freelance
markets (Upwork, Freelancer, Toptal, Indian Hire-platforms), matches
to operator's skill profile, scores by feasibility × upside × time-to-
revenue. Weekly top-3 surfaced via Director.

**DoD.** First weekly digest produced. Operator finds ≥ 1 lead worth
pursuing.

---

## Phase EARN-BIZ — Business operator skill folders

Per-venture `skills/business_ops/<name>/`. Operator drops
`business.yaml` with goals + KPIs + integrations. ARIA tracks weekly
progress, drafts updates, schedules outreach.

**DoD.** First venture wired. Weekly status report produced.

---

## Phase L — Email triage agent

`skills/email_triage/SKILL.md` — sweeps all 11 mail accounts,
classifies via structured-output (important / routine / transactional
/ spam / ignore). Per-category summary + proposed batch actions. Cron
nightly. Telegram `/triage`.

**DoD.** Sweep < 60 s. Per-category summary. One-keystroke batch
approval.

---

## Phase M — Calendar awareness

`skills/calendar/SKILL.md`. Read+write Google Calendar via Phase F.
Conflict detection. Today's events flow into Memory Tree as
`domains/personal/calendar/today.md`.

**DoD.** "What's on tomorrow" works. "Add a meeting with Pranay at 4
Friday" creates the event.

---

## Phase N — Computer-use agent v2

`skills/computer_use/SKILL.md` using Phase H VLM. Click loop:
screenshot → VLM coords → ydotool → verify. Tier-3 confirm on
destructive actions.

**DoD.** "Open Discord and message <X> 'running late'" works.

---

## Phase O — Auto-rollback on eval regression

After every prompt promotion, monitor next 50 prompts of that intent
against ground truth. > 10 % regression triggers auto-rollback.
Telegram alert.

**DoD.** Plant a known-bad prompt. Watch the system roll it back.

---

## Phase P — Daily briefing

`services/daily_briefing.py` runs at configurable time (default 8 AM).
60-second TTS brief: weather, calendar, unread email count, open PRs,
system stats, top items from Memory Tree. Lang per
`config.voice.greeting_lang`.

**DoD.** Wake up. Hear it. Useful.

---

## Phase Q — Continuous skill research

`services/skill_discovery.py` daily. Top-5 changes → ARIA proposes
installs through Genesis. Telegram `/install <name>` or auto-install if
`tos_risk: low` and `safety_score > 0.9`.

**DoD.** Average ≥ 1 newly installed skill / week.

---

## Phase R — Knowledge mining (PDF/docx → Memory Tree)

`skills/ingest_document/SKILL.md` — PDF/docx/md/pptx/epub. LLM-driven
(entity, relation, object) triples → KG; long-form summary → Memory
Tree leaf under `domains/<inferred>/`.

**DoD.** Ingest 30-page PDF. Ask next day. Coherent answer.

---

## Phase S — Tab / browser power-user pack

`skills/tab_manager/SKILL.md` via CDP-attached browser:
- Kill tabs older than N days.
- Save article in tab to reading queue.
- Browser-history search ("URL about <topic> last Tuesday").
- Bookmark dedupe + reorganization.

---

## Phase T — Webhook adapter

`services/webhook_listener.py` — FastAPI at `/webhook/<channel>`.
Auth via shared secret. Synthetic user message with channel-tagged
source. Default channels: `tasker`, `github`, `manual`.

---

## Phase U — Mass-IO automation pack

`skills/batch_ops/SKILL.md`:
- Bulk rename via regex/template.
- Batch transcode (ffmpeg + AMD VAAPI).
- Photo culling (duplicate / low-quality / face).

---

## Phase V — Long-term episodic recall

`core/episodic_memory.py` — Mem0/Qdrant chunks of past sessions.
Per turn, retrieve top-3 episodes most similar to current message.
Inject as `[PAST DISCUSSIONS]` block.

---

## Phase W — Self-grounding clarifying questions

`core/self_grounding.py` — before tier-3 actions, run a confidence
check via structured output. < 0.7 → ask one yes/no clarifying
question via the existing `[ASK]` mechanism.

---

## Phase X — Composio fallback (opt-in)

`core/integrations/composio_bridge.py` — wraps Composio's open Python
SDK behind same typed-integration contract as Phase F. Off by default.
Opt in per-service via config. Treated as cloud — BATCH priority,
ToS risk surfaced.

**DoD.** One opt-in service (e.g. Linear) works end-to-end as a typed
integration without us writing a native client.

---

## Sequencing notes

- **Foundation track (must ship first):** A → B → C → B-EXEC →
  C-PERSONAS → D → D-MONOLOGUE → TRUST. After this, ARIA already
  feels alive. **This is the v12.0 target.**
  ✅ **All foundation phases shipped 2026-05-31.** v12.0 milestone
  closed by **`aria-v12-finish` spec** which landed:
    * Persona dispatch payload (deferred Phase B-EXEC Task 10) — wired
      via `core/persona_state.py` singleton consumed by
      `core/context_builder.build_prompt`.
    * 5 specialist personas (Finance, Business, Research, Content,
      Health) — joining Director + Career to make 7.
    * `reflect_with_me` (TALK) — first conversation-mode skill,
      grounded in Memory Tree leaves.
    * `resume_builder` (EARN) — RenderCV-backed ATS-compliant PDF
      generation from `identity.yaml`.
  280 / 280 tests passing.
- **Conversation track:** TALK + EARN-RESUME ride alongside. Both are
  cheap once foundations exist.
- **Productivity track:** F → L → M → P. Integrations make the
  Director persona useful.
  ✅ **Phase F shipped 2026-05-31** (Gmail + GitHub adapters; Calendar /
  Drive deferred — need separate OAuth scope).
- **Perception/action track:** H → PERCEIVE → N. Vision brings the
  Director's awareness to the screen.
- **Earning track:** EARN-LINKEDIN, EARN-CONTENT, EARN-EARNINGS,
  EARN-BIZ, EARN-FINANCE — pick based on operator's week.
- **Improvement loop:** E (with sleep) + O + Q tighten the
  self-improvement spiral.
  ✅ **Phase E shipped 2026-05-31** (failure-tag clustering daemon with
  six-lane routing + auto-rollback gated at ≥10pp drop / ≥20
  invocations / 7-day window). Sleep consolidation still deferred.
- **Voice / web UI:** I + J are independent; ship anytime after B.
- **Long tail:** R, S, U, V, W, X.
- **Phone (Phase K):** **deferred to backlog.** Reactivation path in
  `research-2026-05-31-part2.md` § 3.
