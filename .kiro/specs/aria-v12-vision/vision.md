# ARIA v12 — Vision

> "A persistent intelligence that knows you, sees what you see, and acts
> on your behalf — with its own goals, its own initiative, and a warm,
> direct way of talking. Local-first, on hardware most people own, no
> cloud subscription required."

This is the long-arc vision for ARIA. It's not a sprint plan; it's the
direction we're aiming. Every sub-spec under `.kiro/specs/aria-v12-*/`
should trace back to one of the pillars below.

> **Companion docs:**
> [`research-2026-05-31.md`](./research-2026-05-31.md) — landscape scan,
> OpenHuman vs current-core decision, Memory Tree / TokenJuice / auto-fetch
> design.
> [`research-2026-05-31-part2.md`](./research-2026-05-31-part2.md) —
> autonomy / human-presence / persona / executive-layer research and the
> phone deferral decision.
> [`roadmap.md`](./roadmap.md) — ordered phases.
> [`backlog.md`](./backlog.md) — long tail and deferred items.

## Where we are

After the v11.x stabilization run (May 2026):

- **One brain** (`core/aria_brain.py`) on top of `aria-qwen:latest`
  (qwen3.5:4b custom Modelfile) on Ollama, ROCm, RX 6600 8 GB.
- **One queue** — every LLM call funnels through `core/scheduler.py`
  (`Semaphore(1)`).
- **One verification engine** — process / file / service checks +
  circuit breaker. Every claim grounded.
- **One structured-output spine** — Pydantic + instructor for every
  schema-bearing LLM call.
- **39 skills** plus a 7-tool MCP server.
- **Memory** — SQLite KG, Mem0/Qdrant vectors, `exec_history.jsonl`,
  versioned prompts, LLMLingua-2 compression.
- **Self-improvement scaffolding** — DSPy tuner, GEPA, eval harness,
  skill discovery, prompt rollback. Already wired, starved of real exec
  signal until v11.1.
- **39-prompt field test** — 33 pass / 3 warn / 3 fail. Failures shape
  v12's foundation phases.

## The shift v12 makes

> Most agents are reactive: prompt → plan → execute → wait. v12 makes
> ARIA **persistent**: it observes, thinks, remembers, and acts on its
> own goals continuously, with the operator in the loop, not driving
> every step.

That's six pillars: **Knowing → Seeing → Thinking → Acting →
Improving → Presenting**. The new pillar is **Thinking** — the
executive layer, goal stack, inner monologue, sleep consolidation,
specialist personas. Without it, ARIA is a smarter task bot. With it,
ARIA is a presence.

## Pillar 1 — Knowing ("ARIA knows me before I prompt")

- **Memory Tree** (`core/memory_tree.py`) — Obsidian-style Markdown vault
  with progressive zoom: ~200-word root, ~1k-word branches by domain,
  full ~3k-token chunks at the leaves. The brain reads at the level of
  zoom that fits the question. Inspired by OpenHuman's Memory Tree
  design, reimplemented in Python natively (not forked).
- **Auto-fetch loop** (`services/auto_fetch.py`) — every 20 min, walk
  every connected source (12 mail accounts, 4 GitHub accounts,
  calendar, drive, notion, github, telegram) and fold fresh data into
  the tree.
- **TokenJuice-style compression** (`core/token_juice.py`) — runs
  before LLMLingua-2: HTML→Markdown, email-quote dedupe, URL
  shortening, multi-byte-safe (preserves devanagari, emoji).
- **KG stays as the atomic-fact source of truth.** Tree holds the
  compressed narrative.
- **Episodic recall** — Mem0/Qdrant chunks of past sessions retrieved
  by similarity to the current message.
- **Sleep-time consolidation** — every night ~02:30 local, a daemon
  walks the day's leaves, deduplicates, resolves contradictions,
  surfaces patterns the agent never explicitly stored, and pushes
  observations as new short-term goals into the goal stack.

## Pillar 2 — Seeing ("ARIA looks at what I'm looking at")

- **Vision-aware routing** — when an image is in the message, classify
  what's in it and add a hint to the system prompt. Lightweight VLM
  (Qwen3-VL-4B Instruct, ~5-6 GB Q4_K_M) hot-swapped in for the turn,
  qwen3.5:4b restored after. 25 s budget for the swap.
- **Computer-use grounding** — when ARIA needs to click on the desktop,
  feed the screenshot to the same VLM, get coordinates, click, verify.
  Patterned on UI-TARS / Anthropic's computer-use loop.
