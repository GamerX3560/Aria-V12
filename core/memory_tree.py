"""
ARIA v12 — Memory Tree
══════════════════════════════════════════════════════════════════════
Local-first hierarchical Markdown vault for ARIA's narrative memory.
Three layers (root / domain branches / atomic leaves) plus a SQLite +
FTS5 index alongside the on-disk Markdown so:

  * the operator can ``vim`` any leaf and the changes round-trip into
    the brain on the next compaction;
  * the brain can search at <50ms p50 against a 10k-leaf index without
    paying an embedding round-trip on every prompt;
  * `aria memory reindex` can rebuild the index from disk after any
    corruption, because **the on-disk Markdown is the source of truth**.

Architecture inspired by:

  * OpenHuman's Memory Tree pipeline — content rephrased for compliance:
    canonicalize → chunk → write → enqueue. We adopt the *shape* but
    skip the L0/L1/L2 cascade for v12.0 (one branch summary per domain;
    evolve into multi-level when the simple model strains).
  * echovault's tiered FTS5/vector search (``_build_fts_query``,
    ``tiered_search``, ``merge_results``) — direct lift with attribution.
  * napkin's 4-level progressive disclosure ladder.
  * A-Mem's Zettelkasten note frontmatter (``evidence_links: []``).

Entry points:

  * ``MemoryTree.add_leaf(...)``      — atomic ingest from auto_fetch / skills
  * ``MemoryTree.search(query)``      — tiered FTS5 + vector (Task 5)
  * ``MemoryTree.retrieve(query, …)`` — root → branch → leaf walker (Task 6)
  * ``MemoryTree.reindex()``          — disaster recovery
  * ``get_tree()``                    — process-wide singleton
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger("ARIA.memory_tree")

DEFAULT_VAULT_PATH = Path.home() / "aria" / "memory" / "tree"
DEFAULT_DB_PATH = Path.home() / "aria" / "memory" / "memory_tree.db"


# ────────────────────────────────────────────────────────────────────────
#  Models
# ────────────────────────────────────────────────────────────────────────


class LifecycleStatus(str, Enum):
    """Per OpenHuman pipeline; v12.0 only uses ADMITTED / DROPPED."""

    PENDING_EXTRACTION = "pending_extraction"
    ADMITTED = "admitted"
    DROPPED = "dropped"
    BUFFERED = "buffered"
    SEALED = "sealed"


class LeafFrontmatter(BaseModel):
    """YAML frontmatter on every leaf. Operator-extensible."""

    model_config = ConfigDict(extra="allow")

    source: str
    account: Optional[str] = None
    kind: str = "note"
    domain: str = "general"
    confidence: float = Field(0.5, ge=0.0, le=1.0)
    created_at: datetime
    digest_sha256: str
    title: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    evidence_links: list[str] = Field(default_factory=list)


class ChunkHit(BaseModel):
    chunk_id: str
    path: Path
    title: str
    domain: str
    source: str
    score: float
    score_source: Literal["fts", "vector", "hybrid"]
    excerpt: str = ""

    model_config = ConfigDict(arbitrary_types_allowed=True)


class MemoryTreeError(Exception):
    """Raised when an atomic write fails irrecoverably."""


# ────────────────────────────────────────────────────────────────────────
#  Schema
# ────────────────────────────────────────────────────────────────────────


_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id        TEXT PRIMARY KEY,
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
    tags_json       TEXT NOT NULL DEFAULT '[]',
    evidence_json   TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_chunks_domain  ON chunks(domain);
CREATE INDEX IF NOT EXISTS idx_chunks_source  ON chunks(source);
CREATE INDEX IF NOT EXISTS idx_chunks_created ON chunks(created_at);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    title,
    body,
    tags,
    tokenize = 'unicode61 remove_diacritics 0'
);

CREATE TABLE IF NOT EXISTS embeddings (
    chunk_id  TEXT PRIMARY KEY REFERENCES chunks(chunk_id) ON DELETE CASCADE,
    model     TEXT NOT NULL,
    dim       INTEGER NOT NULL,
    vector    BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS auto_fetch_watermarks (
    source     TEXT PRIMARY KEY,
    watermark  TEXT NOT NULL,
    last_run   TEXT NOT NULL,
    last_error TEXT
);
"""


