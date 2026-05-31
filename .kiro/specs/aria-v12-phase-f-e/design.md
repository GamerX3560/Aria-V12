# ARIA v12 Phase F + E — Design

> Wires the first two real integrations (Gmail + GitHub) into the
> Phase C `services/auto_fetch.py` pipe, then ships a daily
> failure-clustering daemon (Phase E) that turns that real signal into
> remediation hints + auto-rollback.
>
> Calendar / Drive / LinkedIn deferred — they need separate OAuth
> scopes the operator hasn't granted yet.

## 1. Gmail adapter

### 1.1 Module: `core/integrations/gmail_adapter.py`

- One adapter for *all* Gmail accounts. Per-account state is encoded
  as a base64 JSON blob inside the single `gmail` watermark slot:
  ```
  base64( {"addr1@x.com": {"history_id": "12345", ...}, ...} )
  ```
  This keeps the existing `WatermarkStore` (string-typed) intact —
  no schema migration.

- **First run** (no watermark): `users.messages.list(maxResults=N, q="in:inbox")`
  to grab the most recent N (default 20). Avoids drowning the tree
  on a 10-account first sweep.

- **Subsequent runs**: `users.history.list(startHistoryId=<wm>,
  historyTypes=["messageAdded"])`. This is the canonical incremental
  surface. We page through `history.list` until `nextPageToken` is
  empty.

