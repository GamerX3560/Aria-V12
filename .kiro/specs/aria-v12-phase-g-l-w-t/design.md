# ARIA v12 Phase G + L + W + T — Design

> Four self-contained phases that ship together because they form one
> user-visible slice: voice can chain "do this then this then this" (G),
> the brain triages real inboxes (L), it asks before destructive moves
> (W), and it accepts external triggers (T).

## 1. Multi-intent decomposition (Phase G)

### 1.1 Module: `core/multi_intent.py`

- **Heuristic gate** (`looks_compound`) — string-matches connectives
  before paying for a brain call. Avoids one cold-start LLM hit per
  simple prompt.
- **`Intent` + `IntentList`** Pydantic models. `id` is snake_case
  validated. `extra="ignore"` so the brain can add fields without
  breaking validation.
- **`decompose(prompt, timeout=45)`** — calls
  `ollama.chat_json(prompt, system=_DECOMPOSE_SYSTEM, …)` (the brain
  client's structured-output path). Uses `asyncio.to_thread` because
  the underlying ollama_client is sync. Total wait budget = `timeout
  + 10s` to allow JSON parsing + slack.
- **`_validate_payload(payload)`** — tolerates three real-world
  variants observed during live brain probing:
    * `[<intent>, …]` — list at top level (the qwen model normalizes
      the wrapper away).
    * `{"intents": [...]}` — canonical.
    * `{"intent_id": "..."}` instead of `{"id": "..."}` — model
      sometimes uses the more verbose name.
- **`run_dag(IntentList)`** — Kahn topological order, runs each intent
  through `core.skill_executor.invoke` at the same channel, halts on
  failure by default, **substitutes upstream summaries** into
  downstream `args_hint` placeholders (`{{<intent_id>.output}}`).
- **Brain wiring** — `core/aria_brain.py` calls `decompose` only when
  `looks_compound(text) and not _extract_skill_dispatch(reply1)`.
  Returns the rendered envelope on multi-intent success, falls
  through to single-skill dispatch otherwise.

### 1.2 Failure modes

- Heuristic returns False → no brain call.
- Brain timeout → returns None → falls through.
- Schema violation → returns None → falls through.
- Cycle in the DAG → returns None → falls through.
- Step failure mid-DAG → halts, downstream marked `skipped`,
  `[PARTIAL] / [UNVERIFIED]` envelope returned.

## 2. Email triage (Phase L)

### 2.1 Module: `skills/email_triage/skill.py`

- **Reads from the Memory Tree, not Gmail.** Phase F's `gmail`
  adapter already files emails as leaves with `kind="email"`,
  `source="gmail"`, `domain="email/<account>"`. Triage scans the
  tree, classifies, saves a report leaf.
- **Brain call per email** via `ollama.chat_json` (BATCH-priority
  through the existing scheduler). 6 categories: URGENT,
  ACTION_REQUIRED, INFORMATIONAL, TRANSACTIONAL, SECURITY_ALERT,
  NOISE. Failure-closed: parsing failures or unknown categories
  drop the row, daemon continues.
- **Report leaf** at `domains/email/_triage/triage_<yyyy-mm-dd>.md`
  with per-category counts + per-email rows + a "next step" block
  of URGENT/ACTION_REQUIRED items.
- **Verifier**: `exit_code == 0` AND `output_contains "triage saved
  at"`. Fallback paths print `no email leaves filed` or `[triage]
  brain unavailable` (which don't contain the sentinel — verifier
  marks `[UNVERIFIED]`, brain narrates the truth).

### 2.2 Trust posture

- **`trust_tier: 1`** — pure read+summarize, no outbound writes.
  Drafts, archive, and label moves are deferred to Phase L.2 once
  the operator has confirmed the triage categorization is calibrated.

## 3. Self-grounding clarifying questions (Phase W)

### 3.1 Module: `core/self_grounding.py`

- **`check(skill_name, description, args, args_hash, declared_tier)`**
  is async because it routes through `asyncio.to_thread` for the
  brain call.
- **Tier filter** — only fires for `declared_tier >= min_tier`
  (default 3). Tier-1 reads bypass entirely; tier-2 already gets a
  dry-run from the trust ladder.
- **Threshold + question gate** — only asks when:
    * `confidence < threshold` (default 0.7), AND
    * `needs_clarification == True`, AND
    * `question` is non-empty.
  All three must be true. Brain's confident-but-still-asks output
  doesn't trigger; brain's vague output without a real question
  doesn't trigger.
- **Audit log** at `~/aria/memory/self_grounding.jsonl` — every check
  appends a row (asked AND skipped). The operator can tune the
  threshold by reviewing this log.

### 3.2 Executor wiring

`core/skill_executor.invoke` runs the self-grounding check **before**
the trust-ladder check, only when `not confirmed and not is_persona
and tier >= 3`. On `asked=True`, returns a `_make_confirm_required_result`
with `reason=f"self_grounding: {question} (confidence={...:.2f})"`.

### 3.3 Failure modes

- Brain unavailable → `skipped_reason="brain_unavailable"`, executor
  falls through to the trust ladder's generic prompt.
- Disabled in config → `skipped_reason="disabled"`, executor falls
  through.
- Tier below threshold → no audit, no check.

## 4. Webhook adapter (Phase T)

### 4.1 Module: `services/webhook_listener.py`

- **FastAPI app** with two routes:
    * `GET /health` — channels configured + total accepted count.
    * `POST /webhook/{channel}` — registered via Starlette's
      `app.router.add_route` because Python 3.14's PEP 749 lazy
      annotations break FastAPI's introspection of closure-captured
      `Request` parameters in `add_api_route`.
- **Three signature schemes**:
    * `github` → HMAC-SHA256 in `X-Hub-Signature-256: sha256=<hex>`,
      verified with `hmac.compare_digest`.
    * `tasker` / `manual` → `Authorization: Bearer <secret>`,
      verified with `hmac.compare_digest`.
    * `stripe` → `t=<unix>,v1=<hex>` with timestamp tolerance
      (default 300s) + HMAC-SHA256 over `f"{t}." + body`.
- **Replay protection** via `_DedupeBuffer` — per-channel ring buffer
  of `(delivery_id, expiry)` tuples. TTL 1h, max 10k entries. Restart
  drops the cache (acceptable for v12 — replays only matter inside the
  burst window of an attack).
- **Synthetic prompt** built by `build_synthetic_prompt(channel,
  payload)` — channel-specific one-liners (PushEvent → "alice pushed
  3 commits to alice/repo refs/heads/main"). Brain receives via
  `core.aria_brain.process(prompt, source=f"webhook:{channel}")`
  inside an `asyncio.create_task` so the webhook returns 202
  immediately.
- **Audit log** at `~/aria/memory/webhooks.jsonl` — every accepted +
  rejected event with reason.

### 4.2 Operator-launched

Listener does NOT auto-start with the brain. Operator runs:

```
aria webhook run --bind 127.0.0.1 --port 8421
```

Or as a systemd user unit (Phase J's responsibility, scaffolded but
not shipped here).

### 4.3 Identity wiring

Add a new block to `identity.yaml`:

```yaml
webhooks:
  github_secret: "..."
  tasker_secret: "..."
  manual_secret: "..."
  stripe_secret: ""    # leave empty until you opt in
```

`_load_secrets` reads this; missing channels return 503 ("channel
not configured") on any incoming POST.

## 5. Cross-cutting

### 5.1 Diagnostics

`aria diagnostics` gains two new blocks:

```
── Self-grounding ──────────────────────────────────────────
audit_path     : ~/aria/memory/self_grounding.jsonl
24h            : asked=N skipped=M
last_check     : 2026-05-31T15:00:00+00:00

── Webhooks ────────────────────────────────────────────────
bind           : 127.0.0.1:8421
channels       : configured=[...] supported=['github','tasker',...]
24h            : by_channel={...} accepted=N rejected={...}
last_event     : 2026-05-31T15:00:00+00:00
```

### 5.2 New CLI surface

```
aria multi decompose <prompt>     # preview a DAG
aria multi run <prompt>            # decompose AND execute
aria webhook status                # config + 24h audit summary
aria webhook run [--bind --port]   # start listener (foreground)
```

### 5.3 New pip dep

Just `fastapi`. No `uvicorn` until the listener is actually launched.

## 6. Risks + mitigations

- **Brain returns malformed multi-intent JSON.** Mitigated by
  `_validate_payload` accepting list-or-dict + field aliasing. Live
  probe confirmed real qwen output passes.
- **DAG step substitution leaks upstream verifier text into args.**
  Mitigated: substitution only fills explicit `{{<id>.output}}`
  placeholders — never silently injects context.
- **Triage classifier flags real human emails as NOISE.** Read-only
  in v12.0; report is an audit trail, not a destructive action.
  Tuning happens by the operator reviewing the daily report leaf.
- **Self-grounding adds 1-3s to every tier-3 invocation.** Mitigated
  by the failure-closed timeout (8s) + audit log so the operator can
  flip `enabled: false` if the latency hurts.
- **Webhook listener exposes a port.** Mitigated by HMAC verification
  + bearer-token auth + replay dedupe. Default bind is `127.0.0.1` —
  operator must explicitly open it to LAN with `--bind 0.0.0.0` or
  Tailscale's IP.

## 7. Out of scope

- Compound voice prompts (Phase I) — multi-intent works on text now;
  voice integration follows Phase I.
- Outbound email actions in triage — Phase L.2.
- Telegram CONFIRM round-trip flow for self-grounding asks —
  brain narrates the question; operator types yes/no in the channel
  the original prompt arrived from.
- Calendar / Drive / LinkedIn integrations — separate OAuth scopes
  the operator hasn't granted.
