"""
ARIA v11 — Versioned prompt store
═══════════════════════════════════════════════════════
Phase 1.5 / Task 20.

A SQLite-backed store for system prompts with explicit version history.
The DSPy tuner and GEPA evolver write candidate prompts here; the brain
reads the *active* version of any named prompt at runtime.

Schema:
    prompts(name, version, body, score, created_at, promoted_at, promoted)
    promotions(name, from_version, to_version, ts, reason)

Rules:
  * Versions are immutable. ``add_version()`` always appends.
  * Exactly one version per ``name`` is marked ``promoted=1`` at any time.
  * ``swap(name, version)`` flips promotion atomically and records the move
    in ``promotions`` so we can roll back.
  * ``revert_last_promotion(name)`` undoes the most recent swap.

Public API (re-exported by ``core/diagnostics/__main__.py`` for the
``rollback-prompt`` subcommand):
    add_version, get_active, swap, revert_last_promotion, list_versions
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, List, Optional

log = logging.getLogger("ARIA.prompts")

ARIA_DIR = Path.home() / "aria"
DEFAULT_DB = ARIA_DIR / "memory" / "prompt_versions.db"


@dataclass
class PromptVersion:
    name: str
    version: int
    body: str
    score: Optional[float]
    created_at: float
    promoted: bool
    promoted_at: Optional[float]


class PromptStore:
    """SQLite-backed prompt version store."""

    def __init__(self, db_path: Optional[str] = None):
        self._db_path = str(db_path or DEFAULT_DB)
        os.makedirs(os.path.dirname(self._db_path), exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    # ─── DB helpers ──────────────────────────────────────────────────

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, timeout=10)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS prompts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    body TEXT NOT NULL,
                    score REAL,
                    created_at REAL NOT NULL,
                    promoted_at REAL,
                    promoted INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(name, version)
                );
                CREATE INDEX IF NOT EXISTS idx_prompts_name ON prompts(name);
                CREATE INDEX IF NOT EXISTS idx_prompts_promoted ON prompts(name, promoted);

                CREATE TABLE IF NOT EXISTS promotions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    from_version INTEGER,
                    to_version INTEGER NOT NULL,
                    ts REAL NOT NULL,
                    reason TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_promotions_name_ts
                    ON promotions(name, ts DESC);
                """
            )

    # ─── Public API ──────────────────────────────────────────────────

    def add_version(
        self,
        name: str,
        body: str,
        *,
        score: Optional[float] = None,
        promote: bool = False,
        reason: str = "",
    ) -> int:
        """Append a new version of ``name``. Returns the new version number.

        If ``promote=True``, immediately swaps to the new version and records
        the promotion.
        """
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT MAX(version) FROM prompts WHERE name = ?", (name,)
            ).fetchone()
            next_version = (row[0] or 0) + 1
            now = time.time()
            conn.execute(
                "INSERT INTO prompts (name, version, body, score, created_at, promoted) "
                "VALUES (?, ?, ?, ?, ?, 0)",
                (name, next_version, body, score, now),
            )
            if promote:
                self._swap_locked(
                    conn, name, next_version, reason or "initial promotion"
                )
            return next_version

    def get_active(self, name: str) -> Optional[PromptVersion]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT name, version, body, score, created_at, promoted, promoted_at "
                "FROM prompts WHERE name = ? AND promoted = 1",
                (name,),
            ).fetchone()
        return _row_to_pv(row) if row else None

    def get_version(self, name: str, version: int) -> Optional[PromptVersion]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT name, version, body, score, created_at, promoted, promoted_at "
                "FROM prompts WHERE name = ? AND version = ?",
                (name, version),
            ).fetchone()
        return _row_to_pv(row) if row else None

    def list_versions(self, name: str) -> List[PromptVersion]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT name, version, body, score, created_at, promoted, promoted_at "
                "FROM prompts WHERE name = ? ORDER BY version ASC",
                (name,),
            ).fetchall()
        return [_row_to_pv(r) for r in rows]

    def swap(self, name: str, version: int, *, reason: str = "") -> str:
        """Promote ``version`` of ``name`` (atomic). Returns a status string."""
        with self._lock, self._conn() as conn:
            return self._swap_locked(conn, name, version, reason)

    def _swap_locked(
        self,
        conn: sqlite3.Connection,
        name: str,
        version: int,
        reason: str,
    ) -> str:
        # Fetch target version (must exist).
        row = conn.execute(
            "SELECT version FROM prompts WHERE name = ? AND version = ?",
            (name, version),
        ).fetchone()
        if not row:
            return f"❌ no such version: {name} v{version}"

        # Find the currently-promoted version (may be none).
        cur = conn.execute(
            "SELECT version FROM prompts WHERE name = ? AND promoted = 1",
            (name,),
        ).fetchone()
        from_version = cur[0] if cur else None
        if from_version == version:
            return f"= {name} already at v{version} (no-op)"

        now = time.time()
        conn.execute(
            "UPDATE prompts SET promoted = 0 WHERE name = ? AND promoted = 1",
            (name,),
        )
        conn.execute(
            "UPDATE prompts SET promoted = 1, promoted_at = ? "
            "WHERE name = ? AND version = ?",
            (now, name, version),
        )
        conn.execute(
            "INSERT INTO promotions (name, from_version, to_version, ts, reason) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, from_version, version, now, reason or ""),
        )
        return f"✅ {name} v{from_version} → v{version}"

    def revert_last_promotion(self, name: str) -> str:
        """Undo the most recent ``swap`` on ``name``."""
        with self._lock, self._conn() as conn:
            last = conn.execute(
                "SELECT id, from_version, to_version FROM promotions "
                "WHERE name = ? ORDER BY ts DESC LIMIT 1",
                (name,),
            ).fetchone()
            if not last:
                return f"❌ no promotions recorded for {name}"
            _, from_version, to_version = last
            if from_version is None:
                # First-ever promotion — there is nothing to revert to.
                return f"❌ cannot revert: {name} v{to_version} was the first promotion"
            return self._swap_locked(
                conn,
                name,
                int(from_version),
                reason=f"rollback of v{to_version}",
            )

    def update_score(self, name: str, version: int, score: float) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE prompts SET score = ? WHERE name = ? AND version = ?",
                (score, name, version),
            )


def _row_to_pv(row) -> PromptVersion:
    return PromptVersion(
        name=row[0],
        version=int(row[1]),
        body=row[2],
        score=float(row[3]) if row[3] is not None else None,
        created_at=float(row[4]),
        promoted=bool(row[5]),
        promoted_at=float(row[6]) if row[6] is not None else None,
    )


# ─── Singleton + module-level convenience ────────────────────────────────────

_singleton: Optional[PromptStore] = None
_singleton_lock = threading.Lock()


def get_store(db_path: Optional[str] = None) -> PromptStore:
    """Process-wide accessor. Pass ``db_path`` only in tests."""
    global _singleton
    if db_path is not None:
        return PromptStore(db_path=db_path)
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = PromptStore()
    return _singleton


def add_version(name: str, body: str, **kwargs) -> int:
    return get_store().add_version(name, body, **kwargs)


def get_active(name: str) -> Optional[PromptVersion]:
    return get_store().get_active(name)


def swap(name: str, version: int, *, reason: str = "") -> str:
    return get_store().swap(name, version, reason=reason)


def revert_last_promotion(name: str) -> str:
    return get_store().revert_last_promotion(name)


def list_versions(name: str) -> List[PromptVersion]:
    return get_store().list_versions(name)
