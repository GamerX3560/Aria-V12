# Implementation Plan: ARIA v12 — Phase C — Memory Tree, TokenJuice, Auto-fetch

## Overview

12 tasks across four sub-phases. **Foundation shipped 2026-05-31** (TokenJuice + Memory Tree storage + tiered search + retrieve walker + Auto-fetch daemon). Compaction (Task 9) deferred — the build needs ≥1 night of leaves to test against, so it's a v12.x follow-up rather than blocking the rest of v12.0.

Status (2026-05-31): **11 of 12 tasks complete**, 249 / 249 tests passing.

## Notes

- Hot path (canonicalize → chunk → fast_score → write → enqueue) NEVER calls the LLM.
- Compaction will run at `Priority.BATCH` through the existing scheduler when it lands.
- The on-disk Markdown is the source of truth; SQLite is a derived index that `aria memory reindex` rebuilds.
- Tests exercise full SQLite + filesystem roundtrips under `TemporaryDirectory`. No Ollama in the unit suite.
- Each task references its requirement (`R1.1` = Requirement 1, AC 1).
- Smoke-test hook fires after each task (`pytest test_aria.py -x -q`).

## Tasks

### Phase C.1 — TokenJuice

- [x] 1. **TokenJuice compression layer**
  - File: `core/token_juice.py` (new)
  - `compress(payload, *, kind, rules=None) -> CompressedPayload`. Pipeline: trafilatura HTML → MD (fallback markdownify, ordered correctly per `kind="email"` so URLs survive) → email-quote dedupe → URL shortening → JSON minify → line-collapse + table-scaffolding strip. Multi-byte safe. Failure-closed.
  - `JuiceRules` Pydantic model with `url_footer` knob (drops the long-URL footer for `kind="email"` to maximize compression in the brain context).
  - _Requirements: R2.1, R2.2, R2.3, R2.4, R2.5_
  - **Done.** 15 tests pass; ≥50% reduction on the captured marketing email.

- [x] 2. **TokenJuice tests**
  - File: `tests/test_token_juice.py` (new)
  - Each pipeline stage isolated, multi-byte preservation, failure-closed path, ≥50% reduction on the captured 6 kB email, dedupe-of-identical-URLs check.
  - _Requirements: R2.6_
  - **Done.** 15 cases.

### Phase C.2 — Memory Tree foundation

- [x] 3. **Memory Tree storage core**
  - File: `core/memory_tree.py` (new)
  - `LeafFrontmatter`, `ChunkHit`, `LifecycleStatus`. SQLite schema (chunks, chunks_fts, embeddings, auto_fetch_watermarks). Atomic `add_leaf` (tmp→fsync→rename + SQL transaction with on-failure on-disk rollback), `get_leaf`, `list_leaves`, `get_branch_summary`, `get_root`, `stats`.
  - Singleton `get_tree()`.
  - _Requirements: R1.1, R1.2, R1.3, R1.4, R1.5_
  - **Done.**

- [x] 4. **Memory Tree tests — write + integrity**
  - File: `tests/test_memory_tree.py`
  - Atomic write, dedupe by digest, force-replace, rollback on SQL failure, list-by-domain, get-leaf round-trip, stats, reindex from disk (including malformed-skip).
  - _Requirements: R1.4, R1.6_
  - **Done.** 15 cases.

### Phase C.3 — Tiered search + retrieve

- [x] 5. **Tiered FTS5 + vector search**
  - File: `core/memory_tree.py` extension — `search()`, `_fts_search`, `_merge_results`, `_build_fts_query`
  - Lifted echovault's pattern with attribution comments: FTS-first, embed only when strong matches < 3, hybrid merge weights (`fts=0.3, vec=0.7`).
  - Filters: `domain`, `source`, `kind`, `since`. Graceful degrade when embedding provider unavailable (logged once at INFO, not per-query).
  - _Requirements: R3.1, R3.2, R3.3, R3.4, R3.5_
  - **Done.**

- [x] 6. **`retrieve` walker (root → branch → leaf)**
  - File: `core/memory_tree.py` extension — `retrieve()`
  - Walks root summary → up to 3 branch summaries by keyword overlap → up to 5 leaves via tiered search. Token budget enforcement; truncates at paragraph or sentence boundaries, never mid-word.
  - File: `core/context_builder.py` extension — `memory_tree_section(user_message, max_tokens)`. Returns `""` when disabled so the v11 fallback runs untouched.
  - _Requirements: R4.1, R4.2, R4.3, R4.4, R4.5, R4.6_
  - **Done.**