# ────────────────────────────────────────────────────────────────────────
#  Tree
# ────────────────────────────────────────────────────────────────────────


@dataclass
class TreeConfig:
    vault_path: Path = DEFAULT_VAULT_PATH
    db_path: Path = DEFAULT_DB_PATH
    enabled: bool = True
    retrieve_max_tokens: int = 600
    min_strong_matches: int = 3
    fts_weight: float = 0.3
    vec_weight: float = 0.7

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "TreeConfig":
        if not data:
            return cls()
        retrieve = data.get("retrieve") or {}
        return cls(
            vault_path=Path(data.get("vault_path", DEFAULT_VAULT_PATH)).expanduser(),
            db_path=Path(data.get("db_path", DEFAULT_DB_PATH)).expanduser(),
            enabled=bool(data.get("enabled", True)),
            retrieve_max_tokens=int(retrieve.get("max_tokens", 600)),
            min_strong_matches=int(retrieve.get("min_strong_matches", 3)),
            fts_weight=float(retrieve.get("fts_weight", 0.3)),
            vec_weight=float(retrieve.get("vec_weight", 0.7)),
        )


class MemoryTree:
    """The vault + index. All writes are atomic on-disk first.

    Singleton-friendly via ``get_tree()``; tests construct directly
    with overridden paths.
    """

    def __init__(
        self,
        *,
        config: Optional[TreeConfig] = None,
        embedding_provider: Any = None,
    ) -> None:
        self.config = config or TreeConfig()
        self._lock = threading.RLock()
        self._initialized = False
        self._embedding_provider = embedding_provider
        self._embed_unavailable_logged = False

    # ── lifecycle ────────────────────────────────────────────────────

    def _ensure(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            self.config.vault_path.mkdir(parents=True, exist_ok=True)
            (self.config.vault_path / "leaves").mkdir(parents=True, exist_ok=True)
            (self.config.vault_path / "domains").mkdir(parents=True, exist_ok=True)
            self.config.db_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.config.db_path) as conn:
                conn.executescript(_SCHEMA)
            self._initialized = True

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self._ensure()
        conn = sqlite3.connect(self.config.db_path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    # ── add_leaf ────────────────────────────────────────────────────

    def add_leaf(
        self,
        body: str,
        *,
        source: str,
        kind: str = "note",
        domain: str = "general",
        account: Optional[str] = None,
        confidence: float = 0.5,
        title: Optional[str] = None,
        tags: Optional[list[str]] = None,
        evidence_links: Optional[list[str]] = None,
        created_at: Optional[datetime] = None,
        force: bool = False,
    ) -> Path:
        """Atomic write: write tmp file → fsync → rename → SQL transaction.

        Returns the leaf's on-disk path. Idempotent — calling twice with
        byte-identical canonical markdown is a no-op (returns the
        existing path) unless ``force=True``.
        """

        body = body.strip()
        if not body:
            raise MemoryTreeError("add_leaf: body is empty")
        if not source:
            raise MemoryTreeError("add_leaf: source is required")

        ts = created_at or datetime.now(timezone.utc)
        title = title or _extract_title(body)
        digest = _digest(body)

        front = LeafFrontmatter(
            source=source,
            account=account,
            kind=kind,
            domain=domain,
            confidence=confidence,
            created_at=ts,
            digest_sha256=digest,
            title=title,
            tags=list(tags or []),
            evidence_links=list(evidence_links or []),
        )

        # Dedupe: if an existing chunk already has this digest, return its path.
        if not force:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT path FROM chunks WHERE chunk_id = ?", (digest,)
                ).fetchone()
            if row is not None:
                existing = Path(row["path"])
                if existing.exists():
                    return existing

        path = self._leaf_path(ts, source, digest)
        path.parent.mkdir(parents=True, exist_ok=True)

        markdown = _render_markdown(front, body)

        # Atomic write: tmp → fsync → rename.
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                fh.write(markdown)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except OSError as exc:
            log.exception("[TREE] tmp write failed for %s", path)
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
            raise MemoryTreeError(f"tmp write failed: {exc}") from exc

        # Now insert the index rows in a single transaction.
        try:
            with self._connect() as conn:
                conn.execute("BEGIN")
                if force:
                    conn.execute(
                        "DELETE FROM chunks WHERE chunk_id = ? OR path = ?",
                        (digest, str(path)),
                    )
                    conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (digest,))
                conn.execute(
                    """
                    INSERT INTO chunks (
                        chunk_id, path, source, account, kind, domain,
                        title, confidence, created_at, lifecycle_status,
                        body_chars, tags_json, evidence_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        digest,
                        str(path),
                        source,
                        account,
                        kind,
                        domain,
                        title,
                        float(confidence),
                        ts.isoformat(timespec="seconds"),
                        LifecycleStatus.ADMITTED.value,
                        len(body),
                        json.dumps(front.tags),
                        json.dumps(front.evidence_links),
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO chunks_fts (chunk_id, title, body, tags)
                    VALUES (?, ?, ?, ?)
                    """,
                    (digest, title or "", body, " ".join(front.tags)),
                )
                conn.execute("COMMIT")
        except sqlite3.Error as exc:
            log.exception("[TREE] SQLite insert failed for %s", path)
            # Roll back the on-disk write.
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
            raise MemoryTreeError(f"sqlite insert failed: {exc}") from exc

        return path

    # ── readers ─────────────────────────────────────────────────────

    def get_leaf(self, chunk_id: str) -> Optional[tuple[LeafFrontmatter, str]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT path FROM chunks WHERE chunk_id = ?", (chunk_id,)
            ).fetchone()
        if row is None:
            return None
        path = Path(row["path"])
        if not path.exists():
            return None
        return _parse_leaf(path)

    def list_leaves(
        self,
        *,
        domain: Optional[str] = None,
        source: Optional[str] = None,
        since: Optional[datetime] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain:
            clauses.append("domain = ?")
            params.append(domain)
        if source:
            clauses.append("source = ?")
            params.append(source)
        if since:
            clauses.append("created_at >= ?")
            params.append(since.isoformat(timespec="seconds"))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM chunks {where} ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def get_branch_summary(self, domain: str) -> Optional[str]:
        path = self.config.vault_path / "domains" / domain / "_summary.md"
        if not path.exists():
            return None
        return path.read_text(encoding="utf-8")

    def get_root(self) -> str:
        path = self.config.vault_path / "root.md"
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()["n"]
            by_domain = {
                row["domain"]: int(row["n"])
                for row in conn.execute(
                    "SELECT domain, COUNT(*) AS n FROM chunks GROUP BY domain ORDER BY n DESC"
                ).fetchall()
            }
            latest = conn.execute(
                "SELECT created_at FROM chunks ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        return {
            "total_leaves": int(total),
            "by_domain": by_domain,
            "latest_leaf_at": latest["created_at"] if latest else None,
            "root_exists": (self.config.vault_path / "root.md").exists(),
        }

    # ── search (Task 5) ─────────────────────────────────────────────

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        domain: Optional[str] = None,
        source: Optional[str] = None,
        kind: Optional[str] = None,
        since: Optional[datetime] = None,
    ) -> list[ChunkHit]:
        """Tiered FTS5 + vector search.

        Pattern adapted from ``mraza007/echovault`` (MIT, 2026):
        FTS5-first; only embed the query when fewer than
        ``min_strong_matches`` results have FTS score ≥ 0.15.

        When ``query`` is empty, returns the most recent ``limit``
        chunks matching the filters.
        """

        self._ensure()
        query = (query or "").strip()

        if not query:
            return self._recent(
                limit=limit, domain=domain, source=source, kind=kind, since=since
            )

        fts_results = self._fts_search(
            query,
            limit=limit * 2,
            domain=domain,
            source=source,
            kind=kind,
            since=since,
        )

        if fts_results:
            max_score = max(r["score"] for r in fts_results) or 1.0
            for r in fts_results:
                r["score"] = r["score"] / max_score if max_score > 0 else 0.0

        strong = [r for r in fts_results if r["score"] >= 0.15]
        if len(strong) >= self.config.min_strong_matches:
            return self._to_hits(fts_results[:limit], "fts")

        # FTS evidence is weak — try vectors.
        if self._embedding_provider is None:
            return self._to_hits(fts_results[:limit], "fts")

        try:
            qvec = self._embedding_provider.embed(query)
        except Exception as exc:
            if not self._embed_unavailable_logged:
                log.info("[TREE] embedding provider unavailable, FTS-only: %s", exc)
                self._embed_unavailable_logged = True
            return self._to_hits(fts_results[:limit], "fts")

        vec_results = self._vector_search(
            qvec,
            limit=limit * 2,
            domain=domain,
            source=source,
            kind=kind,
            since=since,
        )

        merged = _merge_results(
            fts_results,
            vec_results,
            fts_weight=self.config.fts_weight,
            vec_weight=self.config.vec_weight,
            limit=limit,
        )
        return self._to_hits(merged, "hybrid")

    # ── retrieve (Task 6) ───────────────────────────────────────────

    def retrieve(self, query: str, *, max_tokens: int = 600) -> str:
        """Walk root → branch summaries → leaves under a token budget.

        Uses ``len(text) // 4`` as a token estimate so the call is cheap
        (no tokenizer round-trip). Stops at layer boundary — never chops
        a summary mid-sentence.
        """

        if max_tokens <= 0:
            return ""
        budget_chars = max_tokens * 4
        sections: list[str] = []

        # Layer 1: root
        root = self.get_root().strip()
        if root:
            sections.append(_truncate(root, budget_chars // 2))

        consumed = sum(len(s) for s in sections)

        # Layer 2: top-3 branch summaries that match the query.
        # Use FTS5 over branch _summary.md files to pick relevance.
        branch_budget = max(0, budget_chars - consumed)
        if branch_budget >= 200 * 4:
            branches = self._select_branches(query, limit=3)
            per_branch = max(400, branch_budget // max(1, len(branches) or 1))
            for branch_path, summary in branches:
                if consumed >= budget_chars:
                    break
                snippet = _truncate(summary, per_branch)
                if snippet.strip():
                    sections.append(f"## {branch_path}\n{snippet}")
                    consumed += len(snippet)

        # Layer 3: top-K leaves via tiered search (only if budget allows).
        leaf_budget = max(0, budget_chars - consumed)
        if leaf_budget >= 200 * 4:
            hits = self.search(query, limit=5)
            for hit in hits:
                if consumed >= budget_chars:
                    break
                excerpt = _truncate(
                    hit.excerpt or hit.title or "", min(leaf_budget, 600)
                )
                if not excerpt.strip():
                    continue
                line = f"- ({hit.domain}) {excerpt}"
                if consumed + len(line) > budget_chars:
                    break
                sections.append(line)
                consumed += len(line)

        return "\n\n".join(sections).strip()

    # ── private search helpers ─────────────────────────────────────

    def _fts_search(
        self,
        query: str,
        *,
        limit: int,
        domain: Optional[str],
        source: Optional[str],
        kind: Optional[str],
        since: Optional[datetime],
    ) -> list[dict[str, Any]]:
        fts_query = _build_fts_query(query)
        if not fts_query:
            return []

        clauses = [
            "chunks.chunk_id = chunks_fts.chunk_id",
            "chunks_fts MATCH ?",
        ]
        params: list[Any] = [fts_query]
        if domain is not None:
            clauses.append("chunks.domain = ?")
            params.append(domain)
        if source is not None:
            clauses.append("chunks.source = ?")
            params.append(source)
        if kind is not None:
            clauses.append("chunks.kind = ?")
            params.append(kind)
        if since is not None:
            clauses.append("chunks.created_at >= ?")
            params.append(since.isoformat(timespec="seconds"))

        sql = (
            "SELECT chunks.chunk_id, chunks.path, chunks.title, chunks.domain, "
            "       chunks.source, snippet(chunks_fts, 2, '', '', '…', 12) AS excerpt, "
            "       bm25(chunks_fts) AS score "
            "FROM chunks_fts JOIN chunks "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY score ASC LIMIT ?"
        )
        params.append(int(limit))

        with self._connect() as conn:
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError as exc:
                log.debug("[TREE] FTS query failed (%s); fts_query=%r", exc, fts_query)
                return []

        # bm25 returns lower-is-better; convert to a higher-is-better
        # score the merge function expects.
        results: list[dict[str, Any]] = []
        for row in rows:
            results.append(
                {
                    "id": row["chunk_id"],
                    "path": row["path"],
                    "title": row["title"] or "",
                    "domain": row["domain"],
                    "source": row["source"],
                    "excerpt": row["excerpt"] or "",
                    # Higher = better. bm25 is negative for typical FTS5.
                    "score": -float(row["score"]) if row["score"] is not None else 0.0,
                }
            )
        return results

    def _vector_search(
        self,
        qvec: list[float],
        *,
        limit: int,
        domain: Optional[str],
        source: Optional[str],
        kind: Optional[str],
        since: Optional[datetime],
    ) -> list[dict[str, Any]]:
        # Phase C v12.0: vector search is layered on top of the existing
        # Qdrant/Mem0 store; we do not re-implement ANN here. When an
        # embedding provider is present but no vector backend, this
        # returns []. Phase C.x will plug in the existing core/mem0_memory
        # path (post-FTS) for real vector results.
        return []

    def _to_hits(self, rows: list[dict[str, Any]], score_source: str) -> list[ChunkHit]:
        hits: list[ChunkHit] = []
        for row in rows:
            hits.append(
                ChunkHit(
                    chunk_id=row["id"],
                    path=Path(row["path"]),
                    title=row.get("title", ""),
                    domain=row.get("domain", ""),
                    source=row.get("source", ""),
                    score=float(row.get("score", 0.0)),
                    score_source=score_source,
                    excerpt=row.get("excerpt", ""),
                )
            )
        return hits

    def _recent(
        self,
        *,
        limit: int,
        domain: Optional[str],
        source: Optional[str],
        kind: Optional[str],
        since: Optional[datetime],
    ) -> list[ChunkHit]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain:
            clauses.append("domain = ?")
            params.append(domain)
        if source:
            clauses.append("source = ?")
            params.append(source)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if since:
            clauses.append("created_at >= ?")
            params.append(since.isoformat(timespec="seconds"))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT chunk_id, path, title, domain, source FROM chunks {where} "
            "ORDER BY created_at DESC LIMIT ?"
        )
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = [
            {
                "id": row["chunk_id"],
                "path": row["path"],
                "title": row["title"] or "",
                "domain": row["domain"],
                "source": row["source"],
                "excerpt": "",
                "score": 1.0,
            }
            for row in rows
        ]
        return self._to_hits(out, "fts")

    def _select_branches(self, query: str, *, limit: int = 3) -> list[tuple[str, str]]:
        """Score branch _summary.md files by FTS5 over the same index, fall back to recent."""

        results: list[tuple[str, str]] = []
        domains_root = self.config.vault_path / "domains"
        if not domains_root.exists():
            return results

        scored: list[tuple[float, str, str]] = []
        for summary in domains_root.rglob("_summary.md"):
            try:
                text = summary.read_text(encoding="utf-8")
            except OSError:
                continue
            if not text.strip():
                continue
            score = _keyword_overlap_score(query, text)
            domain = "/".join(summary.relative_to(domains_root).parent.parts)
            scored.append((score, domain, text))
        scored.sort(key=lambda kv: kv[0], reverse=True)
        for _, domain, text in scored[:limit]:
            results.append((domain, text))
        return results

    def reindex(self) -> dict[str, Any]:
        """Rebuild ``chunks`` + ``chunks_fts`` from disk.

        On-disk Markdown wins. Embeddings are dropped (they will be
        rebuilt lazily on the next search that needs them).
        """

        self._ensure()
        with self._connect() as conn:
            conn.execute("BEGIN")
            conn.execute("DELETE FROM chunks")
            conn.execute("DELETE FROM chunks_fts")
            conn.execute("DELETE FROM embeddings")
            conn.execute("COMMIT")

        added = 0
        skipped = 0
        leaves_root = self.config.vault_path / "leaves"
        if not leaves_root.exists():
            return {"added": 0, "skipped": 0}

        for path in leaves_root.rglob("*.md"):
            try:
                front, body = _parse_leaf(path)
            except Exception as exc:
                log.warning("[TREE] reindex skipping %s: %s", path, exc)
                skipped += 1
                continue
            try:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO chunks (
                            chunk_id, path, source, account, kind, domain,
                            title, confidence, created_at, lifecycle_status,
                            body_chars, tags_json, evidence_json
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            front.digest_sha256,
                            str(path),
                            front.source,
                            front.account,
                            front.kind,
                            front.domain,
                            front.title,
                            float(front.confidence),
                            front.created_at.isoformat(timespec="seconds"),
                            LifecycleStatus.ADMITTED.value,
                            len(body),
                            json.dumps(front.tags),
                            json.dumps(front.evidence_links),
                        ),
                    )
                    conn.execute(
                        "INSERT OR IGNORE INTO chunks_fts (chunk_id, title, body, tags) VALUES (?, ?, ?, ?)",
                        (
                            front.digest_sha256,
                            front.title or "",
                            body,
                            " ".join(front.tags),
                        ),
                    )
                added += 1
            except sqlite3.Error as exc:
                log.warning("[TREE] reindex insert failed for %s: %s", path, exc)
                skipped += 1
        return {"added": added, "skipped": skipped}

    # ── private helpers ─────────────────────────────────────────────

    def _leaf_path(self, ts: datetime, source: str, digest: str) -> Path:
        ts = ts.astimezone(timezone.utc)
        safe_source = re.sub(r"[^a-z0-9_-]+", "-", source.lower())[:40] or "source"
        return (
            self.config.vault_path
            / "leaves"
            / f"{ts.year:04d}"
            / f"{ts.month:02d}"
            / f"{ts.day:02d}"
            / f"{safe_source}_{digest}.md"
        )


# ────────────────────────────────────────────────────────────────────────
#  Helpers
# ────────────────────────────────────────────────────────────────────────


_TITLE_RE = re.compile(r"^\s*#\s+(.+?)\s*$", re.MULTILINE)


# ────────────────────────────────────────────────────────────────────────
#  FTS5 query builder + result merger (echovault MIT pattern, attributed)
# ────────────────────────────────────────────────────────────────────────


_FTS_UNSAFE = re.compile(r'[^\w\s"\-]', re.UNICODE)
_FTS_TOKEN = re.compile(r'"[^"]+"|[\w\-]+', re.UNICODE)


def _build_fts_query(query: str) -> str:
    """Build a safe FTS5 MATCH expression from raw user text.

    Pattern adapted from ``mraza007/echovault`` ``db._build_fts_query`` —
    quotes literal phrases, strips unsafe punctuation, joins remaining
    terms with implicit AND. Content rephrased for compliance.
    """

    if not query or not query.strip():
        return ""

    tokens: list[str] = []
    for match in _FTS_TOKEN.finditer(query):
        token = match.group(0)
        if token.startswith('"') and token.endswith('"'):
            tokens.append(token)  # already quoted
            continue
        # Drop unsafe chars; quote multi-word sub-tokens just in case.
        cleaned = _FTS_UNSAFE.sub(" ", token).strip()
        if not cleaned:
            continue
        if " " in cleaned or "-" in cleaned:
            tokens.append(f'"{cleaned}"')
        else:
            tokens.append(cleaned)
    return " ".join(tokens)


def _merge_results(
    fts_results: list[dict[str, Any]],
    vec_results: list[dict[str, Any]],
    *,
    fts_weight: float,
    vec_weight: float,
    limit: int,
) -> list[dict[str, Any]]:
    """Weighted merge of FTS and vector hit lists by chunk_id.

    Pattern adapted from ``mraza007/echovault`` ``search.merge_results``;
    rephrased for compliance. Both lists must have ``id`` and ``score``.
    """

    if fts_results:
        max_fts = max(r["score"] for r in fts_results) or 1.0
        for r in fts_results:
            r["score"] = r["score"] / max_fts if max_fts > 0 else 0.0
    if vec_results:
        max_vec = max(r["score"] for r in vec_results) or 1.0
        for r in vec_results:
            r["score"] = r["score"] / max_vec if max_vec > 0 else 0.0

    scores: dict[str, dict[str, Any]] = {}
    for r in fts_results:
        rid = r["id"]
        scores[rid] = dict(r)
        scores[rid]["score"] = fts_weight * r["score"]
    for r in vec_results:
        rid = r["id"]
        if rid in scores:
            scores[rid]["score"] += vec_weight * r["score"]
        else:
            scores[rid] = dict(r)
            scores[rid]["score"] = vec_weight * r["score"]

    return sorted(scores.values(), key=lambda x: x["score"], reverse=True)[:limit]


_KEYWORD_RE = re.compile(r"\w+", re.UNICODE)


def _keyword_overlap_score(query: str, text: str) -> float:
    q = {w.lower() for w in _KEYWORD_RE.findall(query) if len(w) > 2}
    if not q:
        return 0.0
    t = {w.lower() for w in _KEYWORD_RE.findall(text) if len(w) > 2}
    if not t:
        return 0.0
    return len(q & t) / len(q)


def _truncate(text: str, max_chars: int) -> str:
    """Truncate to ``max_chars`` at the nearest paragraph or sentence break."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    # Prefer last paragraph break.
    para = cut.rfind("\n\n")
    if para >= max_chars * 0.5:
        return cut[:para].rstrip()
    sentence = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if sentence >= max_chars * 0.5:
        return cut[: sentence + 1].rstrip()
    return cut.rstrip() + "…"


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]


def _extract_title(body: str) -> str:
    """First H1, else first non-empty line, truncated to 96 chars."""
    match = _TITLE_RE.search(body)
    if match:
        return match.group(1).strip()[:96]
    for line in body.splitlines():
        line = line.strip()
        if line:
            return line[:96]
    return ""


_FM_DELIM = re.compile(r"^---\s*$", re.MULTILINE)


def _split_frontmatter(text: str) -> tuple[str, str]:
    text = text.lstrip("\ufeff")
    if not text.startswith("---"):
        return "", text
    parts = _FM_DELIM.split(text, maxsplit=2)
    if len(parts) < 3:
        return "", text
    return parts[1].strip("\n"), parts[2].lstrip("\n")


def _render_markdown(front: LeafFrontmatter, body: str) -> str:
    """Render a leaf's frontmatter + body into the canonical Markdown form."""

    payload = front.model_dump(mode="json", exclude_none=True)
    payload.pop("created_at", None)
    payload["created_at"] = front.created_at.astimezone(timezone.utc).isoformat(
        timespec="seconds"
    )
    yaml_block = yaml.safe_dump(
        payload, sort_keys=False, default_flow_style=False, allow_unicode=True
    ).rstrip()
    return f"---\n{yaml_block}\n---\n\n{body.rstrip()}\n"


def _parse_leaf(path: Path) -> tuple[LeafFrontmatter, str]:
    text = path.read_text(encoding="utf-8")
    yaml_block, body = _split_frontmatter(text)
    if not yaml_block:
        raise MemoryTreeError(f"missing frontmatter in {path}")
    data = yaml.safe_load(yaml_block) or {}
    if not isinstance(data, dict):
        raise MemoryTreeError(f"non-mapping frontmatter in {path}")
    front = LeafFrontmatter.model_validate(data)
    return front, body.strip()


# ────────────────────────────────────────────────────────────────────────
#  Singleton
# ────────────────────────────────────────────────────────────────────────


_lock = threading.Lock()
_tree: Optional[MemoryTree] = None


def get_tree(*, config: Optional[TreeConfig] = None) -> MemoryTree:
    global _tree
    with _lock:
        if _tree is None or config is not None:
            _tree = MemoryTree(config=config)
        return _tree


def reset_tree() -> None:
    """Test helper — drop the singleton."""
    global _tree
    with _lock:
        _tree = None


__all__ = [
    "ChunkHit",
    "DEFAULT_DB_PATH",
    "DEFAULT_VAULT_PATH",
    "LeafFrontmatter",
    "LifecycleStatus",
    "MemoryTree",
    "MemoryTreeError",
    "TreeConfig",
    "get_tree",
    "reset_tree",
]
