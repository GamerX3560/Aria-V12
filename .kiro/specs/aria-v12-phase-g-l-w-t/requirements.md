# ARIA v12 Phase G + L + W + T — Requirements

> Four phases, one coherent slice. Voice can chain "do this then this
> then this" (G), the brain triages real inboxes (L), it asks before
> destructive moves (W), and it accepts external triggers (T).
>
> All four self-contained — no new pip deps, all wire into existing
> infrastructure (`skill_executor`, `scheduler`, `memory_tree`,
> `aria_brain`, `auto_fetch`).

## R1 — Multi-intent decomposition (Phase G)

### R1.1 Compound prompts produce a DAG of intents
- WHEN a prompt contains 2+ ", " / " and " / " then " connectives
  AND the brain successfully decomposes it,
- THEN `core/multi_intent.decompose(prompt)` SHALL return an
  `IntentList` (Pydantic) whose nodes carry `id`, `description`,
  `skill_hint`, `args_hint`, `depends_on`, `expected_output`.

### R1.2 Topological execution
- WHEN `IntentList.execute_dag(...)` runs,
- THEN intents SHALL execute in topologically sorted order,
- AND each intent's downstream consumers SHALL receive the upstream
  intent's verifier `summary` substituted into placeholders
  (`{{intent_id.output}}`),
- AND a failed intent (`UNVERIFIED`/`BLOCKED`/`TIMED_OUT`) halts the
  DAG by default; downstream intents are reported as `skipped`.

### R1.3 Brain dispatch fall-back
- The brain SHALL try multi-intent decomposition only when the
  user prompt has connectives,
- AND on decomposition failure (single-intent or schema violation),
  SHALL fall back to the existing single-skill dispatch path.

### R1.4 Verifier envelope
- The DAG runner SHALL produce one combined `[VERIFIED] /
  [PARTIAL] / [UNVERIFIED]` envelope the brain quotes verbatim,
- AND each intent's individual verifier line SHALL be embedded
  verbatim in the envelope (`step 1 / step 2 / step N`).

### R1.5 Trust ladder honoured
- Each intent's underlying skill SHALL go through the existing
  trust ladder. A tier-3 intent that needs confirmation halts the
  DAG with a `[CONFIRM]` envelope at that step.

## R2 — Email triage skill (Phase L)

### R2.1 Reads from the Memory Tree, not Gmail
- WHEN `email_triage` runs,
- THEN it SHALL pull the last N email leaves
  (`domain="email/<account>"`, `kind="email"`) since the operator's
  last triage run (or last 24h if first run),
- AND SHALL NOT call the Gmail API directly (Phase F already files
  the leaves; we triage from the tree).

### R2.2 6-category classification with structured output
- WHEN classifying a leaf,
- THEN the brain SHALL emit a Pydantic `EmailTriageDecision` with
  `category` ∈ {`URGENT`, `ACTION_REQUIRED`, `INFORMATIONAL`,
  `TRANSACTIONAL`, `SECURITY_ALERT`, `NOISE`} AND a one-sentence
  `reason` AND `proposed_action` AND `confidence` (float).

### R2.3 Triage report saved as a leaf
- WHEN classification completes,
- THEN the skill SHALL save a markdown report to
  `domains/email/_triage/triage_<yyyy-mm-dd>.md` containing:
  - one paragraph per email (subject, from, category, proposed action),
  - per-category aggregate counts,
  - a "next step" block listing URGENT + ACTION_REQUIRED items,
- AND SHALL print `triage saved at <path>` so the verifier rule
  passes.

### R2.4 Failure-closed
- WHEN the Memory Tree is empty for the time window OR the brain is
  unreachable,