- **History expiry handling** ([Gmail History API doc, content
  rephrased](https://developers.google.com/workspace/gmail/api/guides/sync)):
  Gmail keeps history for ~7 days. If a watermark is older than that,
  `history.list` returns 404. We catch that, fall back to the
  first-run path, and advance the watermark to the latest historyId.

- **Filters before ingest**: `_is_noisy()` drops empty bodies,
  `no-reply@` from with empty subject, and "Security alert"-type
  Google service mails. Filtered messages still **advance the
  watermark** so quiet senders don't get re-fetched on every tick.

- **OAuth refresh**: `email_agent.skill.py` already auto-refreshes
  and writes back to `vault/token_<addr>.json`. The adapter
  re-uses the same flow (lazy import of
  `Credentials.from_authorized_user_file`).

### 1.2 FetchedItem mapping

```python
FetchedItem(
    title=f"From: {sender} — {subject}",
    body=<plain-text body, TokenJuice will compress>,
    kind="email",
    domain=f"email/{slugified_address}",
    account=<address>,
    confidence=0.55,
    tags=<gmail labelIds>,
    evidence_links=[gmail_permalink(msg_id)],
    created_at=<internalDate>,
    new_watermark=<encoded_blob>,  # set on the LAST item only
)
```

The auto_fetch loop ingests via `tree.add_leaf(...)` with
`kind="email"`, so TokenJuice's email-specific compression rules
fire (URL footer dropped, quote dedupe).

### 1.3 Failure model

Per-account failures are caught and logged. The loop continues to
the next account. The auto_fetch's `_classify_failure` maps:

- `RefreshError` / 401 → `auth`
- `httplib2.HttpLib2Error` → `network`
- timeouts → `timeout`
- everything else → `runtime_error`

These tags feed Phase E directly.

## 2. GitHub events adapter

### 2.1 Module: `core/integrations/github_adapter.py`

- Stdlib + `httpx` only (no PyGithub). The Events endpoint is
  trivial enough to call directly.

- **ETag conditional polling** ([GitHub doc, rephrased](https://docs.github.com/en/rest/activity/events)):
  Send `If-None-Match: <etag>` from the previous tick.
    - 304 → no rate-limit cost, no leaves.
    - 200 → process and store the new ETag.

- **Per-account state** mirrors the Gmail blob structure:
  ```python
  {"<username>": {
      "etag": "...",
      "last_event_id": "12345",
      "next_poll_at": "<ISO8601>",
      "rate_limit_reset_at": null
  }}
  ```

- **Rate limit obedience**:
    - Honour `X-Poll-Interval` (default 60s) — store as
      `next_poll_at`. Subsequent ticks within the window skip the
      account silently.
    - On 403 + `X-RateLimit-Remaining: 0`, sleep until
      `X-RateLimit-Reset`.

- **Dedupe by event id**: stop iterating once we see the previous
  tick's `last_event_id`. The events endpoint returns events
  newest-first, so this is one comparison per event.

### 2.2 Event → Markdown rendering

Each event type gets a hand-formatted Markdown block (PushEvent,
PullRequestEvent, IssuesEvent, IssueCommentEvent, WatchEvent,
ForkEvent, ReleaseEvent). Unknown types fall back to a fenced JSON
snippet so the body is never empty.

### 2.3 Test injection point

`GitHubAdapter._client_factory` is an optional `httpx.AsyncClient`
factory. Tests pass a fake; real callers leave it `None` and get a
default `httpx.AsyncClient(timeout=15.0)`.

## 3. Auto-fetch CLI extension — `aria fetch register <name>`

`core/auto_fetch_cli.cmd_register` adds an adapter to the running
fetcher. Idempotent — re-registering is a no-op. Knowledge of which
adapters exist lives in this CLI, not the fetcher itself, so the
fetcher stays integration-agnostic.

```
aria fetch register gmail   → builds + registers GmailAdapter
aria fetch register github  → builds + registers GitHubAdapter
aria fetch register local   → re-registers LocalDirectoryAdapter
```

The first time after a session restart, no adapters are registered
until the operator runs at least one of these. This is intentional —
prevents accidental Gmail polls on startup.

## 4. Self-improvement daemon (Phase E)

### 4.1 Module: `services/self_improvement_daemon.py`

Once-per-day pass that:

1. **Loads** the last 24h of `memory/skill_metrics.db` rows.
2. **Clusters** by `(skill_name, failure_tag)`. Only non-`ok` tags.
3. **Routes** each cluster:
   ```
   prompt_bug       → gepa
   skill_bug        → genesis
   tool_missing     → skill_discovery
   verifier_blocked → verifier_review
   runtime_error    → runtime_investigate
   timeout          → timeout_review
   trust_blocked    → informational
   ambiguous_input  → self_grounding
   ```
4. **Emits** one JSON line per cluster to
   `~/aria/memory/improvement_queue.jsonl` (skip if same digest
   was emitted in the last 24h — operator doesn't get spammed).
5. **Auto-rollback** prompts that meet the regression criteria.

### 4.2 Auto-rollback criteria

A prompt promotion qualifies for auto-rollback when ALL of:

- Promoted within last `rollback_window_days` (default 7).
- Has ≥ `rollback_min_invocations` (default 20) post-promotion runs.
- Post-promotion success rate has dropped by ≥ `rollback_drop_pp`
  (default 10pp) vs the pre-promotion baseline of equal duration.

Rollback action: `prompt_versions.revert_last_promotion(name)`.
Recorded as both an `improvement_queue.jsonl` line (lane:
`auto_rollback`) and an `exec_history.jsonl` row (kind:
`self_improvement.rollback`).

### 4.3 Failure-closed everywhere

Per the [agent rollback survey, content rephrased](https://tianpan.co/blog/2026-04-19-continuous-deployment-ai-models-rollback-signal),
the dominant cause of silent regressions in 2026 is over-eager
fallbacks. We deliberately:

- Catch every step in its own try/except.
- Record every catch as a `failures: [...]` entry on the
  `DaemonReport`. Operator sees the failures in `aria improve status`.
- Never raise.

### 4.4 Disable knobs

```yaml
self_improvement:
  enabled: true
  auto_rollback: true
  rollback_window_days: 7
  rollback_min_invocations: 20
  rollback_drop_pp: 10.0
```

## 5. CLI — `aria improve …`

```
aria improve status      # config + 24h queue summary
aria improve run-once    # trigger a daemon pass
aria improve queue [-n]  # tail improvement_queue.jsonl
```

`aria fetch register <name>` joins `aria fetch status / run-once`.

## 6. Diagnostics

`core/diagnostics/__main__.py` gains `[Self-improvement]` block:

```
── Self-improvement ────────────────────────────────────
enabled        : True
auto_rollback  : True
queue_path     : /home/gamerx/aria/memory/improvement_queue.jsonl
queue (24h)    : gepa=3, runtime_investigate=1
top_skills     : email_triage(2), git_status_aria(1)
last_run       : clusters=4  rollbacks=0  elapsed=0.12s
```

Slots between `[Auto-fetch]` and `[Exec History]`.

## 7. Tests

| Module | Test file | Cases |
|---|---|---|
| Gmail adapter | `tests/test_gmail_adapter.py` | 12 |
| GitHub adapter | `tests/test_github_adapter.py` | 10 |
| Self-improvement daemon | `tests/test_self_improvement_daemon.py` | 9 |
| CLI smoke | `tests/test_phase_f_e_cli.py` | 3 |

Total: 34 new. Existing 280 stay green. Live integration probes
documented but not in the test suite (they require real network +
real OAuth state).

## 8. Risks + mitigations

- **OAuth token expiry on a previously-working account.** Mitigated
  by per-account try/except — daemon continues with the rest.
  Surfaced as a `failures` entry in `aria fetch status`.
- **Gmail history older than 7 days.** Caught (404) and falls back
  to first-run path. We log + advance the watermark so the same
  account doesn't trigger fallback twice.
- **GitHub rate limit on a tier-1 PAT.** Adapter respects
  `X-RateLimit-Reset` and pauses the offending account. Other
  accounts continue.
- **Auto-rollback over-fires on low-volume prompts.** Mitigated by
  `rollback_min_invocations=20` floor — high-traffic prompts only.
- **Daemon writes the queue file when memory fs is full.** All
  writes are wrapped in try/except; failed writes get logged but
  don't crash the run.

## 9. Out of scope

- Calendar / Drive / Notion / Slack / LinkedIn / YouTube / X — each
  needs a separate OAuth scope + operator-side setup. Defer.
- Compaction (Phase C Task 9 carry-over) — operator's call.
- Phone reactivation — deferred per operator instruction.
- Live GEPA / Genesis routing — daemon writes alerts; operator
  invokes `aria gepa --apply <skill>` / `aria evolve <skill>` to
  actually run remediation. Auto-execution is a follow-up phase
  (Phase E.2) that needs more guard-rails (sandboxing, A/B testing,
  human-in-the-loop confirmation for tier-3 skills).
