"""
ARIA v12 — Per-skill metrics
══════════════════════════════════════════════════════════════════════
Lightweight SQLite log of every skill invocation that flowed through
``core/skill_executor.py``. Drives:

* ``aria skills metrics [--top N]`` leaderboard
* ``aria diagnostics`` ``[Skills]`` block
* the self-improvement daemon's failure-tag clustering (Phase E)

We keep one row per invocation, plus a materialized summary view. No
analytics pipeline, no time-series DB — SQLite is plenty for a desktop
agent and we already use it for KG + prompts + trust.

Schema is intentionally tiny: ``skill_name``, ``started_at``,
``elapsed_ms``, ``verified``, ``exit_code``, ``input_hash``,
``failure_tag``, ``channel`` and a JSON ``extra`` blob for whatever the
executor wants to capture.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import statistics
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

log = logging.getLogger("ARIA.skill_metrics")

DEFAULT_DB_PATH = Path.home() / "aria" / "memory" / "skill_metrics.db"


# Failure tags the executor uses to mark *why* an invocation didn't
# succeed. Used as the dispatch key by the self-improvement daemon.
FAILURE_TAGS = {
    "ok",
    "prompt_bug",
    "skill_bug",
    "tool_missing",
    "verifier_blocked",
    "runtime_error",
    "ambiguous_input",
    "timeout",
    "trust_blocked",
}


# ────────────────────────────────────────────────────────────────────────
#  Datatypes
# ────────────────────────────────────────────────────────────────────────


@dataclass
class InvocationRow:
    skill_name: str
    started_at: datetime
    elapsed_ms: int
    exit_code: int
    verified: bool
    input_hash: str
    channel: str
    failure_tag: str = "ok"
    summary: str = ""
    extra: dict[str, Any] | None = None


@dataclass
class SkillSummary:
    skill_name: str
    invocations: int
    success_rate: float
    p50_ms: float
    p90_ms: float
    last_failure_at: Optional[datetime]
    last_failure_tag: Optional[str]
    failure_tags: dict[str, int]


# ────────────────────────────────────────────────────────────────────────
#  Schema
# ────────────────────────────────────────────────────────────────────────


_SCHEMA = """
CREATE TABLE IF NOT EXISTS invocations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name   TEXT NOT NULL,
    started_at   TEXT NOT NULL,
    elapsed_ms   INTEGER NOT NULL,
    exit_code    INTEGER NOT NULL,
    verified     INTEGER NOT NULL,
    input_hash   TEXT NOT NULL,
    channel      TEXT NOT NULL,
    failure_tag  TEXT NOT NULL DEFAULT 'ok',
    summary      TEXT,
    extra        TEXT
);
CREATE INDEX IF NOT EXISTS idx_invocations_skill   ON invocations(skill_name);
CREATE INDEX IF NOT EXISTS idx_invocations_failure ON invocations(failure_tag);
CREATE INDEX IF NOT EXISTS idx_invocations_started ON invocations(started_at);
"""


# ────────────────────────────────────────────────────────────────────────
#  SkillMetrics
# ────────────────────────────────────────────────────────────────────────


class SkillMetrics:
    """SQLite-backed log + summary aggregator."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path).expanduser()
        self._lock = threading.RLock()
        self._initialized = False

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self._ensure_db()
        conn = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _ensure_db(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.db_path) as conn:
                conn.executescript(_SCHEMA)
            self._initialized = True

    # ── record ───────────────────────────────────────────────────────

    def record(self, row: InvocationRow) -> None:
        if row.failure_tag not in FAILURE_TAGS:
            log.debug(
                "normalising unknown failure_tag %r → runtime_error", row.failure_tag
            )
            row.failure_tag = "runtime_error"

        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO invocations
                        (skill_name, started_at, elapsed_ms, exit_code,
                         verified, input_hash, channel, failure_tag,
                         summary, extra)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row.skill_name,
                        row.started_at.isoformat(timespec="seconds"),
                        int(row.elapsed_ms),
                        int(row.exit_code),
                        int(bool(row.verified)),
                        row.input_hash,
                        row.channel,
                        row.failure_tag,
                        row.summary[:2048],
                        json.dumps(row.extra or {}),
                    ),
                )
        except sqlite3.Error as exc:
            log.warning("could not record metric for %s: %s", row.skill_name, exc)

    # ── aggregators ──────────────────────────────────────────────────

    def summary(self, *, since: Optional[timedelta] = None) -> list[SkillSummary]:
        cutoff = None
        if since is not None:
            cutoff = (datetime.now(timezone.utc) - since).isoformat(timespec="seconds")

        try:
            with self._connect() as conn:
                if cutoff:
                    rows = conn.execute(
                        "SELECT * FROM invocations WHERE started_at >= ? ORDER BY id ASC",
                        (cutoff,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM invocations ORDER BY id ASC"
                    ).fetchall()
        except sqlite3.Error as exc:
            log.warning("metrics summary failed: %s", exc)
            return []

        by_skill: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            by_skill.setdefault(row["skill_name"], []).append(row)

        summaries: list[SkillSummary] = []
        for name, group in by_skill.items():
            elapsed = [int(r["elapsed_ms"]) for r in group]
            elapsed.sort()
            n = len(group)
            verified_count = sum(int(r["verified"]) for r in group)

            failure_tags: dict[str, int] = {}
            last_failure_at = None
            last_failure_tag = None
            for r in group:
                tag = r["failure_tag"]
                if tag != "ok":
                    failure_tags[tag] = failure_tags.get(tag, 0) + 1
                    last_failure_at = datetime.fromisoformat(r["started_at"])
                    last_failure_tag = tag

            summaries.append(
                SkillSummary(
                    skill_name=name,
                    invocations=n,
                    success_rate=verified_count / n if n else 0.0,
                    p50_ms=statistics.median(elapsed) if elapsed else 0.0,
                    p90_ms=_percentile(elapsed, 0.90) if elapsed else 0.0,
                    last_failure_at=last_failure_at,
                    last_failure_tag=last_failure_tag,
                    failure_tags=failure_tags,
                )
            )

        summaries.sort(key=lambda s: s.invocations, reverse=True)
        return summaries

    def recent_failures(self, *, limit: int = 5) -> list[InvocationRow]:
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM invocations
                    WHERE failure_tag != 'ok'
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        except sqlite3.Error as exc:
            log.warning("recent_failures failed: %s", exc)
            return []
        return [
            InvocationRow(
                skill_name=row["skill_name"],
                started_at=datetime.fromisoformat(row["started_at"]),
                elapsed_ms=int(row["elapsed_ms"]),
                exit_code=int(row["exit_code"]),
                verified=bool(row["verified"]),
                input_hash=row["input_hash"],
                channel=row["channel"],
                failure_tag=row["failure_tag"],
                summary=row["summary"] or "",
                extra=json.loads(row["extra"] or "{}"),
            )
            for row in rows
        ]


# ────────────────────────────────────────────────────────────────────────
#  Helpers
# ────────────────────────────────────────────────────────────────────────


def _percentile(sorted_values: list[int], p: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    k = (len(sorted_values) - 1) * p
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return float(sorted_values[f])
    return sorted_values[f] + (sorted_values[c] - sorted_values[f]) * (k - f)


# ────────────────────────────────────────────────────────────────────────
#  Singleton
# ────────────────────────────────────────────────────────────────────────


_lock = threading.Lock()
_metrics: Optional[SkillMetrics] = None


def get_metrics(*, db_path: Optional[Path] = None) -> SkillMetrics:
    global _metrics
    with _lock:
        if _metrics is None or db_path is not None:
            _metrics = SkillMetrics(db_path or DEFAULT_DB_PATH)
        return _metrics


__all__ = [
    "FAILURE_TAGS",
    "InvocationRow",
    "SkillMetrics",
    "SkillSummary",
    "get_metrics",
]