- THEN the skill SHALL print a graceful fallback ("no emails filed
  in the last 24h" / "[triage] brain unavailable") and exit 0.

### R2.5 Verifier rules
- `exit_code == 0`
- `output_contains "triage saved at"` (skip on the fallback paths;
  brain narrates the truth)

### R2.6 No outbound writes
- This skill SHALL be `trust_tier: 1` — read-only triage. No Gmail
  label moves, no replies, no archival. Drafts are a future Phase
  L.2.

## R3 — Self-grounding clarifying questions (Phase W)

### R3.1 Confidence-gated clarification
- WHEN a `trust_tier >= 3` skill is dispatched
  AND `self_grounding.enabled: true` (default),
- THEN the executor SHALL run one BATCH-priority confidence check
  via the brain BEFORE invoking the skill body,
- AND if `confidence < self_grounding.threshold` (default 0.7),
  the executor SHALL return a `[CONFIRM]` envelope whose question
  is the brain-generated one (not the generic "are you sure?").

### R3.2 Skip when already confirmed
- WHEN the executor is called with `confirmed=True`
  (operator already acknowledged a prior dry-run),
- THEN the self-grounding check SHALL be skipped to avoid
  double-confirmation.

### R3.3 Failure-closed
- WHEN the brain is unreachable / times out,
- THEN the self-grounding check SHALL log + skip,
  letting the trust ladder's existing tier-3 confirmation handle it.

### R3.4 Disable knob
- `self_grounding.enabled: false` reverts to the v12.0-FINISH
  byte-identical behaviour (trust ladder asks the generic question).

### R3.5 Confidence audit
- Every check SHALL append a row to
  `~/aria/memory/self_grounding.jsonl`:
  `{ts, skill, args_hash, confidence, threshold, asked, question}`.

## R4 — Webhook adapter (Phase T)

### R4.1 FastAPI listener
- A new `services/webhook_listener.py` SHALL expose `/webhook/<channel>`
  on a configurable port (default 8421).
- Channels: `github`, `tasker`, `manual` (extensible; `stripe`
  scaffolded but disabled until operator opts in).

### R4.2 HMAC signature verification
- WHEN `channel == "github"`,
- THEN the listener SHALL verify
  `X-Hub-Signature-256: sha256=<hex>` using
  `hmac.compare_digest(...)` against the raw body and the secret
  in `identity.yaml.webhooks.github_secret`,
- AND on signature mismatch SHALL respond `401`.

### R4.3 Bearer-token verification
- WHEN `channel in ("tasker", "manual")`,
- THEN the listener SHALL verify the
  `Authorization: Bearer <secret>` header against
  `identity.yaml.webhooks.<channel>_secret` using
  `hmac.compare_digest(...)`,
- AND on mismatch SHALL respond `401`.

### R4.4 Synthetic prompt → brain at SERVICE priority
- WHEN a webhook validates,
- THEN the listener SHALL build a synthetic user message
  ("[webhook:<channel>] <event_summary>") and hand it to
  `aria_brain.process(text, source="webhook")` via
  `core/scheduler.py` at `Priority.SERVICE`,
- AND respond `202 Accepted` immediately (don't block the caller
  on the brain's reply).

### R4.5 Replay protection
- WHEN `channel == "github"`,
- THEN the listener SHALL deduplicate by `X-GitHub-Delivery: <uuid>`
  for 1 hour (in-memory ring buffer; restart drops the cache,
  acceptable for v12).

### R4.6 Audit log
- Every accepted webhook SHALL append a row to
  `~/aria/memory/webhooks.jsonl`: `{ts, channel, delivery_id,
  event_type, source_ip, accepted}`.

### R4.7 Operator-launched
- The listener SHALL NOT auto-start with the brain. Operator runs
  `python -m services.webhook_listener` to launch (Phase J's
  PWA / systemd unit are separate phases).

## R5 — Cross-cutting

### R5.1 No new pip dep
- Pydantic AI is already pulled in transitively. FastAPI already a
  dep. No new `pip install`.

### R5.2 Tests
- ≥ 18 new tests across the four phases (R1: 6, R2: 4, R3: 4, R4: 4).

### R5.3 CLIs
- `aria multi decompose <prompt>` — preview a DAG without executing.
- `aria multi run <prompt>` — execute a DAG.
- `aria webhook status` — listener config + accepted-event count.
- (Email triage uses the existing `aria skills run email_triage`
  surface.)

### R5.4 Diagnostics
- `aria diagnostics` gains a `[Self-grounding]` mini-block (count of
  asks in last 24h, threshold) folded into the existing
  `[Skills]` section, plus a `[Webhooks]` block when the listener's
  `webhooks.jsonl` exists.
