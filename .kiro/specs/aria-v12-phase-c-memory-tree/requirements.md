# Requirements Document

ARIA v12 — Phase C — Memory Tree, TokenJuice, Auto-fetch

## Introduction

After Phase B (skill folders + verifier contract + trust ladder) and Phase B-EXEC + D-MONOLOGUE (Executive layer + goal stack + inner monologue + personality engine), ARIA can act on its own goals — but those goals are still bootstrapped from `identity.yaml` and from skill failures. The Executive has nowhere to read from when it asks "what's actually happening in Mangesh's life right now?".

Phase C closes that gap. It builds the Memory Tree: a local-first hierarchical Markdown vault that auto-ingests from every connected source on a 20-minute cadence, compresses payloads aggressively before they touch the LLM, and exposes a `retrieve(query, max_tokens)` that walks root → branch → leaf at the right zoom level.

The design grafts the four ideas worth stealing from OpenHuman ([memory-tree.md](https://github.com/tinyhumansai/openhuman/blob/main/gitbooks/features/obsidian-wiki/memory-tree.md)) onto our existing Python core, plus the operational lessons from echovault (FTS5-first tiered search), napkin (4-level progressive disclosure ladder), and A-Mem (Zettelkasten-style auto-linking notes; NeurIPS 2025). All content was rephrased for compliance.

The phase ships:

- `core/memory_tree.py` — Markdown vault under `~/aria/memory/tree/`, three layers (root / branches / leaves), atomic chunk writes, FTS5 + vector tiered search, daily compaction job.
- `core/token_juice.py` — pre-LLM compression pass: HTML → Markdown via trafilatura, email-quote dedupe, URL shortening, JSON minify, multi-byte-safe.
- `services/auto_fetch.py` — daemon, default 20-minute cadence. Fetches incremental delta from each integration in `identity.yaml`, runs through TokenJuice, writes leaves with provenance metadata.
- `core/context_builder.memory_tree_section(query, max_tokens)` — replaces today's `kg_facts_section` as the brain's primary context source.
- Three CLI surfaces: `aria memory list / show / search / compact`, `aria fetch run-once / status`, `aria juice <file>`.
- Diagnostics gains `[Memory Tree]` + `[Auto-fetch]` blocks.

This is the foundation that makes the Executive's tick contextually aware and the Inner Monologue's threshold meaningful — without it, both autonomy loops are guessing.

## Hard constraints

- **Local-first.** Every leaf, every branch summary, every search query stays on disk. No cloud calls. The Memory Tree must work with Ollama down (FTS5-only mode with no embeddings).
- **No new heavy dep.** SQLite + FTS5 (already available), `markdownify` and `trafilatura` (just installed for HTML → MD). No new vector DB — we reuse the existing Mem0/Qdrant for semantic search and keep FTS5 as the primary index.
- **Backward compatibility.** With `memory_tree.enabled=false`, the brain falls back to the v11.1 `kg_facts_section` path byte-identical.
- **Hot-path speed.** Ingest never calls the LLM. Canonicalize → chunk → FTS-index → write leaf must finish in <300ms for a 3kB email.
- **Atomic writes.** A leaf is either fully written (Markdown file + SQLite chunk row + FTS index entry) or fully rolled back. No half-states on crash.
- **Token budget discipline.** `memory_tree_section(query, max_tokens=600)` MUST never exceed `max_tokens`; the walker truncates at the leaf level, not by chopping summaries mid-sentence.
- **Compaction is BATCH priority.** Nightly summary-tree building runs at `Priority.BATCH` through the existing scheduler. Never preempts a real user turn.
- **Operator-readable.** Every leaf is plain Markdown the operator can `vim` or browse in Obsidian. Round-trips back into the brain on the next compaction.

## Glossary

- **Memory Tree** — three-layer hierarchical Markdown vault under `~/aria/memory/tree/`. Replaces today's `kg_facts_section` as the primary context source.
- **Leaf** — atomic ≤3k-token chunk of canonicalized Markdown with provenance front-matter, stored as `~/aria/memory/tree/leaves/<yyyy>/<mm>/<dd>/<source>_<id>.md`. Indexed in SQLite (`memory/memory_tree.db`) with FTS5 + optional vector.
- **Branch** — domain summary, ~500-1500 tokens, hand-tunable Markdown at `~/aria/memory/tree/domains/<domain>/_summary.md`. Built nightly by the brain at BATCH priority over the day's leaves; preserves operator edits.
- **Root** — single ~200-word `~/aria/memory/tree/root.md` summary across all branches. Refreshed nightly.
- **Provenance** — every leaf carries YAML front-matter: `source`, `account`, `kind`, `confidence`, `created_at`, `digest_sha256`, `evidence_links: []`.
- **TokenJuice** — pre-LLM compression: HTML → Markdown, email-quote dedupe, URL shortening, JSON minify, multi-byte safe. Per-source rule overlays via `compress:` block in SKILL.md.
- **Auto-fetch** — `services/auto_fetch.py` daemon. 20-minute default cadence, battery-aware on phone (deferred), quiet hours respected (default 02:00-06:00).
- **Tiered search** — FTS5 first (echovault pattern); only embed the query when lexical evidence is weak (<3 strong matches). Saves the 5-20s embedding hit on most queries.
- **Compaction** — nightly daemon that walks the day's leaves per domain, asks the brain to fold them into the branch summary, then refreshes the root. Idempotent — operator edits to branch/root summaries are preserved (LLM proposes a *patch* against the current branch, not a rewrite).
- **Operator** — Mangesh, the user of this ARIA instance.

## Requirements

### Requirement 1: Memory Tree on-disk layout + SQLite index

**User Story:** As ARIA's brain and Executive, I want a deterministic on-disk structure I can read and write atomically so leaves never half-land and the operator can always open the vault in Obsidian.

#### Acceptance Criteria

1. THE FILESYSTEM LAYOUT under `~/aria/memory/tree/` SHALL be exactly:
   - `root.md` — global summary, plain Markdown.
   - `domains/<domain>/_summary.md` — branch summary per domain.
   - `domains/<domain>/<doc>.md` — operator-curated long-form (round-trips into branch on next compaction).
   - `leaves/<yyyy>/<mm>/<dd>/<source>_<digest12>.md` — atomic leaf chunks with YAML front-matter.
2. THE SQLITE INDEX at `~/aria/memory/memory_tree.db` SHALL hold tables: `chunks(id, path, source, account, kind, domain, confidence, created_at, digest_sha256, lifecycle_status, ...)`, `chunks_fts` (FTS5 virtual over title+body+tags), and `embeddings(chunk_id, model, dim, vector)` (only populated when the embedding provider runs).
3. EVERY LEAF WRITE SHALL be atomic: write `<path>.tmp`, fsync, rename, then INSERT into `chunks` + `chunks_fts` in one transaction. ON CRASH the post-rename `.md` file is the source of truth and the index is rebuilt by `aria memory reindex`.
4. CHUNK IDS SHALL be content-addressed (`sha256(canonical_markdown)[:12]`) so re-ingesting the same payload is a no-op.
5. EVERY LEAF SHALL carry the YAML front-matter: `source`, `account?`, `kind`, `domain`, `confidence`, `created_at`, `digest_sha256`, `evidence_links: []`, `tags: []`. Operator-added keys SHALL be preserved across compaction.
6. `aria memory reindex` SHALL rebuild `chunks` + `chunks_fts` + `embeddings` from disk by walking `leaves/` so the operator can recover from any index corruption.

### Requirement 2: TokenJuice compression layer

**User Story:** As an operator with 12 mail accounts and 4 GitHub accounts, I want auto-fetch payloads compressed aggressively before they hit the LLM so my context window isn't burned on email signatures and HTML chrome.

#### Acceptance Criteria

1. `core/token_juice.py` SHALL expose `compress(payload: str, *, kind: str, rules: dict | None = None) -> CompressedPayload` returning `{markdown: str, original_chars: int, compressed_chars: int, ratio: float, notes: list[str]}`.
2. THE PIPELINE SHALL apply, in order: HTML → Markdown via `trafilatura.extract(output_format="markdown", favor_precision=True)` (fallback to `markdownify` when trafilatura returns empty), email-quote dedupe (drop `>` levels deeper than 2), URL shortening (replace long URLs with `[link-N]` and append a footer mapping), JSON minification on detected JSON blocks, line-collapse for repeated identical lines.
3. MULTI-BYTE TEXT (devanagari, CJK, emoji) SHALL be preserved grapheme-by-grapheme. ASCII-only assumptions SHALL not appear anywhere.
4. PER-SKILL RULE OVERLAYS SHALL be honoured: a skill's SKILL.md `compress:` frontmatter (e.g. `{ email_quote_dedupe: true, url_shorten: true }`) overrides the defaults via the `rules` argument.
5. ON ANY EXCEPTION, THE PIPELINE SHALL return the original payload unchanged with `notes: ["compression skipped: <reason>"]` — failure-closed, never blocks ingest.
6. TARGET REDUCTION ON A 6KB HTML EMAIL SHALL be ≥ 50%. Asserted by a fixture-based unit test against a captured marketing email.

### Requirement 3: Tiered FTS5 + vector search (echovault pattern)

**User Story:** As ARIA's brain, I want to retrieve relevant memory without paying a 5-20s embedding latency on every prompt — most of my queries are factual and lexical evidence is enough.

#### Acceptance Criteria

1. `MemoryTree.search(query, *, limit=5, domain=None, since=None) -> list[ChunkHit]` SHALL run FTS5 first against `chunks_fts`.
2. WHEN at least `min_strong_matches` (default 3) results have FTS score ≥ 0.15 (post-normalization), THE FUNCTION SHALL return them without embedding the query.
3. WHEN FTS evidence is weak (<3 strong matches), THE FUNCTION SHALL embed the query (when an embedding provider is configured), run `vector_search`, and merge with weights `fts=0.3, vec=0.7` (echovault default).
4. WHEN the embedding provider is unavailable (Ollama down, model missing), THE FUNCTION SHALL gracefully degrade to FTS-only and log once at INFO.
5. TYPE-SAFE FILTERS SHALL be supported: `domain`, `source`, `account`, `since: datetime | None`, `kind`. Implemented via a parameterized SQL builder, not string concat.
6. AN INTEGRATION TEST SHALL feed 50 fixture leaves (10 per domain), run "send an email" / "github PR" / "calendar tomorrow" queries, and assert the top-1 result comes from the right domain.

### Requirement 4: Memory Tree retrieval for the brain

**User Story:** As the brain at every turn, I want a single function call that walks the tree at the right zoom and returns ≤N tokens of context — root summary if relevant, branch summaries if relevant, leaf bodies only when the query is concrete.

#### Acceptance Criteria

1. `MemoryTree.retrieve(query: str, *, max_tokens: int = 600) -> str` SHALL return a single Markdown block of ≤ `max_tokens` (estimated as `chars / 4`).
2. THE WALKER SHALL pull the root summary first (≤200 tokens), then up to 3 branch summaries that match the query (≤ 1k tokens each, truncated to fit budget), then up to 5 leaves from `MemoryTree.search(query, limit=5)`. Leaves SHALL be inserted only when the remaining budget is ≥ 200 tokens.
3. ON BUDGET EXHAUSTION, THE WALKER SHALL stop at the layer boundary — never chop summaries mid-sentence.
4. `core/context_builder.memory_tree_section(query, max_tokens)` SHALL be added and SHALL replace `kg_facts_section` as the primary context source. KG facts SHALL still be appended below the tree block (atomic facts complement narrative summaries; they don't compete).
5. WHEN `memory_tree.enabled=false` in `config.yaml`, `memory_tree_section` SHALL return an empty string and the brain SHALL fall back to `kg_facts_section` byte-identical.
6. EVERY RETRIEVE CALL SHALL be cheap (<50ms p50 against a 10k-leaf index) — no LLM call.

### Requirement 5: Auto-fetch daemon (Time + Change triggers)

**User Story:** As the operator, I want my email / GitHub / calendar context already loaded into the Memory Tree before I ask, so the Executive's first tick of the day already has signal.

#### Acceptance Criteria

1. `services/auto_fetch.py` SHALL expose `class AutoFetcher` with `start()`, `stop()`, `run_once(source: str | None = None) -> FetchReport` methods.
2. THE DAEMON SHALL fetch every source declared in `identity.yaml`'s `auto_fetch:` block on the cadence specified by each source (default 20 minutes).
3. `run_once` SHALL fetch incremental delta only — every source adapter MUST track its own watermark (Gmail historyId, GitHub last-event-id, etc.) in `~/aria/memory/auto_fetch_watermarks.json`.
4. EACH FETCHED ITEM SHALL flow through `TokenJuice.compress(...)` then `MemoryTree.add_leaf(...)`, with the source's domain assignment driven by the integration's SKILL.md `domain:` frontmatter (default: `domains/communications/<source>`).
5. QUIET HOURS SHALL be respected: by default no fetches between 02:00 and 06:00 local time (operator-tunable in `config.yaml`).
6. ON FETCH FAILURE FROM A SOURCE, THE OTHER SOURCES SHALL still be attempted, the failure SHALL be logged with the source and `failure_tag`, and the watermark SHALL not advance.
7. THE DAEMON SHALL emit `Executive.on_memory_tree_leaf_added(path)` for every new leaf so the Executive's Change-trigger surface stays wired.

### Requirement 6: Compaction (sleep-time consolidation seed)

**User Story:** As the operator, I want raw leaves folded into branch summaries every night so the brain reads compressed narrative, not 200 individual emails.

#### Acceptance Criteria

1. `services/auto_fetch.py` (or a sibling daemon) SHALL run a compaction pass at `compaction.time` (default 02:30 local).
2. FOR EACH DOMAIN with new leaves since the last compaction, THE COMPACTOR SHALL ask the brain at `Priority.BATCH` to produce a *patch* against the current branch summary — not a rewrite — so operator edits survive.
3. THE PATCH SHALL be applied via a 3-way merge: brain proposes additions/edits, operator's existing prose is preserved unless the patch explicitly replaces a line.
4. AFTER ALL BRANCHES ARE COMPACTED, THE ROOT SUMMARY SHALL be regenerated by the brain reading only the branch summaries (not the leaves) — keeps the call cheap.
5. EVERY COMPACTION RUN SHALL append a row to `~/aria/memory/compaction_log.jsonl` with `{started_at, domains_touched, leaves_summarized, brain_calls, elapsed_s}`.
6. WHEN THE BRAIN IS UNAVAILABLE, COMPACTION SHALL skip cleanly with a logged reason and the next run picks up where it left off (idempotent on the leaf set).

### Requirement 7: CLI + diagnostics surface

**User Story:** As the operator, I want to inspect, force, and audit the Memory Tree from the terminal — not by reading SQLite by hand.

#### Acceptance Criteria

1. `aria memory list [--domain <d>] [--since <ts>] [--limit N]` SHALL print recent leaves (one line per leaf: timestamp, domain, source, title, digest).
2. `aria memory show <id-or-path>` SHALL print one leaf with frontmatter + body.
3. `aria memory search <query> [--limit N]` SHALL run the tiered search and print top-N hits with score + path.
4. `aria memory compact [--dry-run] [--domain <d>]` SHALL force the compaction pass; `--dry-run` prints the planned patches without applying.
5. `aria memory reindex` SHALL rebuild the FTS5 + embeddings tables from disk.
6. `aria fetch run-once [--source <s>]` SHALL force-trigger an auto-fetch pass.
7. `aria fetch status` SHALL print: enabled, cadence, last-run per source, watermarks, last-failure tags.
8. `aria juice <file-or-stdin>` SHALL print the TokenJuice compression preview (original chars, compressed chars, ratio, notes).
9. `aria diagnostics` SHALL gain `[Memory Tree]` (leaf count by domain, root-summary mtime, last-compaction) and `[Auto-fetch]` (sources, last-run, last-error) blocks.

### Requirement 8: Configuration surface

**User Story:** As the operator, I want to tune cadence, quiet hours, compression rules, and the FTS-vs-vector mix without editing Python.

#### Acceptance Criteria

1. `config.yaml` SHALL accept a top-level `memory_tree:` block:

   ```yaml
   memory_tree:
     enabled: true
     vault_path: "~/aria/memory/tree"
     db_path: "~/aria/memory/memory_tree.db"
     retrieve:
       max_tokens: 600
       min_strong_matches: 3
       fts_weight: 0.3
       vec_weight: 0.7
     compaction:
       enabled: true
       time: "02:30"
       timezone: "Asia/Kolkata"
   ```
2. `config.yaml` SHALL accept a top-level `auto_fetch:` block:

   ```yaml
   auto_fetch:
     enabled: false             # off by default until operator opts in
     default_cadence_minutes: 20
     quiet_hours: ["02:00", "06:00"]
     sources: {}                # populated per-integration as F lands
   ```
3. `config.yaml` SHALL accept a top-level `token_juice:` block with default per-kind rules: `email`, `html`, `markdown`, `json`. Operators may override per-skill via SKILL.md frontmatter.
4. UNKNOWN keys SHALL be tolerated (Pydantic `extra="allow"`) for forward compatibility.

### Requirement 9: No regression in earlier phases

**User Story:** As the operator, I require the Phase C landing leaves every test green and every existing user-facing behaviour unchanged unless the Memory Tree is explicitly enabled.

#### Acceptance Criteria

1. THE FULL `./bin/aria test` SUITE SHALL pass after this phase (≥ 197 tests).
2. WITH `memory_tree.enabled=false` AND `auto_fetch.enabled=false`, the brain SHALL behave byte-for-byte identically to its post-Phase-BE+DM state.
3. THE AUTO-FETCH DAEMON SHALL boot lazily on first use (`aria fetch run-once` or `AutoFetcher.start()`); it SHALL NOT block `router.py` startup.
