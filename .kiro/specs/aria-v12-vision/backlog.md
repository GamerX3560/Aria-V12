# ARIA v12 — Backlog

> The long tail. Things worth doing but not yet promoted into
> `roadmap.md`. Promote items into the roadmap once a phase makes them
> concrete.

## Deferred per operator instruction (2026-05-31)

### Phase K — Phone agent v2 (composable)

**Status:** parked. Operator opted to skip phone wiring for v12.0.
Manual setup cost is too high right now.

**What was planned, kept for reactivation later:**
- `skills/phone_agent_v2/SKILL.md` calling existing `~/aria/phone_skill`
  primitives (open, screenshot, scroll, tap), OCR via easyocr, find-
  and-tap by text label, sequencing with verification.
- WhatsApp via phone OCR + tap as a Phase F native integration entry.
- Phone notification mirroring back to Brain via Tailscale webhook.
- Battery-aware polling (skip when phone < 20 %).

**What stays in v12.0 codebase as a placeholder:**
- The Memory Tree branch `domains/personal/phone/` is still
  scaffolded (empty) so reactivation doesn't disrupt fold history.
- The existing `~/aria/phone_skill` CLI scripts continue to work
  manually if invoked.
- A stub `skills/phone_agent_v2/SKILL.md` exists with
  `status: deferred` and `enabled: false` so the registry shows the
  capability is *known but parked*, not lost.

**Reactivation path:**
1. Operator confirms readiness for the manual phone-wiring setup
   (Tailscale check, ADB authorization, scrcpy daemon).
2. Resurrect Phase K from this backlog → `roadmap.md`.
3. Re-introduce the phone integration tile in `identity.yaml`.
4. Run auto-fetch sweep once to backfill `domains/personal/phone/`.
5. Flip `status: deferred → active` on the phone Skill folder.

No structural changes to the rest of v12 are needed.

---

## Core / Brain

