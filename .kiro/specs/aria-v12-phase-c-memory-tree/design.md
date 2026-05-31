# Design Document

ARIA v12 — Phase C — Memory Tree, TokenJuice, Auto-fetch

## Overview

Phase C wires three pieces that the Executive (Phase B-EXEC) and Inner Monologue (Phase D-MONOLOGUE) need to feel anchored in real life:

1. **Memory Tree** — the local-first hierarchical Markdown vault. Three layers (root / branches / leaves). SQLite + FTS5 index alongside the on-disk Markdown so the operator can `vim` any leaf and the brain can search at <50ms p50.
2. **TokenJuice** — the pre-LLM compression layer. Runs before LLMLingua-2 (which we already have). Targets ≥50% reduction on raw HTML email and ≥70% on JSON tool output.
3. **Auto-fetch** — the 20-minute daemon that pulls incremental deltas from connected integrations, compresses through TokenJuice, and lands leaves with provenance.

Architecture is grounded in **four** prior-art references (cloned + read into `reference_repos/`):

* **OpenHuman** ([memory-tree.md](https://github.com/tinyhumansai/openhuman/blob/main/gitbooks/features/obsidian-wiki/memory-tree.md)) — the canonicalize → chunk → fast_score → admit/drop → buffer → seal pipeline. We adopt the *shape* but skip the L0/L1/L2 cascade for v12.0; we'll evolve into it once the simple branch-summary-per-domain model needs more zoom levels.
* **echovault** ([mraza007/echovault](https://github.com/mraza007/echovault)) — the FTS5-first tiered search pattern. Direct lift of `tiered_search`, `merge_results`, `adjust_result_scores` with attribution. Saves us the 5-20s embedding latency on most queries.
* **napkin** ([Michaelliv/napkin](https://github.com/Michaelliv/napkin)) — the 4-level progressive disclosure ladder (`NAPKIN.md → overview → search → read`). Same shape as `root → branch → leaf` but with explicit token budgets per layer.
* **A-Mem** (NeurIPS 2025) ([WujiangXu/A-mem](https://github.com/WujiangXu/A-mem)) — Zettelkasten-style auto-linking. We don't auto-link in v12.0 (overkill for the foundation); we keep the `evidence_links: []` slot in frontmatter so we can layer it in v12.x without a schema migration.

All cited content was rephrased for compliance. None of the third-party code is forked or shipped — patterns inform our Python implementation.

## Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│   Auto-fetch daemon (20 min cadence, BATCH priority for compaction)  │
│         services/auto_fetch.py                                       │
└──────────┬───────────────────────────────────────────────────────────┘
           │ per integration (gmail, github, calendar, …)
           │
   ┌───────▼─────────────────────────────────────────┐
   │  Source adapter (in skills/integrations/<name>) │
   │  emits raw payloads + watermark advances        │
   └───────┬─────────────────────────────────────────┘
           │
   ┌───────▼─────────────────────────────────────────┐
   │  TokenJuice                                      │
   │  - HTML → MD via trafilatura (fallback markdownify) │
   │  - email-quote dedupe                            │
   │  - URL shortening                                │
   │  - JSON minify, line-collapse                    │
   └───────┬─────────────────────────────────────────┘
           │
   ┌───────▼─────────────────────────────────────────┐
   │  MemoryTree.add_leaf(payload, source, kind, …)   │
   │  - canonicalize (frontmatter + body)             │
   │  - digest_sha256[:12] = chunk_id                 │
   │  - atomic: write .tmp → fsync → rename           │
   │  - SQLite tx: INSERT chunks + chunks_fts         │
   │  - emit Executive.on_memory_tree_leaf_added(...) │
   └───────┬─────────────────────────────────────────┘
           │
   ┌───────▼─────────────────────────────────────────┐
   │  ~/aria/memory/tree/                              │
   │  ├── root.md                                     │
   │  ├── domains/<d>/_summary.md                     │
   │  └── leaves/<yyyy>/<mm>/<dd>/<source>_<id>.md    │
   │                                                  │
   │  ~/aria/memory/memory_tree.db                    │
   │  ├── chunks                                      │
   │  ├── chunks_fts (FTS5)                           │
   │  └── embeddings (lazy, when Ollama up)           │
   └─────────────────────────────────────────────────┘

   At brain turn time:
   ┌──────────────────────────────────────────────────────────────────┐
   │  context_builder.memory_tree_section(query, max_tokens=600)      │
   │     → MemoryTree.retrieve(query, max_tokens)                     │
   │        - read root.md                                            │
   │        - select up to 3 relevant branch summaries                │
   │        - tiered_search(query) → top 5 leaves                     │
   │        - assemble at ≤ max_tokens, never chop summaries mid-sentence
   └──────────────────────────────────────────────────────────────────┘

   At 02:30 local:
   ┌──────────────────────────────────────────────────────────────────┐
   │  Compactor                                                       │
   │  - per domain with new leaves: brain @BATCH proposes a patch     │
   │    against the current _summary.md (3-way merge so operator      │
   │    edits survive)                                                │
   │  - root.md regenerated from branch summaries (cheap)             │
   │  - log to ~/aria/memory/compaction_log.jsonl                     │
   └──────────────────────────────────────────────────────────────────┘
```

## Components and Interfaces

### `core/memory_tree.py` — the vault + index

```python
class LifecycleStatus(str, Enum):
    PENDING_EXTRACTION = "pending_extraction"
    ADMITTED = "admitted"
    DROPPED = "dropped"
    BUFFERED = "buffered"           # reserved for future L0 cascade
    SEALED = "sealed"               # reserved for future L0 cascade

class LeafFrontmatter(BaseModel):
    """YAML frontmatter every leaf carries. operator-extensible."""
    source: str
    account: Optional[str] = None
    kind: str = "note"               # email | github_event | calendar | note | ...
    domain: str = "general"          # 'communications/email/work', 'work/projects/aria-v12', ...
    confidence: float = 0.5
    created_at: datetime
    digest_sha256: str               # 12-hex
    tags: list[str] = []
    evidence_links: list[str] = []   # reserved for A-Mem-style auto-linking
    title: Optional[str] = None      # extracted heading or first non-empty line

class ChunkHit(BaseModel):
    chunk_id: str
    path: Path
    title: str
    domain: str
    source: str
    score: float
    score_source: Literal["fts", "vector", "hybrid"]
    excerpt: str

class MemoryTree:
    def __init__(self, *, vault_path, db_path, embedding_provider=None, config=None): ...
    def add_leaf(
        self,
        body: str,
        *,
        source: str,
        kind: str = "note",
        domain: str = "general",
        account: Optional[str] = None,
        confidence: float = 0.5,
        tags: Optional[list[str]] = None,
        title: Optional[str] = None,
        evidence_links: Optional[list[str]] = None,
        force: bool = False,            # bypass dedupe
    ) -> Path:
        """Atomic write: tmp → fsync → rename + SQLite tx."""

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        domain: Optional[str] = None,
        source: Optional[str] = None,
        kind: Optional[str] = None,
        since: Optional[datetime] = None,
    ) -> list[ChunkHit]: ...

    def retrieve(self, query: str, *, max_tokens: int = 600) -> str: ...

    def list_leaves(self, *, domain=None, since=None, limit=50) -> list[LeafFrontmatter]: ...
    def get_leaf(self, chunk_id: str) -> Optional[tuple[LeafFrontmatter, str]]: ...
    def get_branch_summary(self, domain: str) -> Optional[str]: ...
    def get_root(self) -> str: ...

    def reindex(self) -> dict: ...        # rebuild FTS + embeddings from disk
    def stats(self) -> dict: ...          # leaf count by domain, last compaction, etc.

def get_tree() -> MemoryTree: ...
```

### `core/token_juice.py` — pre-LLM compression

```python
class CompressedPayload(BaseModel):
    markdown: str
    original_chars: int
    compressed_chars: int
    ratio: float
    notes: list[str] = []

class JuiceRules(BaseModel):
    """Per-skill / per-source rule overlay; defaults from config.yaml `token_juice:`."""
    html_to_markdown: bool = True
    email_quote_dedupe: bool = True
    quote_max_depth: int = 2
    url_shorten: bool = True
    json_minify: bool = True
    collapse_repeated_lines: bool = True
    multibyte_safe: bool = True

def compress(
    payload: str,
    *,
    kind: str = "html",      # html | markdown | json | email | code
    rules: Optional[JuiceRules] = None,
) -> CompressedPayload: ...
```

Pipeline order matters: HTML → MD first, then quote dedupe (operates on MD), then URL shortening (regex), then JSON minify, then line-collapse. Any exception → original unchanged with a `notes:` entry — failure-closed.

### `services/auto_fetch.py` — the daemon

```python
class FetchReport(BaseModel):
    started_at: datetime
    elapsed_s: float
    sources_attempted: int
    leaves_added: int
    failures: list[dict]              # [{source, failure_tag, error}]
    skipped_quiet_hours: bool
    watermarks_advanced: int

class SourceAdapter(Protocol):
    name: str
    domain: str
    cadence_minutes: int
    async def fetch(self, watermark: dict) -> AsyncIterator[FetchedItem]: ...
    def serialize_watermark(self, watermark: dict) -> str: ...

class AutoFetcher:
    def __init__(self, *, config, tree, juice, scheduler, executive=None): ...
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def run_once(self, *, source: Optional[str] = None) -> FetchReport: ...
    def status(self) -> dict: ...
    def register(self, adapter: SourceAdapter) -> None: ...

def get_fetcher() -> AutoFetcher: ...
```

For Phase C we ship the registry + a single `LocalDirectoryAdapter` (watches `vault/inbox/`) so the loop is exercisable end-to-end without touching real Gmail / GitHub. Native Gmail / GitHub adapters land in Phase F (existing roadmap entry).

### `core/context_builder.memory_tree_section`

```python
def memory_tree_section(
    user_message: str,
    max_tokens: int = 600,
) -> str:
    """Replaces kg_facts_section as the brain's primary context source.

    Returns an empty string when memory_tree.enabled=false so the brain
    falls back to kg_facts_section (v11.1 behaviour) byte-identical.
    """
```

### CLI

`bin/aria`:
- `aria memory list / show / search / compact / reindex` → `core/memory_tree_cli.py`
- `aria fetch run-once / status` → `core/auto_fetch_cli.py`
- `aria juice <file>` → `core/token_juice_cli.py`

### Diagnostics

`core/diagnostics/__main__.py` adds `probe_memory_tree` and `probe_auto_fetch` blocks. Lightweight — counts leaves by domain, prints last compaction time, last fetch report summary.

## Data Models

```python
# Pydantic schemas (above) plus the SQLite tables:

CREATE TABLE chunks (
    chunk_id        TEXT PRIMARY KEY,           -- sha256(canonical_md)[:12]
    path            TEXT NOT NULL UNIQUE,
    source          TEXT NOT NULL,
    account         TEXT,
    kind            TEXT NOT NULL DEFAULT 'note',
    domain          TEXT NOT NULL DEFAULT 'general',
    title           TEXT,
    confidence      REAL NOT NULL DEFAULT 0.5,
    created_at      TEXT NOT NULL,
    lifecycle_status TEXT NOT NULL DEFAULT 'admitted',
    body_chars      INTEGER NOT NULL DEFAULT 0,
    tags_json       TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX idx_chunks_domain  ON chunks(domain);
CREATE INDEX idx_chunks_source  ON chunks(source);
CREATE INDEX idx_chunks_created ON chunks(created_at);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    chunk_id UNINDEXED,
    title,
    body,
    tags,
    tokenize = 'unicode61 remove_diacritics 0'
);

CREATE TABLE embeddings (
    chunk_id  TEXT PRIMARY KEY REFERENCES chunks(chunk_id) ON DELETE CASCADE,
    model     TEXT NOT NULL,
    dim       INTEGER NOT NULL,
    vector    BLOB NOT NULL                    -- packed float32, big-endian
);

CREATE TABLE auto_fetch_watermarks (
    source     TEXT PRIMARY KEY,
    watermark  TEXT NOT NULL,
    last_run   TEXT NOT NULL,
    last_error TEXT
);
```

`compaction_log.jsonl` is append-only with one JSON object per line; no schema migration burden.

## Correctness Properties

### Property 1: Atomic leaf write

**Validates: Requirements 1.3, 1.4**

For every successful `add_leaf` call, the on-disk `.md` file and the SQLite `chunks` + `chunks_fts` rows EXIST as a unit, or NEITHER exists. Crash injection between rename and SQL commit SHALL leave the on-disk file (which `reindex` can recover); crash before rename SHALL leave nothing. Asserted by `tests/test_memory_tree.py::test_atomic_write_under_crash`.

### Property 2: Idempotent ingest

**Validates: Requirements 1.4**

`add_leaf` called twice with byte-identical canonical markdown SHALL return the same `chunk_id` and SHALL NOT create a duplicate row. Asserted by `tests/test_memory_tree.py::test_dedupe_by_digest`.

### Property 3: Token budget honoured

**Validates: Requirements 4.1, 4.3**

For any `query` and `max_tokens >= 200`, `MemoryTree.retrieve(query, max_tokens=N)` SHALL return text whose `len(text) // 4 <= N`. Asserted by `tests/test_memory_tree.py::test_retrieve_respects_budget` over 50 fixture leaves.

### Property 4: Tiered search avoids embedding when possible

**Validates: Requirements 3.2, 3.4**

When at least 3 fixture leaves share a strong keyword with the query, `MemoryTree.search` SHALL NOT call the embedding provider. Asserted by mocking the provider and asserting `embed.call_count == 0` in `tests/test_memory_tree_search.py::test_skip_embed_on_strong_fts`.

### Property 5: Failure-closed compression

**Validates: Requirements 2.5**

`token_juice.compress(payload)` SHALL never raise. On any internal exception, it returns the original payload with `notes: [...]`. Asserted by injecting a malformed input that breaks trafilatura (`tests/test_token_juice.py::test_failure_closed`).

### Property 6: Operator edits survive compaction

**Validates: Requirements 6.2, 6.3**

When a branch's `_summary.md` contains operator-authored prose (e.g. a paragraph not in any leaf), running compaction SHALL preserve that prose. Asserted by `tests/test_compaction.py::test_operator_prose_preserved` with a stubbed brain that returns a patch touching only new content.

### Property 7: Backward compatibility

**Validates: Requirements 9.2, 9.3**

With `memory_tree.enabled=false`, `memory_tree_section(...)` returns `""` and the brain's resulting system prompt SHALL be byte-identical to its post-Phase-BE+DM state for the same inputs. Asserted by `tests/test_brain_v11_integration.py` re-run plus a new `tests/test_memory_tree_disabled.py`.

## Error Handling

* **MemoryTree DB error mid-write** → `add_leaf` rolls back the transaction and deletes the on-disk `.md`; raises `MemoryTreeError`. Auto-fetch catches and logs as `failure_tag="db_error"`.
* **Trafilatura returns empty / raises** → TokenJuice falls back to `markdownify`. If both fail, return the original with a notes entry.
* **Embedding provider unavailable** → search degrades to FTS-only. Logged once at INFO; subsequent queries don't re-log.
* **Auto-fetch source raises** → that source's watermark stays put, others continue. `Executive.on_skill_failure(source, "auto_fetch_failed", summary=...)` fires so the failure becomes a goal.
* **Compaction brain timeout** → branch skipped this run, picked up next run. Idempotent because we compare against the leaf-set watermark, not "what was new since the call".
* **FTS5 missing** (older SQLite build) → log warning, fall back to LIKE-based search. Should never happen on Arch but the diagnostic is there.
* **Quiet-hours collision** → `run_once` returns `skipped_quiet_hours=True`, no fetches happen. Operator can override per-call.

## Testing Strategy

| Layer | Test | Asserts |
|---|---|---|
| TokenJuice | `tests/test_token_juice.py` | HTML → MD, email-quote dedupe, URL shortening, multi-byte preservation, failure-closed |
| TokenJuice (real fixture) | `tests/fixtures/token_juice_email.html` + `test_compression_email_50pct` | ≥50% reduction on a captured 6kB marketing email |
| Tree write/read | `tests/test_memory_tree.py` | atomic write, dedupe by digest, frontmatter round-trip, list/show |
| Tree search | `tests/test_memory_tree_search.py` | tiered FTS, embed skip on strong matches, hybrid merge weights, filters |
| Tree retrieve | `tests/test_memory_tree_retrieve.py` | token budget, layer ordering, branch selection by query |
| Auto-fetch | `tests/test_auto_fetch.py` | watermark advance, failure isolation, quiet-hours skip, executive callback |
| Compaction | `tests/test_compaction.py` | patch application, operator-prose preservation, brain-unavailable skip |
| Backward compat | `tests/test_memory_tree_disabled.py` | `memory_tree_section` returns "" when disabled; brain byte-identical |
| Integration | `tests/test_phase_c_integration.py` | end-to-end: stub source → juice → tree → retrieve produces sensible context |

No new pip dep beyond `markdownify` + `trafilatura` (just installed for this phase). FTS5 is in stdlib SQLite.

## Risks & mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Disk fills up with leaves | Med | Configurable `max_leaves_per_domain` (default 5000); compaction prunes oldest sealed leaves into a `_archive_<month>.md` blob |
| FTS5 query syntax injection from user message | Low | `_build_fts_query` from echovault — quote terms, escape special chars; covered by tests |
| 3-way merge of branch summary loses an operator edit | Med | Merge strategy keeps operator prose unless brain's patch explicitly replaces a line; backup of pre-merge file kept as `_summary.bak.md` for one cycle |
| Trafilatura cold-import is slow | Low | Lazy import inside `token_juice.compress` first call; subsequent calls are warm. Measured ~120ms cold, <5ms warm. |
| Auto-fetch hammers integrations on first start | Med | `default_cadence_minutes=20`, plus `quiet_hours`, plus per-source `min_interval_s` from the SKILL.md |
| Embedding provider goes away mid-search | Low | Tiered search wraps the embed call in try/except → degrades to FTS-only with one log; covered by tests |
| Operator edits a leaf body and breaks frontmatter | Med | `MemoryTree.reindex` re-parses frontmatter; on parse failure, leaves the leaf flagged `lifecycle_status='dropped'` with a JSON note in the chunks row |