- [x] 7. **Search + retrieve tests**
  - Files: `tests/test_memory_tree_search.py`, `tests/test_memory_tree_retrieve.py`
  - 10 fixture leaves across 5 domains. Email/github/calendar/aria-v12/papers query routing, FTS query builder safety, embed skip on strong-FTS, filters by domain/source, empty-query returns recent, no-match returns empty.
  - 6 retrieve cases: zero-budget, token-budget honoured, root layer present, layer ordering by query, empty tree.
  - _Requirements: R3.6, R4.1, R4.3_
  - **Done.** 16 cases (10 search + 6 retrieve).

### Phase C.4 — Auto-fetch + compaction + CLI + diagnostics

- [x] 8. **Auto-fetch daemon**
  - File: `services/auto_fetch.py` (new)
  - `AutoFetcher.start / stop / run_once / register / status`. Watermark store at `~/aria/memory/auto_fetch_watermarks.json` (atomic rename writes). Quiet-hours respected (default 02:00-06:00 local, configurable). Failure isolation per source via `_classify_failure` (`auth` / `timeout` / `network` / `runtime_error`).
  - Built-in `LocalDirectoryAdapter` watching `~/aria/vault/inbox/`, archives processed files to `_archived/<yyyy>/<mm>/<dd>/`.
  - Optional `leaf_callback` so `Executive.on_memory_tree_leaf_added(path, domain)` can be wired in by the runtime.
  - _Requirements: R5.1, R5.2, R5.3, R5.4, R5.5, R5.6, R5.7_
  - **Done.** 6 tests pass (ingest, failure isolation, quiet hours, callback, inbox round-trip, status).

- [ ] 9. **Compaction**
  - File: `services/auto_fetch.py` extension — `compact()` method (or sibling daemon if simpler)
  - Per domain: brain @BATCH proposes a patch against `_summary.md`; 3-way merge preserves operator prose. Root regenerated from branches.
  - Append to `~/aria/memory/compaction_log.jsonl`.
  - _Requirements: R6.1, R6.2, R6.3, R6.4, R6.5, R6.6_
  - **Deferred.** Compaction needs ≥1 night of leaves to test against in real life. The shape of the patch-vs-rewrite call is settled in `design.md` § 6; landing the implementation here without leaves to feed it would be premature. Tracked in `roadmap.md`.

- [ ] 10. **Auto-fetch + compaction tests**
  - Files: `tests/test_auto_fetch.py` (done), `tests/test_compaction.py` (deferred with Task 9).
  - _Requirements: R5.5, R5.6, R5.7, R6.3, R6.6_
  - **Auto-fetch portion done.** Compaction tests follow Task 9.

- [x] 11. **CLI + diagnostics + steering**
  - Files: `core/memory_tree_cli.py`, `core/auto_fetch_cli.py`, `core/token_juice_cli.py` (new). `bin/aria` extensions for `memory`, `fetch`, `juice`.
  - `core/diagnostics/__main__.py` — `[Memory Tree]` + `[Auto-fetch]` blocks added.
  - `.kiro/steering/02-architecture-map.md` + `06-known-gotchas.md` — full Phase C section, atomic-write rule, quiet-hours, operator-prose preservation rule.
  - _Requirements: R7.1-R7.9_
  - **Done.**

- [x] 12. **Backward-compat + closeout**
  - With `memory_tree.enabled=false`, `memory_tree_section(...)` returns `""` so the brain's prompt assembly behaves byte-identical to the post-Phase-BE+DM state.
  - Full unit suite green: **249 / 249 tests** (243 prior + 6 auto-fetch).
  - _Requirements: R8, R9_
  - **Done.**

## Task Dependency Graph

```json
{
  "waves": [
    {
      "name": "C.1 TokenJuice",
      "tasks": [1, 2],
      "rationale": "Independent. Lands first; auto-fetch and any future ingest path will use it."
    },
    {
      "name": "C.2 Memory Tree foundation",
      "tasks": [3, 4],
      "rationale": "Storage core + atomic-write tests. Must land before search/retrieve."
    },
    {
      "name": "C.3 Search + retrieve",
      "tasks": [5, 6, 7],
      "rationale": "Search depends on the storage core. retrieve depends on search."
    },
    {
      "name": "C.4 Auto-fetch + compaction + closeout",
      "tasks": [8, 9, 10, 11, 12],
      "rationale": "Auto-fetch needs tree.add_leaf + token_juice. Compaction (deferred) needs branch summaries + brain @BATCH."
    }
  ],
  "criticalPath": [1, 3, 5, 6, 8, 12],
  "parallelizable": [2, 4, 7, 11]
}
```
