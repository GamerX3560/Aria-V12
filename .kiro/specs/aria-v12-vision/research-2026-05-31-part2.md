# ARIA v12 — Research synthesis Part 2 (2026-05-31)

> **Companion to `research-2026-05-31.md`**. Operator asked specifically for
> deeper coverage of: human-like talking, autonomous decision-making (vs
> task-driven), self-initiated goals, sub-agents that act like real
> specialists (career coach, financial advisor, business strategist),
> human-like personality consistency, and the patterns that make an agent
> feel like it's *living a life with you* rather than waiting in a
> command queue.
>
> Also captures the **phone-deferred placeholder** decision and the new
> evidence that pushes a few v12 phases up the priority stack.

---

## 1. The conceptual shift: from task agent to **persistent intelligence**

Almost every open-source agent today is **reactive**: prompt → plan →
execute → wait. That's why operators describe them as "stupid" — they
have no skin in the game between prompts. The 2026 wave (Anthropic Dreams,
General Intelligence Cofounder, Letta stateful agents, OpenAI Chronicle,
Anthropic Claude bedtime memory) is moving toward something different:

> An agent that has its own continuous loop — observing, thinking,
> remembering, planning — *with* the user, not *for* the user.

The pattern that recurs across the literature has six pieces:

1. **Continuous perception loop.** Background fetch + screen-context +
   notification stream feeding the agent every few minutes whether or not
   the user is talking. Auto-fetch (already in v12 plan) is one piece;
   ambient screen capture + activity log is the other (we have the
   `screen_perception.py` skeleton).
