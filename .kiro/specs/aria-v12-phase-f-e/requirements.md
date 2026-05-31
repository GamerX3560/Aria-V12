# ARIA v12 Phase F + E — Native integrations + self-improvement daemon

> Two coupled phases. **F** wires the first two real integrations
> (Gmail + GitHub) into the Phase C `services/auto_fetch.py` pipe.
> **E** turns ARIA's existing scaffolding (skill_metrics, exec_history,
> trust_ladder, GEPA/DSPy) into a nightly self-improvement daemon that
> dispatches failure-tagged rows to the right remediator.
>
> They ship together because Phase E *needs* Phase F's signal. With
> auto-fetch starved of integrations, the failure-clustering daemon
> has nothing to chew on. With Phase F live, real Gmail / GitHub
> ingest produces real failures (auth expiry, rate limits, parse
> errors, tree-write conflicts) that Phase E learns from.
>
> Calendar / Drive / LinkedIn deferred to later phases — they need
> separate OAuth scopes the operator hasn't granted yet (current
> Gmail tokens are scoped `gmail.modify` only).

## R1 — Gmail adapter (Phase F.1)

### R1.1 Per-account incremental sync via History API
- WHEN the daemon ticks AND `gmail` adapter is enabled,
- THEN it SHALL iterate every email in `identity.yaml.emails` whose
  matching `vault/token_<addr>.json` exists,
- AND for each account use `users.history.list(startHistoryId=<wm>)`
  to fetch new messages since the last watermark,
- AND fall back to `users.messages.list(maxResults=N)` when the
  History API returns 404 (watermark too old) or the watermark is
  empty (first run),
- AND store the watermark per-account in
  `~/aria/memory/auto_fetch_watermarks.json` keyed by adapter name
  (single shared adapter `gmail` with per-account sub-watermarks
  inside the JSON value).

### R1.2 One leaf per email
- WHEN a new message is fetched,
- THEN the adapter SHALL produce a `FetchedItem` with:
  - `body` = TokenJuice-compressed Markdown of the email body
    (passed via `kind="email"` so URL footer is dropped),
  - `kind="email"`,
  - `domain=domains/email/<account-slug>`,
  - `account=<email address>`,
  - `tags=[<label-name>...]`,
  - `evidence_links=[<gmail-permalink>]`,
  - `created_at=<message-internal-date>`,
  - `new_watermark=<historyId>`,
  - `title="From: <sender> — <subject>"`.

### R1.3 First-run cap
- WHEN an account has no watermark yet,
- THEN the adapter SHALL fetch at most `gmail.first_run_max` (default
  20) recent INBOX messages so the first run doesn't drown the tree
  in 10 accounts × N years of history.

### R1.4 Refresh-token rotation
- WHEN a Gmail call raises `RefreshError` / 401,
- THEN the adapter SHALL re-load `token_<addr>.json` once (the
  `email_agent` skill auto-writes new tokens), retry, and on second
  failure raise a categorised `auth` failure (the auto_fetch loop
  classifier maps this to a non-fatal failure tag, daemon continues
  with other accounts).

### R1.5 Filter rules
- WHEN messages match the operator's per-account `purpose` filters
  (e.g. ignore `no-reply@`, drop `Security alert` subjects),
- THEN the adapter SHALL skip ingest BUT still advance the
  watermark, so quiet senders don't get re-fetched on every tick.

### R1.6 Failure-closed
- ANY Gmail call exception SHALL be caught by the existing
  `_run_adapter` try/except and recorded as an adapter failure
  (`auth` / `network` / `runtime_error`); the daemon continues.

## R2 — GitHub events adapter (Phase F.2)

### R2.1 Per-account ETag polling
- WHEN the daemon ticks AND `github` adapter is enabled,
- THEN it SHALL iterate every entry in `identity.yaml.github` with a
  populated `token`,
- AND poll `https://api.github.com/users/<username>/events` with
  the `If-None-Match: <etag>` header from the previous tick,