- **Continuous perception** (`services/perception_loop.py`, opt-in) —
  optional 60-90 s loop: screenshot, active window title, mood proxy
  from recent text the operator produced, calendar lookahead. Signals
  feed the Executive layer's tick context. **Local only**, never sent
  to cloud. Off by default, gated by `identity.yaml`.

## Pillar 3 — Thinking ("ARIA has its own goals, opinions, and timing")

This is the new pillar. The piece that turns ARIA from task-runner
into presence.

- **Executive layer** (`core/executive.py`) — a second LLM-routed loop
  above the brain. The brain is the **operator** for a single turn;
  the Executive is the **CEO** that decides what to work on, when to
  interrupt, how to prioritize. Runs at BATCH priority, never blocks
  user-facing turns.
- **Goal stack** (`core/goal_stack.py`) — three levels stored in
  SQLite:
  - **Standing goals** (months): "ship v12 by Aug", "grow GitHub
    presence", "earn ₹X/month side income", "stay healthy".
  - **Short-term goals** (days/weeks): auto-derived from standing
    goals + observed signals.
  - **Atomic tasks** (minutes/hours): concrete dispatches. These are
    what the brain sees today, but now they descend from a goal, not
    from a user prompt.
- **Specialist sub-agent personas** (`core/personas/`) — not separate
  processes, separate system prompts + retrieval slices + toolsets:
  - **Director** — the operator's friendly, conversational front.
  - **Career & Reputation** — LinkedIn, GitHub, resume/CV, public
    writing.
  - **Finance & Earnings** — manual finance import, spend tracking,
    earning idea generation, invoice tracking.
  - **Operator (business)** — per-venture business workflow.
  - **Research & Learning** — continuous research / paper distillation
    / awesome-* mining.
  - **Content Studio** — YouTube/X/blog drafting, thumbnails, scheduling.
  - **Health & Habits** — sleep / activity / mood / nudges.
  Personas argue with each other when their domains overlap; the
  Director synthesizes a single voice to the operator.
- **Inner monologue** (`core/inner_monologue.py`) — a small loop every
  ~90 s while the operator is online. Asks the brain: "Anything you'd
  want to say to Mangesh right now?" Schema-validated output: yes/no,
  urgency, channel, confidence. If `has_thought` and `confidence > 0.7`
  and channel is open, the Director sends. Otherwise queue as a
  short-term goal. **This is what makes ARIA speak first, but only when
  it has a real reason.**
- **Personality engine** (`core/personality.py`) — Big Five OCEAN
  trait vector + tone-routing layer. Operator-set defaults: high
  Openness, high Conscientiousness, mid-low Extraversion, high
  Agreeableness, low Neuroticism. Anti-drift check every N turns.
  Hindi/Hinglish tone preset.
- **Conversation modes** (`skills/reflect_with_me/`,
  `skills/brainstorm_with_me/`, `skills/plan_my_future/`) — explicit
  modes for guided dialogue. Reflection on recent Memory Tree branches.
  Divergent brainstorming with research-persona backing. Long-form
  future-planning sessions that update the goal stack.

## Pillar 4 — Acting ("ARIA does whatever I'd do, with full access")

The operator's aggressive-control mandate. Typed integrations into the
operator's whole stack, acted on with verification, audit, and a
trust ladder — but no artificial limits on what ARIA *could* do.

- **Skill folders** (Anthropic spec) — every capability becomes
  `skills/<name>/SKILL.md` with frontmatter, scripts, schemas, tests,
  a verifier contract. Progressive disclosure to the brain. ~40
  existing skills migrate; new ones are born this way.
- **Native integrations top-12** (`core/integrations/`) — Pydantic-typed
  clients for: Gmail, GitHub (4 accounts), Calendar, Drive, Notion,
  Telegram, Slack, LinkedIn (read-only first, write gated by tier-3
  trust), YouTube, Twitter/X, optional Stripe / Linear. Each is a
  Skill folder under `skills/integrations/<name>/`, with a `tos_risk`
  tag. Composio is an opt-in fallback for the long tail.