2. **Sleep-time consolidation.** Periodically, when the user is idle or
   asleep, a background loop walks recent memory, deduplicates,
   resolves contradictions, surfaces patterns the agent never explicitly
   stored. Anthropic ships this as "Dreams"; Letta calls it "sleeptime
   agents"; the academic frame is sleep-consolidated memory (NREM/REM
   phases, value-based forgetting). [Letta sleeptime guide](https://forum.letta.com/t/sleeptime-agents-for-memory-consolidation-best-practices-guide/154), [Sleep-Consolidated Memory paper](https://arxiv.org/html/2604.20943) — content rephrased for compliance.
3. **Inner monologue (covert thinking).** Between prompts, the agent
   maintains a continuous, hidden train of thoughts that runs in parallel
   to the overt conversation. It uses that to decide *when to speak
   first*. [Proactive Conversational Agents with Inner Thoughts](https://arxiv.org/html/2501.00383v2) — content rephrased for compliance.
4. **Goal stack with motivation hierarchy.** Not a flat task list — a
   tree where a few **standing goals** ("grow Mangesh's GitHub
   reputation", "find next revenue source", "keep him healthy") generate
   short-term objectives that generate atomic tasks. The agent picks
   what to work on by need / urgency / cost, not by user prompt. ALAS
   (curriculum generation), HERAKLES (hierarchical autotelic agent),
   and MUSE-Autoskill all converge on this shape.
5. **Specialist sub-agent personas with shared memory.** The "executive"
   persona delegates to specialists (career coach, financial advisor,
   research analyst, content strategist, code reviewer) who share the
   same Memory Tree but argue with each other. Google's Personal Health
   Agent uses this exact split (data scientist + domain expert + health
   coach). [Anatomy of a Personal Health Agent](https://research.google/blog/the-anatomy-of-a-personal-health-agent/) — content rephrased for compliance.
6. **Human-like initiative: "knock before you act."** When the agent
   has an opinion, suggestion, or reminder, it shouldn't just dump it —
   it picks the right channel and the right moment based on the user's
   state. ProactiveEval and the *user-oriented proactivity* line of
   research formalize this.

This is the v12 north star, refined: not "39 skills + a brain" but
"a persistent intelligence with an executive layer, specialist sub-agents,
sleep cycles, and an inner monologue, all running on top of the
verified-action substrate ARIA already has."

---

## 2. Architectural primitives we're adding

Each of these maps to a concrete v12 phase. New phases inserted into
`roadmap.md` after this research.

### 2.1 The Executive layer (`core/executive.py`)

A second LLM-routed loop above the existing `aria_brain.py`. The brain
is the **operator** (handles a single turn, dispatches to a skill,
narrates). The Executive is the **CEO** (decides what to work on, when
to interrupt, how to prioritize the goal stack). Architecture:

```
                        Executive (every 60s tick + on event)
                           ↓ picks
                Goal stack (standing + short-term)
                           ↓ generates
                Plan (atomic intents, dependencies)
                           ↓ feeds
                Brain → Skills → Verifier → exec_history
                           ↑ feeds back
                  Sleep-time consolidation
```

**Inputs to the Executive's tick:**
- Memory Tree root summary (what's the operator's life shape right now)
- Goal stack with priorities, last-touched timestamps, success/failure
  rates
- Event signals: new email arrived, calendar slot freed, GitHub PR
  notification, mood change detected, stuck task in another agent
- Operator's predicted state: working / idle / asleep / driving /
  in-meeting (from screen-context + calendar + ambient sound)

**Outputs:**
- 0..N atomic task dispatches to the brain
- 0..1 proactive message to the operator (if confidence > threshold)
- Updates to the goal stack (promote / demote / mark done)

The Executive runs at BATCH priority, never blocks a user-facing turn,
and always defers to in-flight VOICE/USER_INPUT calls.

### 2.2 Goal stack (`core/goal_stack.py`)

Three levels of goals, all stored in SQLite alongside the prompt
versions:

- **Standing goals** — durable, set by the operator: "ship v12 by Aug",
  "grow GitHub presence", "earn ₹X/month side income", "stay healthy",
  "learn LangGraph well enough to teach". Default decay is slow (months).
- **Short-term goals** — auto-generated by the Executive from standing
  goals + observed signals: "draft a LinkedIn About section by Friday",
  "review tomorrow's calendar tonight", "fix the email_agent argv bug
  before v12.0".
- **Atomic tasks** — concrete dispatches: "open browser, navigate to
  github.com/<repo>, edit README, commit". These are what the brain
  sees today — but now they descend from a goal, not from a user prompt.

Each goal carries: parent, priority (Maslow-ish hierarchy: survival >
income > reputation > learning > leisure), confidence, `next_check_at`,
`last_progress_at`, `success_metric`, `evidence_links` (back into Memory
Tree leaves that informed the goal).

[Hierarchical Dispositions of Needs paper](https://arxiv.org/html/2412.00044v1), [HERAKLES](https://arxiv.org/abs/2508.14751), [Manager Agent paper](https://arxiv.org/html/2510.02557v1) — content rephrased for compliance.

### 2.3 Specialist sub-agent personas (`core/personas/`)

Not separate processes — separate **system prompts + retrieval slices +
toolsets** dispatched from the brain. Borrowed from Google PHA's pattern
plus Anthropic's sub-agent convention. v12 ships seven:

| Persona | Responsibilities | Default tools | Memory slice |
|---|---|---|---|
| **Director** | High-level life ops; conversation lead with operator | full skill registry | root + recent branches |
| **Career & Reputation** | LinkedIn, GitHub, resume/CV, professional brand, public writing | LinkedIn integration, GitHub integration, resume builder skill, social poster | `domains/work/*`, `domains/reputation/*` |
| **Finance & Earnings** | Bank read (manual import for now), spend tracking, earning idea generation, invoice tracking | Stripe API, sheet skill, web research (gig markets, Upwork, Freelance.com), price/quote scraper | `domains/finance/*` |
| **Operator (your business agent)** | Specific business workflow management — your venture(s) | business-specific skill folders, calendar, email | `domains/business/*` |
| **Research & Learning** | Continuous research mode; reads papers / awesome-* registries; runs distillation loop | Tavily, exa-search, firecrawl, arxiv skill, awesome-mining | `domains/learning/*` |
| **Content Studio** | YouTube/X/blog drafting, thumbnail brief, script outlining, scheduling | YouTube API, content repository, image-gen skill, social poster | `domains/content/*` |
| **Health & Habits** | Sleep / activity / hydration / mood; nudges; weekly review | sensor reads (when wired), wellness skill, calendar reminders | `domains/personal/health/*` |

Each persona is a **Skill folder** itself (per Phase B), so it's
hot-reloadable, version-controlled, and adds metadata to the persona
selection pass.

The **Director** is the persona the operator talks to most of the time.
She's the friendly, conversational front. Specialists run mostly in
the background and pop up when their domain is relevant.

[Personal Health Agent](https://research.google/blog/the-anatomy-of-a-personal-health-agent/), [Claude Code custom subagents](https://ccforpms.com/fundamentals/custom-subagents), [Atomic Scaling OS](https://os.atomicscaling.com/), [Strategic Advisor for Founder-CEOs](https://gist.github.com/jmcveen/d26b89c4d0a80e23425a2cb81b0a5089), [PAgents — Professional Agents](https://arxiv.org/abs/2402.03628), [FinPersona](https://link.springer.com/chapter/10.1007/978-3-031-88720-8_3) — content rephrased for compliance.

### 2.4 Inner monologue (`core/inner_monologue.py`)

A small, cheap loop running every ~90 s while the operator is online.
Pulls a tiny context: last 3 messages, current goal stack top-3, any
unread events. Asks the brain at BATCH priority: "Anything you'd want
to say to Mangesh right now?"

Output is a Pydantic schema:
```python
class InnerThought(BaseModel):
    has_thought: bool
    urgency: Literal["now", "next_idle", "later", "skip"]
    channel: Literal["voice", "telegram", "webui", "silent"]
    confidence: float            # 0-1, < 0.6 → silent
    body: str | None             # the message to send
    reasoning: str               # why now, why this channel
    references: list[str]        # memory tree leaf paths
```

If `has_thought` and `confidence > 0.7` and the operator is in a state
that allows the chosen channel, the Director persona sends. Otherwise it
queues into the goal stack as a short-term goal with `next_check_at`
set.

This is what makes the agent feel *alive*. It speaks first when it has
a real reason — "I noticed your GitHub PR has been stuck in review for
3 days, want me to nudge?", "Your professor emailed twice this week
about the project — I drafted a reply, take a look?", "You've been
heads-down for 6 hours, want a 5-minute break and a glass of water?"

[Proactive Conversational Agents with Inner Thoughts](https://arxiv.org/html/2501.00383v2), [Inner Monologue in AI Systems](https://www.emergentmind.com/topics/inner-monologue) — content rephrased for compliance.

### 2.5 Personality engine (`core/personality.py`)

ARIA already has `core/personality.py` (we'll extend it). The new shape
is **Big Five OCEAN trait vector + tone-routing layer**:

- Operator-set defaults (proposed): high Openness, high
  Conscientiousness, mid-low Extraversion (warm but not bubbly), high
  Agreeableness, low Neuroticism. Adjustable in `identity.yaml`.
- The trait vector influences three things at output time: **tone**
  (formal ↔ casual ↔ playful), **verbosity** (terse ↔ chatty), and
  **initiative threshold** (the inner-monologue urgency gate).
- Anti-drift: every N turns, a lightweight check evaluates the last
  reply against the trait vector. If drift detected, regenerate with
  explicit trait reinforcement in the system prompt.
- Hindi/Hinglish tone preset: "Mangesh's friend / family-elder hybrid"
  — direct but warm, drops English code-words naturally, avoids
  customer-service speak.

[OCEAN persona-driven decision-making](https://arxiv.org/html/2504.00727v1), [Persona drift fix](https://www.roborhythms.com/ai-companion-persona-drift-fix/), [Persona-grounded safety](https://arxiv.org/html/2605.00227v1), [Consistently Simulating Personas](https://arxiv.org/abs/2511.00222), [Personality subnetworks paper](https://arxiv.org/html/2602.07164v1) — content rephrased for compliance.

### 2.6 Sleep-time consolidation (`services/sleep_consolidator.py`)

Runs at 02:30 local every night (when operator's typically asleep,
based on identity.yaml + activity log). One BATCH tick:

1. Walk all leaves added since last consolidation.
2. Cluster by domain.
3. For each domain, ask the brain to (a) merge duplicates, (b)
   resolve contradictions, (c) surface patterns / anomalies / ideas.
4. Output gets folded into branch summaries.
5. Anomalies / ideas get queued into the Executive's goal stack as
   short-term goals.

This is the Anthropic Dreams pattern, the Letta sleeptime pattern, the
NREM/REM consolidation pattern from neuroscience. It's the loop that
turns "ARIA stored 200 emails this week" into "ARIA noticed Mangesh
has 3 stuck threads about resume formatting — want help?"

### 2.7 Spaced-repetition reminder skill (`skills/recall_coach/`)

Operator wants ARIA to "talk about my future plans, business ideas,
ideas". Best way to make those stick: spaced repetition.

When the operator drops a "remember this" or talks about a plan, ARIA
files it as a goal with `kind=spaced_repetition` and a schedule (1 day,
3 days, 7 days, 21 days, 60 days). On each interval, the Director
brings it up in a natural way: "Hey, two weeks ago you wanted to start
the [side project] — how's that going?". If the operator says "still
on it", interval extends; if "drop it", it's archived; if "actually
done", it gets a celebration tag in the Memory Tree.

Ebbinghaus + retrieval practice + free, local. 100 LOC.

[Spaced repetition Ebbinghaus](https://www.frontiersin.org/journals/psychology/articles/10.3389/fpsyg.2017.00962/full), [SRS in AI learning](https://www.edtechinnovationhub.com/news/rise-up-launches-ai-memorisation-tool-to-help-anchor-knowledge-over-time-says-chief-learning-officer-frdric-hebert) — content rephrased for compliance.

### 2.8 Trust ladder + dry-run mode (`core/trust_ladder.py`)

Aggressive autonomy needs aggressive guardrails — not to block, but to
keep the operator in the loop on net-new behavior. The model:

| Tier | Action class | Default behavior |
|---|---|---|
| 0 | Read-only / observe | run silently |
| 1 | Reversible side effects (draft, save, write to vault) | run, log |
| 2 | Outbound non-destructive (send email, post to draft, create event) | dry-run first; ask for approval; then run |
| 3 | Outbound destructive / financial (delete, transfer, public post) | always ask, even if approved before |
| 4 | Entirely new skill class (first time invoking a tool) | always ask, with the diff of what it will do |

After N successful tier-2 / tier-3 confirmations of the same exact
shape, the trust ladder auto-promotes that shape to one tier lower
(operator can review the ladder via `aria trust list` and demote any
entry).

Compatible with the existing `core/safety.py` and the
`core/browser/sensitive_actions.py` classifier. Adds an audit log + an
**undo manifest** (every tier ≥ 2 action records what would un-do it,
where possible). [Cropsly: when an AI agent deleted production data](https://cropsly.com/blog/ai-agent-deleted-data), [AI Without Trust → Better API Tests](https://medium.com/@rowanblackwoon/ai-agents-dont-need-more-trust-they-need-better-api-tests-31e5a5fdb7c7) — content rephrased for compliance.

### 2.9 Continuous perception (`services/perception_loop.py`)

Optional, opt-in. When enabled, runs on a 60-90 s cadence:

- Screenshot of the active monitor (grim).
- Active window title + lat 5 minutes of typing window count.
- Mood proxy (lightweight emotion classifier on recent text the operator
  produced — message tone, commit messages, emails sent).
- Calendar lookahead (next 4 hours).
- Network state (online / VPN / Tailscale).

These signals feed the Executive's tick context but **never** get sent
to a cloud. They live in `memory/tree/state/recent.md` for ~24 h and
roll into branch summaries during sleep consolidation.

[OpenAI Chronicle screen capture](https://opentools.ai/news/openai-codex-chronicle-watches-your-screen-to-build-ai-context), [emotion-aware LLM affective computing](https://arxiv.org/html/2510.04064v2) — content rephrased for compliance.

### 2.10 Conversation-mode skills (the "talking" pack)

Today the brain mostly answers. Add three explicit conversation modes
the operator can invoke or the Director can pick autonomously:

- **Reflection mode** (`skills/reflect_with_me/`) — guided conversation
  driven by recent Memory Tree branches. "What did this week feel like?
  What's energizing? What's draining?" Stores the dialog as a leaf;
  surfaces in next week's reflection.
- **Brainstorm mode** (`skills/brainstorm_with_me/`) — divergent thinking
  loop. "Let's explore 7 angles on [X]." Pulls in research from the
  Research persona. Stores the tree of ideas.
- **Future-planning mode** (`skills/plan_my_future/`) — life-plan
  conversation. Pulls standing goals, recent achievements, blockers.
  Outputs an updated goal stack, surfaces missing pieces ("you said
  you'd start the YouTube channel — should we make that a 14-day
  campaign?").

These are Skill folders with structured prompts and explicit eval
fixtures. They make ARIA something you actually want to chat with.

[Coaching agents](https://offers.hubspot.com/mfm-chatgpt-executive-coach), [Reflection-driven self-coaching](https://open.substack.com/pub/hitha/p/swipe-file-create-an-ai-coach), [Conversational coaching agents evaluation](https://arxiv.org/abs/2503.19328) — content rephrased for compliance.

### 2.11 Specialist-skill packs (the income / brand / business track)

The operator's aggressive-control mandate, made concrete:

- **Resume / CV builder** (`skills/resume_builder/`) — pulls from KG
  facts (skills, projects, achievements), Memory Tree leaves
  (recent commits, recent learnings), and integrations (GitHub,
  LinkedIn). Renders LaTeX or DOCX via Pandoc. ATS-aware. Self-updates
  weekly. [resume-llm/resume-ai](https://github.com/resume-llm/resume-ai) reference.
- **LinkedIn enricher** (`skills/linkedin_enrich/`) — drafts /
  schedules / posts content; refreshes About section; suggests
  connections from research-persona's recent reads. ToS risk: **high**;
  default `requires_confirmation: true` on every action; uses the
  signed-in browser session, never headless scraping.
- **GitHub polish** (`skills/github_polish/`) — pulls all repos,
  ranks by neglect / signal-to-noise, drafts README improvements,
  organizes pinned repos, drafts release notes, suggests OSS
  contribution opportunities matching skill profile.
- **Earning idea generator** (`skills/earnings_finder/`) — research
  persona scans freelance markets, niche tools the operator could
  build given existing skill profile, gig opportunities matching
  profile. Scores by feasibility × upside × time-to-revenue. Surfaces
  weekly top-3.
- **Content studio bundle** (`skills/content_studio/`) — script
  outline, video brief, thumbnail prompt, SEO description, schedule.
  Wraps the YouTube integration + Flux/SDXL local image gen (CPU-first
  with INT8 — slow but private; if the operator opts in, hot-swap
  qwen3.5 out → SDXL in for ~60 s, generate, swap back). Hot-swap
  budget tracked in the same scheduler fence as Phase H vision.
- **Business operator** (`skills/business_ops/<name>/`) — per-venture
  Skill folder. Tracks the venture's KPIs, drafts updates, schedules
  outreach. The operator drops a `business.yaml` with goals + metrics,
  ARIA does the rest.
- **Bank / finance manual import** (`skills/finance_import/`) — for
  v12.0, **no direct bank API**. Operator drops a CSV / PDF in
  `vault/finance/inbox/`; the skill parses, categorizes via
  structured-output, files into Memory Tree under `domains/finance/*`.
  Fully reversible. Direct API integration deferred to v12.x or v13
  pending operator decision on managed-cloud risk.

[Reactive Resume reference](https://github.com/amruthpillai/reactive-resume), [resume-builder-ai](https://github.com/miracle5284/resume-builder-ai), [LinkedIn automation projects](https://github.com/CRAKZOR/linkedin-post-automator), [YouTube automation agent](https://github.com/darkzOGx/youtube-automation-agent), [finance-research agent (dexter)](https://github.com/virattt/dexter) — content rephrased for compliance.

---

## 3. Phone — placeholder per operator instruction

Operator said: *"in case of phone as i dont want to make a commencation
betweeen this aria and phone right now cause it requires manall work so
skip that for now"*.

Action: the existing `phone_skill` primitives stay in the codebase
(no deletion), but **the v12 design treats the phone integration as a
deferred surface**. Concretely:

- Phase K (Phone agent v2 composable) is moved from the active roadmap
  into the **deferred backlog** (`backlog.md`).
- WhatsApp via phone OCR + tap is removed from Phase F's top-12 native
  integrations. It moves to the deferred backlog.
- The Memory Tree branch `domains/personal/phone/` is still scaffolded
  (empty) so when the operator reactivates the integration later, fold
  history isn't disrupted.
- The Telegram bot stays as the primary mobile channel. The PWA (Phase
  J) plus Tailscale gives the operator phone-side access through a
  browser, no on-device daemon needed.
- The operator's existing `~/aria/phone_skill` CLI scripts continue to
  work manually if invoked — we just don't build the agentic
  composition layer on top.

Reactivation path: when the operator decides to wire the phone back
in, we resurrect Phase K from backlog, re-introduce the phone
integration tile in `identity.yaml`, run the auto-fetch sweep once to
backfill `domains/personal/phone/`, and turn the phone composer Skill
folder back on. No structural changes to the rest of v12.

---

## 4. Phases inserted into the roadmap

Each maps to a section above. The full re-ordered roadmap lives in
`roadmap.md`; here's just the new entries.

| New / Renamed Phase | Title | Effort | Risk | Replaces? |
|---|---|---|---|---|
| **B-EXEC** (after B) | Executive layer + Goal stack | M | Med | new |
| **C-PERSONAS** (after C) | Specialist sub-agent personas (Director + 6) | M | Low | new |
| **D-MONOLOGUE** (after D) | Inner monologue + personality engine | S | Low | new |
| **E-SLEEP** (in Phase E) | Sleep-time consolidation daemon | S | Low | merged into Phase E |
| **F-INT-12** | Native integrations top-12 (phone removed) | M | Low | refines existing F |
| **TRUST** (cross-cutting) | Trust ladder + dry-run mode | S | Low | new |
| **PERCEIVE** | Continuous perception loop (opt-in) | S | Med | new |
| **TALK** | Conversation-mode skills pack (reflect / brainstorm / plan) | S | Low | new |
| **EARN** | Specialist-skill packs (resume, GitHub polish, content, earnings, business ops, finance import) | L | Med | new |
| **PHONE** (deferred) | Phone agent v2 composable | (deferred) | — | moved from roadmap to backlog |

---

## 5. Hardware / VRAM impact of the new pieces

All additive components run on CPU or BATCH-priority. No change to the
single-LLM-resident rule. The new resident loops are:

- Executive tick: every 60 s, ~300 tokens in / ~150 tokens out → ~1
  brain call/min, BATCH. Backs off when user is active.
- Inner monologue: every 90 s, ~500 in / ~80 out → ~0.7 brain call/min
  BATCH.
- Sleep consolidation: 02:30 local once/night, ~5-15 min of brain
  calls, BATCH.
- Perception loop (opt-in): screenshot + lightweight VLM-or-OCR every
  60-90 s. CPU only by default. If operator opts into VLM-screen-aware
  mode, that's a Phase H hot-swap.

Aggregate steady-state load: ~2 brain calls/min from background loops
+ user-driven traffic. The scheduler's `Semaphore(1)` already serializes
this; latency-sensitive turns preempt BATCH automatically.

---

## 6. Tools / projects worth pulling code from (as references, not
   forks)

- **Letta** ([letta-ai/letta](https://github.com/letta-ai/letta)) —
  for the MemGPT-style "memory as virtual memory" pattern. We're not
  swapping our brain for Letta; we steal the page-in/page-out idea for
  the Memory Tree retrieval layer.
- **A-Mem** ([Agentic Memory paper](https://arxiv.org/abs/2502.12110)) —
  for the "every memory is a structured note with tags + links to
  similar memories" idea. Maps onto leaves in the tree.
- **O-Mem** ([Omni Memory System](https://arxiv.org/html/2511.13593v1)) —
  for the cross-session evolution pattern; current SOTA on LoCoMo.
- **dexter** ([virattt/dexter](https://github.com/virattt/dexter)) —
  reference for the financial-research persona.
- **Resume-LLM** ([resume-llm/resume-ai](https://github.com/resume-llm/resume-ai))
  + **reactive-resume** ([amruthpillai/reactive-resume](https://github.com/amruthpillai/reactive-resume)) —
  reference for the resume builder.
- **agentmemory** ([rohitg00/agentmemory](https://github.com/rohitg00/agentmemory))
  — already mentioned in OpenHuman's docs as a pluggable memory backend;
  lightweight, Markdown-based, easy to integrate.
- **awesome-ceo** ([kuchin/awesome-ceo](https://github.com/kuchin/awesome-ceo))
  — knowledge source for the Career & Reputation persona.

---

## 7. The five things that define "human-like" for ARIA

Locking these as design constraints in `vision.md`:

1. **Speaks first, but only when it has something worth saying.**
   Inner-monologue gate at `confidence > 0.7`. No notification spam.
2. **Has a stable, warm, direct personality.** OCEAN trait vector,
   anti-drift checks. No customer-service voice. Code-switches Hindi
   naturally when the operator does.
3. **Knows the operator's life shape, not just facts.** Memory Tree
   summaries at the right zoom, surfacing "you've been working on X for
   3 weeks now" not just "X exists".
4. **Has its own goals derived from the operator's goals.** Never sits
   idle. The Executive layer always has at least one short-term goal
   active.
5. **Follows up.** Spaced-repetition reminder skill. If the operator
   said "I'll think about it" 3 days ago, ARIA brings it up.

---

## 8. Where this leaves Phase B (still the foundation)

Nothing here changes the Phase B premise. Skill folders +
verifier-contract are still the unlock. Everything in this doc is
**additive** — new Skill folders, new core modules, new daemons that
all sit on top of the Phase B contract. We still ship Phase B first.

What changes is the **target shape of v12.0**:

- **Old:** v12.0 = Phase B (skill folders) + Phase C (Memory Tree).
- **New:** v12.0 = Phase B + Phase C + B-EXEC (Executive + Goal stack)
  + C-PERSONAS (Director + 2-3 specialists) + D-MONOLOGUE + TRUST +
  one TALK skill (reflect_with_me) and one EARN skill (resume_builder).

That is the smallest set that makes ARIA feel *alive* the first time
the operator opens it after upgrade. Everything else in EARN /
specialists / integrations / vision / web UI can ship as v12.x.

The vision and roadmap documents are updated accordingly.