- AND on `304 Not Modified`, advance only the watermark `last_seen_at`
  WITHOUT producing leaves (304 doesn't count against rate limit),
- AND on `200 OK`, produce one leaf per *new* event (deduplicated by
  `event.id`).

### R2.2 Rate limit obedience
- WHEN GitHub returns `X-Poll-Interval: <n>`,
- THEN the adapter SHALL store that value and skip polling that
  account until `<n>` seconds have elapsed,
- AND when a 403 carries `X-RateLimit-Remaining: 0`, the adapter
  SHALL skip until `X-RateLimit-Reset` and emit a `rate_limit`
  failure tag.

### R2.3 Leaf shape
- One `FetchedItem` per event with:
  - `kind="github_event"`,
  - `domain=domains/github/<username>`,
  - `account=<username>`,
  - `tags=[event.type, repo.name]`,
  - `body` = formatted Markdown summary
    (e.g. `**PushEvent** to `gamerx3560/aria`\n3 commits...`),
  - `evidence_links=[event.repo.url]`,
  - `created_at=<event.created_at>`,
  - `new_watermark=<event.id>` (the most recent event's id is the
    advance value; ETag is stored as a sibling watermark in the JSON
    payload).

### R2.4 No PyGithub dep
- The adapter SHALL use the stdlib + `httpx` (already a dep) — no
  new pip install. The adapter is ~100 LOC; PyGithub is overkill for
  the events endpoint.

## R3 — Failure-tag clustering daemon (Phase E.1)

### R3.1 Daily aggregation pass
- A new `services/self_improvement_daemon.py` SHALL run once per day
  (default 03:30 local, configurable),
- AND read the last 24h of rows from `memory/skill_metrics.db`
  PLUS the last 24h of `exec_history.jsonl` "skill.invocation"
  records,
- AND group them by `(skill_name, failure_tag)`,
- AND emit a `FailureCluster` per group with: count, last 5 input
  hashes, last 5 stderr/verifier_failures, p50 latency.

### R3.2 Six tag categories drive routing
- The daemon SHALL route each cluster by `failure_tag`:
  - `prompt_bug`        → GEPA queue (mutate the skill's prompt)
  - `skill_bug`         → Genesis queue (rewrite the skill body)
  - `tool_missing`      → skill-discovery queue (search awesome-* lists)
  - `verifier_blocked`  → emit a "review verifier rule" alert
  - `runtime_error`     → emit an "investigate runtime" alert
  - `timeout`           → suggest raising the skill's `timeout`
  - `trust_blocked`     → no remediation; informational
  - `ambiguous_input`   → emit "needs clarifying-question loop" hint
- "Routing" in v12.0-FINISH is **alert-only**: the daemon writes a
  `~/aria/memory/improvement_queue.jsonl` line with the proposed
  remediation. Live execution of GEPA / Genesis happens when the
  operator runs `aria gepa --apply <skill>` or `aria evolve <skill>`
  (existing CLIs from v11).

### R3.3 Auto-rollback for prompt regressions
- WHEN a prompt was promoted within the last 7 days (rows in
  `memory/prompt_versions.db`) AND its post-promotion success rate
  has dropped by ≥ 10 percentage points vs the 7-day pre-promotion
  baseline AND it has ≥ 20 invocations post-promotion,
- THEN the daemon SHALL invoke `aria rollback <name>` automatically
  AND emit a `prompt_rollback` row to `improvement_queue.jsonl`,
- AND record the rollback in `exec_history.jsonl` as a
  `kind="self_improvement.rollback"` event.

### R3.4 Daemon respects existing knobs
- The daemon SHALL route every brain call through `core/scheduler.py`
  at `Priority.BATCH`,
- AND skip the run if the goal stack reports `running=true` in the
  "user-active window" (operator is currently engaged),
- AND emit a `[Self-improvement]` block in `aria diagnostics`.

### R3.5 Failure-closed
- Every step of the daemon SHALL be wrapped in a try/except that
  logs and continues. A bad row, a missing DB, a model timeout MUST
  NOT crash the daemon.

## R4 — CLIs

### R4.1 `aria fetch register gmail`
- Adds the Gmail adapter to the running fetcher (or future runs).
  Idempotent — calling twice is a no-op.

### R4.2 `aria fetch register github`
- Same shape, GitHub adapter.

### R4.3 `aria improve status`
- Prints today's `improvement_queue.jsonl` summary: cluster count
  by tag, top-5 problem skills, recent rollbacks.

### R4.4 `aria improve run-once`
- Triggers the daemon's daily pass on demand (idempotent within a
  24h window: re-running emits the same lines, dedupe by digest of
  cluster contents).

## R5 — Cross-cutting

### R5.1 No new pip dep
- Gmail uses the existing `google-api-python-client` chain (already
  installed), GitHub uses `httpx` (already a dep).
- Skip-list: NOT installing PyGithub, NOT installing additional OAuth
  helpers, NOT re-auth-ing the operator.

### R5.2 Disable knobs
- `auto_fetch.gmail.enabled: false` (default `true` once F lands).
- `auto_fetch.github.enabled: false` (default `true`).
- `self_improvement.enabled: false` (default `true`).
- `self_improvement.auto_rollback: false` (default `true` —
  conservative threshold above).

### R5.3 Tests
- ≥ 25 new tests:
  - 8 Gmail adapter (mocked Gmail service, watermark advance,
    auth-error retry, first-run cap, filter skip, etc.)
  - 6 GitHub adapter (304 path, 200 path, ETag write-back, rate-
    limit, dedupe by event id, error path)
  - 8 self-improvement daemon (clustering, six-tag routing, auto-
    rollback threshold, scheduler priority, user-active backoff,
    queue dedupe)
  - 3 CLI smoke tests (improve status / improve run-once / fetch
    register)

### R5.4 Steering + diagnostics
- `.kiro/steering/02-architecture-map.md` and `06-known-gotchas.md`
  gain Phase F + E sections.
- `aria diagnostics` gains `[Self-improvement]` block: queue depth,
  last cluster summary, last rollback timestamp, top-3 prompt-bug
  candidates.
