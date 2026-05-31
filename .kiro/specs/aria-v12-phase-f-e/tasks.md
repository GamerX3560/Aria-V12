# Implementation Plan: ARIA v12 Phase F + E

## Overview

11 sequenced tasks across two sub-phases. Phase F (Gmail + GitHub
integrations) lands first; Phase E (self-improvement daemon)
consumes the failure signal F produces.

No new pip dep. All integrations use credentials already filed in
the operator's vault (`identity.yaml` for tokens, `vault/token_*.json`
for Gmail OAuth refresh tokens).

## Notes

- Calendar / Drive / Notion / Slack / LinkedIn deferred — operator
  hasn't granted those OAuth scopes yet.
- All daemon steps are failure-closed. The daemon never crashes.
- Auto-rollback fires on ≥10pp success-rate drop after 20+ post-
  promotion invocations. Conservative by design.

## Tasks

### F.1 — Gmail adapter

- [x] 1. **`core/integrations/__init__.py` package init**
  - Lazy `build_gmail_adapter()` and `build_github_adapter()`
    factories.
  - _Requirements: R1, R2_

- [x] 2. **`core/integrations/gmail_adapter.py`**
  - `GmailAdapter` (dataclass, implements `SourceAdapter`).
  - Per-account state encoded as base64 JSON blob in the single
    `gmail` watermark slot.
  - First-run path uses `users.messages.list(maxResults=N, q="in:inbox")`.
  - Incremental path uses `users.history.list(startHistoryId=...)`.
  - 404 fallback to first-run path.
  - Filter rules drop noisy senders / empty bodies but still advance
    the watermark.
  - _Requirements: R1.1-R1.6_
  - **Done.**

- [x] 3. **Gmail adapter tests**
  - File: `tests/test_gmail_adapter.py` — 12 cases.
    - Identity loader: skips no-token accounts, missing identity.
    - Watermark blob: encode/decode round trip, corrupt input, empty.
    - Filter rules: noreply + empty subject, security alert, real
      email passes, empty body.
    - Body extract: simple text part.
    - End-to-end fetch: first run + history 404 fallback.
  - _Requirements: R5.3_
  - **Done.** 12/12 passing.

### F.2 — GitHub events adapter

- [x] 4. **`core/integrations/github_adapter.py`**
  - `GitHubAdapter` (dataclass, implements `SourceAdapter`).
  - Stdlib + `httpx`. ETag conditional polling. `X-Poll-Interval`
    obedience. Rate-limit handling.
  - 7 event types rendered to Markdown, unknown falls back to JSON.
  - _Requirements: R2.1-R2.4_
  - **Done.**

- [x] 5. **GitHub adapter tests**
  - File: `tests/test_github_adapter.py` — 10 cases.
    - Identity loader: skips FILL_IN / no-token entries.
    - Watermark blob round trip.
    - Event renderers: PushEvent, PullRequestEvent, unknown.
    - End-to-end: 200 emits leaves + ETag, 304 emits nothing,
      dedupe against last_event_id, 403 rate-limit, network error.
  - _Requirements: R5.3_
  - **Done.** 10/10 passing.

### F.3 — Auto-fetch CLI extension

- [x] 6. **`aria fetch register <name>`**
  - File: `core/auto_fetch_cli.py` extension.
  - Names: `gmail`, `github`, `local`.
  - Idempotent.
  - _Requirements: R4.1, R4.2_
  - **Done.**

### E.1 — Self-improvement daemon

- [x] 7. **`services/self_improvement_daemon.py`**
  - `SelfImprovementDaemon.run_once()`.
  - 6-tag failure routing.
  - Cluster digest dedupe within 24h.
  - Auto-rollback with conservative threshold (≥10pp drop, ≥20
    invocations, within 7-day window).
  - Singleton via `get_daemon()`.
  - _Requirements: R3.1-R3.5_
  - **Done.**

- [x] 8. **Daemon tests**
  - File: `tests/test_self_improvement_daemon.py` — 9 cases.
    - Clustering: groups by skill+tag, 24h dedupe.
    - Routing: six tags route to lanes.
    - Auto-rollback: fires on threshold breach, skipped below
      min invocations.
    - Disabled config: skips with reason.
    - Failure-closed: bad metrics doesn't crash the daemon.
    - Cluster digest stability + lane fallback.
  - _Requirements: R5.3_
  - **Done.** 9/9 passing.

### E.2 — CLI + diagnostics

- [x] 9. **`aria improve` CLI**
  - File: `core/self_improvement_cli.py` (new).
  - `improve status` / `improve run-once` / `improve queue [-n]`.
  - File: `bin/aria` extension.
  - _Requirements: R4.3, R4.4_
  - **Done.**

- [x] 10. **Diagnostics + steering**
  - `core/diagnostics/__main__.py` — `[Self-improvement]` block.
  - `.kiro/steering/02-architecture-map.md` + `06-known-gotchas.md`
    updated.
  - _Requirements: R5.4_
  - **Done.**

### Closeout

- [x] 11. **Full test pass**
  - `./bin/aria test` — **314 / 314 passing** (was 280; +34 from
    Phase F+E).
  - Live probes: 12 Gmail accounts + 2 GitHub accounts discovered
    from operator's vault. Live GitHub events call returns HTTP 200
    with real events + ETag.
  - **Done.**

## Task Dependency Graph

```json
{
  "waves": [
    {
      "name": "F Foundation",
      "tasks": [1],
      "rationale": "Package init unblocks both adapters."
    },
    {
      "name": "F Adapters",
      "tasks": [2, 3, 4, 5, 6],
      "rationale": "Gmail + GitHub adapters in parallel; CLI register depends on both."
    },
    {
      "name": "E Daemon",
      "tasks": [7, 8],
      "rationale": "Daemon depends on skill_metrics + prompt_versions APIs already shipped."
    },
    {
      "name": "Closeout",
      "tasks": [9, 10, 11],
      "rationale": "CLI, diagnostics, full test pass."
    }
  ],
  "criticalPath": [1, 2, 4, 7, 11],
  "parallelizable": [3, 5, 6, 8, 9, 10]
}
```