- **Specialist-skill packs** — these are what the operator described
  as "what I actually need ARIA to do":
  - `skills/resume_builder/` — assembles CV/resume from KG facts +
    Memory Tree + GitHub/LinkedIn integrations. ATS-aware. Pandoc to
    DOCX/PDF. Refreshes weekly.
  - `skills/linkedin_enrich/` — drafts/schedules/posts content;
    refreshes About; suggests connections. ToS risk: high; tier-3
    confirmation per post.
  - `skills/github_polish/` — ranks repos by neglect / signal,
    drafts README improvements, organizes pinned repos, drafts
    release notes, suggests OSS opportunities matching skill profile.
  - `skills/earnings_finder/` — research-persona-backed scan of
    freelance markets, niche tools, gigs that match the operator's
    skill profile. Weekly top-3 with feasibility × upside × time-to-
    revenue scoring.
  - `skills/content_studio/` — script outline, video brief, thumbnail
    prompt, SEO description, schedule. Wraps YouTube + local image
    gen (Flux/SDXL hot-swap on demand, ~60 s budget).
  - `skills/business_ops/<name>/` — per-venture skill folder. Operator
    drops `business.yaml` with goals/metrics; ARIA tracks, drafts,
    schedules outreach.
  - `skills/finance_import/` — for v12.0, **manual import**. Operator
    drops CSV/PDF in `vault/finance/inbox/`; skill parses,
    categorizes, files into Memory Tree. Direct bank API integration
    is deferred (cloud / managed-cloud risk).
- **Multi-intent decomposition** — compound prompts parsed into a DAG
  of atomic intents executed in dependency order, each step verified.
- **GUI agent** (`skills/computer_use/`) — VLM-grounded click loop on
  Wayland (ydotool / grim / slurp). Mandatory operator confirmation
  for any action with `verifies: ["destructive"]`.
- **Trust ladder** (`core/trust_ladder.py`) — five tiers from read-only
  to "first time invoking a tool". Tier ≥ 2 dry-runs first, asks for
  confirmation, then runs. Tier 3 always asks. After N successful
  identical confirmations, the trust ladder auto-promotes the shape
  one tier lower; operator can review via `aria trust list`.

## Pillar 5 — Improving ("ARIA gets better while I sleep")

Existing scaffolding wired into a daemon that draws from real signal
and has more remediation paths than just prompt tweaks.

- **Failure is curriculum** — every `exec_history.jsonl` row tagged
  with one of `prompt_bug`, `skill_bug`, `tool_missing`,
  `verifier_blocked`, `runtime_error`, `ambiguous_input`. The
  improvement daemon dispatches each tag to the right remediator:
  GEPA → prompt mutation; Genesis → new skill; skill-discovery → new
  tool research; structured-output schema fix; self-grounding →
  clarifying-question loop.
- **Per-skill metrics** — `@track_skill_metrics` decorator on every
  Skill's entry point. p50/p90 latency, success rate, last 5 failure
  modes. `aria skills metrics` leaderboard.
- **Auto-rollback** — every promoted prompt monitored for the next 50
  turns of its intent; > 10% regression triggers `aria rollback <name>`
  automatically.
- **Continuous web research** — `services/skill_discovery.py` runs
  daily, mines awesome-* registries, proposes top-5 new skills. Operator
  approves via `/install <name>` or auto-installs if `tos_risk: low`
  and `safety_score > 0.9`.
- **ALAS-style learning loop** (post-v12.0) — when a domain is weak
  (eval scores low), generate a curriculum, retrieve up-to-date docs
  from the web, distill into Q&A fixtures, retune prompts via DSPy.
  We don't fine-tune the brain; we fine-tune *prompts* against fresh
  domain data.
- **Spaced-repetition recall coach** (`skills/recall_coach/`) — when
  the operator drops a "remember this" or talks about a plan, ARIA
  files it with a schedule (1d, 3d, 7d, 21d, 60d). On each interval,
  the Director brings it up naturally. Ebbinghaus + retrieval practice.

## Pillar 6 — Presenting ("ARIA shows up wherever I am, in my language")

- **Multi-language voice** — Supertonic-3 stays as English default.
  IndicParler-TTS (CPU, ONNX, Apache-style, 21 Indic languages) added
  for Hindi/Hinglish, lazy-loaded. STT moves to whisper-large-v3-turbo
  INT8 (CPU). Lightweight fastText lang-id picks the path per turn.
- **Web UI / PWA** — thin custom FastAPI shell at
  `http://gamerx.local:8420`. Calls `ARIABrain.process()` directly.
  Streams replies. Works in the phone's browser via Tailscale.
- **MCP everywhere** — already done. Keep adding tools to the MCP
  surface so external clients (Claude Desktop, Cursor, Aider) drive
  ARIA's full skill set.
- **Webhook adapter** — receive arbitrary HTTP triggers (GitHub
  webhooks, IFTTT, etc.) → synthetic user message → Brain.