- Hot-reload skills without restarting the Brain (currently SkillLoader
  has the bones but `importlib.invalidate_caches` isn't always called).
- Token-budget compression aware of which messages contain bash
  observations (those are the most expendable).
- Multi-turn intent persistence — "open firefox" 30 s ago → "now go to
  youtube" should know it means "in firefox".
- Pluggable model — swap qwen3.5:4b for a future model with one config
  change. (Modelfile abstraction exists.)
- Streaming reply path — voice can start speaking before the LLM
  finishes.
- Brain handoff to a "thinking model" (future qwen3-thinking) for hard
  reasoning turns; route by intent complexity.

## Memory

- Mem0 native extractor cleanup — we bypass it; the disabled-extractor
  code path adds confusion. Delete it.
- KG fact decay — `is_temporary=True` facts expire after configurable
  TTL.
- Cross-channel memory — facts learned in voice surface in Telegram and
  vice versa.
- Vector search for skills — embed every skill description, retrieve
  top-3 most relevant for current prompt. (Partial in Phase B.)
- A-Mem-style structured memory notes with bidirectional links — every
  leaf carries tags, references, and a back-reference index. ([A-Mem](https://arxiv.org/abs/2502.12110))
- O-Mem cross-session evolution pattern — current SOTA on LoCoMo.
- Letta-style "memory as virtual memory" page-in/page-out for the
  context window itself. ([Letta](https://letta.com/blog/agent-memory))

## Voice

- Wake-word swap — RealtimeSTT keyword match → Porcupine for fewer
  false triggers.
- Whisper.cpp ROCm path for STT (~30 % faster than faster-whisper on
  RX 6600 per current benchmarks).
- Voice cloning — operator's own voice for replies (one-shot).
- Multilingual TTS by default. Already supported by Supertonic; needs a
  config toggle.
- TTS streaming chunked output — start audio while text is still
  generating.

## Browser

- Persistent browser-use session — today every browse() attaches fresh;
  cookies are reused but agent state isn't.
- CAPTCHA detection — when CAPTCHA appears, halt and notify operator.
- Saved-session library — common starting points (Gmail, GitHub,
  college ERP) as templates.
- Session-bleed isolation — separate browser profiles per persona to
  avoid cross-context cookie leak. ([session-bleed writeup](https://tianpan.co/blog/2026-05-10-browser-agent-session-bleed-cookies-tab-isolation-computer-use))

## Skills (catalog)

- `skills/screenshot_ocr/` — wraps grim + easyocr.
- `skills/code_diff_explain/` — git diff in plain English.
- `skills/system_health/` — one-shot full system status.
- `skills/clipboard_intelligence/` — auto-detect URL, code, address,
  email; offer relevant actions.
- `skills/voice_note_to_text/` — record memo, transcribe, store as KG
  fact.
- `skills/youtube_summarizer/` — paste URL → bullet summary.
- `skills/video_call_assistant/` — Zoom/Meet transcription + action
  items (post-v12; needs Linux Zoom support).
- `skills/expense_tracker/` — receipt OCR → spreadsheet (extends
  EARN-FINANCE).
- `skills/git_commit_helper/` — analyze staged diff → commit
  message + body.
- `skills/spec_writer/` — turns a chat conversation into a
  `.kiro/specs/<name>/{requirements,design,tasks}.md` triplet.
- `skills/fitness_coach/` — wraps Health & Habits persona with concrete
  workout planning.
- `skills/study_planner/` — combines spaced-repetition recall coach
  with tutor_agent for course/textbook study plans.

## Self-optimization

- Multi-armed-bandit prompt selection — instead of binary promotion,
  weighted random pick across top-N versions.
- Reward model — train tiny classifier on "this reply was good"
  thumbs-up signals.
- Continuous prompt mining from web — periodically scrape known prompt
  archives for new patterns.
- Curriculum self-generation (ALAS-style) — when a domain is weak,
  generate Q&A fixtures from web research and retune. ([ALAS](https://arxiv.org/html/2508.15805))
- Sleep-cycle metrics — show how many memory consolidations happened,
  how many anomalies surfaced, how many short-term goals dropped.

## Observability

- Prometheus exporter for the diagnostics report.
- Latency budget enforcement — voice path > 3 s logs a budget breach.
- Distributed tracing across MCP / Telegram / voice / webui paths.
- Inner-monologue replay viewer in `aria diagnostics` — see what ARIA
  *almost* said.

## Safety

- Audit log of every tier ≥ 2 action with one-click rollback.
- Anomaly detection — when ARIA's behavior changes sharply (10x more
  bash commands than usual), alert.
- Per-skill permission tiers — some skills require explicit grant per
  invocation.
- Adversarial prompt injection detection on Memory Tree leaves — flag
  any leaf that looks like a prompt injection target.

## Infrastructure / Ops

- systemd target `aria.target` bringing up Ollama + Qdrant + router +
  voice + executive + auto-fetch + sleep-consolidator + perception in
  dependency order.
- Auto-update of canonical Modelfile when Ollama / model versions
  change.
- Backup script for `memory/`, `vault/`, `nexus_data/`,
  `memory/tree/`.
- One-command bootstrap: `./install.sh` produces a fully working ARIA
  on a fresh Arch box.
- AUR package — `aria-bin` so other Arch users can install.

## Documentation

- Living quickstart for first-time operator onboarding.
- Per-skill README auto-generated from SKILL.md frontmatter.
- Contributor's guide for adding new skills (now framed around
  the SKILL.md spec).

## Wild ideas (post-v12 horizon)

- ARIA mesh — multiple devices running ARIA, talking to each other
  (`core/aria_mesh.py` skeleton already exists).
- Personality + tone profiles — switch between formal / casual /
  playful per persona, per channel.
- Predictive scheduling — ARIA knows your week and proactively
  schedules errands during free slots.
- Code-execution sandbox — Docker / firecracker for running untrusted
  Python from web prompts.
- Robotic embodiment — Raspberry Pi + screen + camera as physical
  presence.
- ARIA-for-someone-else — second user profile so ARIA can serve a
  family member, with a fully isolated identity.yaml + Memory Tree
  while sharing the same brain.
- On-device fine-tuning — when a 4B model on RX 6600 supports
  sub-12 GB QLoRA. Today it doesn't; revisit late v13.
- Direct bank-API integration via account aggregator (India): would
  unlock automated balance reads / spend categorization without
  manual CSV import. Cloud + ToS heavy; needs the operator's deliberate
  buy-in.
- Reactivated phone agent (Phase K resurrection) per the deferred entry
  above.