- **Daily briefing** — at a configurable time (default 8 AM), ARIA
  speaks a 60-second summary: weather, calendar, unread email count,
  open PRs, system stats, top items from Memory Tree.
- **Mascot** (post-v12.0, optional) — a small face / waveform avatar
  in the PWA that lip-syncs to TTS and reacts to events. Doesn't
  block shipping the rest.
- **Phone integration** — explicitly **deferred**. The operator
  doesn't want to invest the manual setup right now. Telegram + PWA
  via Tailscale cover the mobile surface for v12.0. The phone-skill
  primitives stay in the codebase; the agentic composition layer
  (Phase K) moves to backlog. Reactivation path documented in
  `research-2026-05-31-part2.md` § 3.

## The five things that make ARIA feel human

Locked as design constraints:

1. **Speaks first, but only when worth saying.** Inner-monologue
   confidence gate at 0.7. No notification spam.
2. **Stable, warm, direct personality.** OCEAN trait vector,
   anti-drift checks. No customer-service voice. Code-switches Hindi
   when the operator does.
3. **Knows the operator's life shape, not just facts.** Memory Tree
   summaries at the right zoom; surfaces "you've been working on X
   for 3 weeks" not just "X exists".
4. **Has its own goals derived from the operator's goals.** Never
   sits idle. Executive layer always has at least one short-term goal
   active.
5. **Follows up.** Spaced-repetition recall. If the operator said "I'll
   think about it" 3 days ago, ARIA brings it up.

## Non-goals (so we don't drift)

- **No second LLM concurrently in VRAM.** 8 GB. Single-model rule.
  Vision and image-gen are hot-swap, helpers are CPU.
- **No paid cloud service in the hot path.** Cloud APIs are
  BATCH-priority and require explicit `allow_cloud=true`.
- **No wholesale `core/` rewrites.** Every change is additive or behind
  a flag. The v11.1 stabilization is the floor.
- **No skipping verification, no skipping the scheduler, no skipping
  the trust ladder.** If an LLM call doesn't go through
  `core/scheduler.py`, it's a bug. If a tier ≥ 2 action skips dry-run
  + confirm, it's a bug.
- **No swallowing OpenHuman whole.** We study its public design,
  reimplement the four ideas worth stealing (Memory Tree, TokenJuice,
  auto-fetch, integrations layer) in Python natively. Not forking
  Rust + Tauri code.
- **No phone agentic layer in v12.0.** Deferred per operator
  instruction. Primitives stay; composition layer is parked in backlog.
- **No artificial scope limits on what ARIA can act on.** Bank,
  social, business — all in scope. ToS risk surfaced per skill so the
  operator picks the level. Aggressive autonomy with aggressive
  guardrails (the trust ladder).

## Success looks like

By the end of v12:

- "Hey ARIA" → coherent reply in **< 2 s for chat, < 5 s for action**.
- Multi-step task across email + calendar + browser completes from a
  single prompt with no rewording.
- Every skill has a metric. Every prompt has a version history. Every
  regression auto-rolls-back.
- Memory Tree holds the operator's last 6 months of work life
  (compressed) without manual context paste.
- The Executive layer has been the first to mention something useful
  to the operator at least once a day for a week.
- The Director persona has run a `reflect_with_me` session that the
  operator describes as "actually useful, not generic".
- The resume / GitHub / LinkedIn skills have produced at least one
  artifact the operator has shipped.
- The MCP surface drives ARIA from Claude Desktop indistinguishably.
- Voice works hands-free for an hour in Hindi or English without the
  operator touching the keyboard.
- Self-improvement daemon promotes ≥ 1 prompt or skill per week from
  real failure signal.
- 39-prompt field test reruns at **38/39 pass** or better, median
  latency < 10 s.

## Versioning philosophy

- **v11.x** — stabilization (where we are).
- **v12.0** — Phase B (skill folders) + Phase C (Memory Tree) + B-EXEC
  (Executive layer + Goal stack) + C-PERSONAS (Director + 2-3
  specialists) + D-MONOLOGUE (inner monologue + personality) + TRUST
  (trust ladder) + one TALK skill (`reflect_with_me`) + one EARN
  skill (`resume_builder`). The smallest set that makes ARIA feel
  *alive* the first time it's opened after upgrade.
- **v12.x** — each minor = one phase from the roadmap. Integrations
  pack, vision routing, web UI, computer-use, full EARN bundle, etc.
- **v13** — post-v12 retrospective. Candidates: ARIA mesh, embodiment,
  on-device fine-tuning, reactivated phone integration, second-brain
  for an external user beyond Mangesh.
