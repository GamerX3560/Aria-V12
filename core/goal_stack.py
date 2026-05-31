"""
ARIA v12 — Goal stack
══════════════════════════════════════════════════════════════════════
Three-tier persistent store of what ARIA is trying to do.

  standing  — durable, set by operator (months): "ship v12", "earn ₹X"
  short_term — auto-derived (days/weeks): "draft a LinkedIn About"
  atomic    — concrete dispatches (minutes/hours): "open browser ..."

Used by ``core/executive.py`` (picks the next goal at every tick) and
the inner-monologue (reads top standing/short-term goals so the
proactive prompts are anchored in real direction, not noise).

Storage: SQLite at ``~/aria/memory/goals.db`` — same shape as
``trust_ladder`` and ``skill_metrics``. No new dep.

Closing a goal is append-only via the ``status`` column; we never
DELETE rows so the audit trail stays intact.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger("ARIA.goal_stack")

DEFAULT_DB_PATH = Path.home() / "aria" / "memory" / "goals.db"


# ────────────────────────────────────────────────────────────────────────
#  Datatypes
# ────────────────────────────────────────────────────────────────────────


class GoalKind(str, Enum):
    STANDING = "standing"
    SHORT_TERM = "short_term"
    ATOMIC = "atomic"


class GoalStatus(str, Enum):
    OPEN = "open"
    PAUSED = "paused"
    DONE = "done"
    DROPPED = "dropped"


class Goal(BaseModel):
    """A goal in the stack. Pure data; no DB handles inside."""

    model_config = ConfigDict(use_enum_values=True)

    id: int
    kind: GoalKind
    title: str
    description: str = ""
    parent_id: Optional[int] = None
    priority: int = Field(3, ge=1, le=5)
    confidence: float = Field(0.5, ge=0.0, le=1.0)
    status: GoalStatus = GoalStatus.OPEN
    created_at: datetime
    updated_at: datetime
    next_check_at: Optional[datetime] = None
    last_progress_at: Optional[datetime] = None
    success_metric: str = ""
    evidence_links: list[str] = Field(default_factory=list)


@dataclass
class AuditEntry:
    timestamp: datetime
    goal_id: int
    action: str
    note: str = ""


# ────────────────────────────────────────────────────────────────────────
#  Schema
# ────────────────────────────────────────────────────────────────────────


_SCHEMA = """
CREATE TABLE IF NOT EXISTS goals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL CHECK(kind IN ('standing','short_term','atomic')),
    title           TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    parent_id       INTEGER REFERENCES goals(id),
    priority        INTEGER NOT NULL DEFAULT 3,
    confidence      REAL NOT NULL DEFAULT 0.5,
    status          TEXT NOT NULL DEFAULT 'open',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    next_check_at   TEXT,
    last_progress_at TEXT,
    success_metric  TEXT NOT NULL DEFAULT '',
    evidence_links  TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_goals_kind_status ON goals(kind, status);
CREATE INDEX IF NOT EXISTS idx_goals_next_check ON goals(next_check_at);
CREATE INDEX IF NOT EXISTS idx_goals_parent ON goals(parent_id);

CREATE TABLE IF NOT EXISTS goals_audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    goal_id     INTEGER NOT NULL,
    action      TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    timestamp   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_goal ON goals_audit(goal_id);
"""


# ────────────────────────────────────────────────────────────────────────
#  GoalStack
# ────────────────────────────────────────────────────────────────────────


class GoalStack:
    """SQLite-backed three-tier goal store. Singleton-friendly."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path).expanduser()
        self._lock = threading.RLock()
        self._initialized = False

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self._ensure_db()
        conn = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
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

    # ── CRUD ─────────────────────────────────────────────────────────

    def add(
        self,
        *,
        kind: GoalKind,
        title: str,
        description: str = "",
        parent_id: Optional[int] = None,
        priority: int = 3,
        confidence: float = 0.5,
        success_metric: str = "",
        next_check_at: Optional[datetime] = None,
        evidence_links: Optional[list[str]] = None,
    ) -> Goal:
        now = _utcnow()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO goals
                    (kind, title, description, parent_id, priority,
                     confidence, status, created_at, updated_at,
                     next_check_at, success_metric, evidence_links)
                VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)
                """,
                (
                    _kind_str(kind),
                    title,
                    description,
                    parent_id,
                    int(priority),
                    float(confidence),
                    now.isoformat(timespec="seconds"),
                    now.isoformat(timespec="seconds"),
                    next_check_at.isoformat(timespec="seconds")
                    if next_check_at
                    else None,
                    success_metric,
                    json.dumps(evidence_links or []),
                ),
            )
            goal_id = int(cur.lastrowid)
            self._record_audit(conn, goal_id, "added", note=title)
        return self.get(goal_id)  # type: ignore[return-value]

    def update(self, goal_id: int, **fields: Any) -> Optional[Goal]:
        if not fields:
            return self.get(goal_id)

        allowed = {
            "title",
            "description",
            "priority",
            "confidence",
            "status",
            "next_check_at",
            "last_progress_at",
            "success_metric",
            "evidence_links",
            "parent_id",
        }
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"unknown goal fields: {sorted(bad)}")

        sets: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key == "evidence_links" and not isinstance(value, str):
                value = json.dumps(value)
            elif key in {"next_check_at", "last_progress_at"} and isinstance(
                value, datetime
            ):
                value = value.isoformat(timespec="seconds")
            elif key == "status" and isinstance(value, GoalStatus):
                value = value.value
            sets.append(f"{key} = ?")
            values.append(value)

        sets.append("updated_at = ?")
        values.append(_utcnow().isoformat(timespec="seconds"))
        values.append(goal_id)

        with self._connect() as conn:
            conn.execute(
                f"UPDATE goals SET {', '.join(sets)} WHERE id = ?",
                values,
            )
            self._record_audit(conn, goal_id, "updated", note=", ".join(sorted(fields)))
        return self.get(goal_id)

    def get(self, goal_id: int) -> Optional[Goal]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM goals WHERE id = ?", (goal_id,)
            ).fetchone()
        return _row_to_goal(row) if row else None

    def list(
        self,
        *,
        kind: Optional[GoalKind] = None,
        status: Optional[GoalStatus] = GoalStatus.OPEN,
        parent_id: Optional[int] = None,
        limit: int = 100,
    ) -> list[Goal]:
        clauses: list[str] = []
        params: list[Any] = []
        if kind is not None:
            clauses.append("kind = ?")
            params.append(_kind_str(kind))
        if status is not None:
            clauses.append("status = ?")
            params.append(_status_str(status))
        if parent_id is not None:
            clauses.append("parent_id = ?")
            params.append(parent_id)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM goals {where} "
            "ORDER BY priority DESC, COALESCE(last_progress_at, created_at) DESC LIMIT ?"
        )
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_row_to_goal(row) for row in rows]

    def descendants(
        self, parent_id: int, *, status: Optional[GoalStatus] = GoalStatus.OPEN
    ) -> list[Goal]:
        return self.list(parent_id=parent_id, status=status)

    def pick_next(
        self,
        *,
        kind: Optional[GoalKind] = None,
        tau_days: float = 7.0,
    ) -> Optional[Goal]:
        """Highest scoring open goal. Score = priority * exp(-age_days / tau)."""

        candidates = self.list(kind=kind, status=GoalStatus.OPEN, limit=200)
        if not candidates:
            return None

        now = _utcnow()
        best: Optional[Goal] = None
        best_score = -1.0
        for g in candidates:
            anchor = g.last_progress_at or g.created_at
            anchor = _ensure_aware(anchor)
            age_days = max(0.0, (now - anchor).total_seconds() / 86400.0)
            score = float(g.priority) * math.exp(-age_days / max(tau_days, 0.5))
            if score > best_score:
                best_score = score
                best = g
        return best

    def mark_progress(self, goal_id: int, *, note: str = "") -> Optional[Goal]:
        now = _utcnow()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE goals
                SET last_progress_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    now.isoformat(timespec="seconds"),
                    now.isoformat(timespec="seconds"),
                    goal_id,
                ),
            )
            if cur.rowcount:
                self._record_audit(conn, goal_id, "progress", note=note)
        return self.get(goal_id)

    def close(
        self,
        goal_id: int,
        *,
        status: GoalStatus = GoalStatus.DONE,
        note: str = "",
    ) -> Optional[Goal]:
        if status not in {GoalStatus.DONE, GoalStatus.DROPPED, GoalStatus.PAUSED}:
            raise ValueError(f"close() needs done/dropped/paused; got {status}")
        return self.update(goal_id, status=status, last_progress_at=_utcnow())

    def audit(self, *, limit: int = 20) -> list[AuditEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM goals_audit ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [
            AuditEntry(
                timestamp=datetime.fromisoformat(row["timestamp"]),
                goal_id=int(row["goal_id"]),
                action=row["action"],
                note=row["note"],
            )
            for row in rows
        ]

    def counts_by_kind(
        self, *, status: Optional[GoalStatus] = GoalStatus.OPEN
    ) -> dict[str, int]:
        clauses = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(_status_str(status))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT kind, COUNT(*) AS n FROM goals {where} GROUP BY kind"
        out: dict[str, int] = {k.value: 0 for k in GoalKind}
        with self._connect() as conn:
            for row in conn.execute(sql, params).fetchall():
                out[row["kind"]] = int(row["n"])
        return out

    # ── seeding from identity.yaml ──────────────────────────────────

    def seed_from_identity(self, identity_yaml_path: Path) -> int:
        """Idempotently seed standing goals from ``identity.yaml``.

        Reads ``goals.standing: [{title: ..., priority: ...}, ...]`` and
        adds any titles not already present. Returns the number of new
        goals inserted.
        """

        if not identity_yaml_path.exists():
            return 0
        try:
            data = yaml.safe_load(identity_yaml_path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            log.warning("identity.yaml parse failed for goal seeding: %s", exc)
            return 0
        standing = (data.get("goals") or {}).get("standing") or []
        if not isinstance(standing, list):
            log.warning(
                "identity.yaml goals.standing must be a list, got %s", type(standing)
            )
            return 0

        existing_titles = {
            g.title.strip().lower()
            for g in self.list(kind=GoalKind.STANDING, status=None, limit=500)
        }
        n = 0
        for entry in standing:
            if isinstance(entry, str):
                title = entry.strip()
                priority = 3
                description = ""
            elif isinstance(entry, dict):
                title = str(entry.get("title", "")).strip()
                priority = int(entry.get("priority", 3))
                description = str(entry.get("description", ""))
            else:
                continue
            if not title or title.lower() in existing_titles:
                continue
            self.add(
                kind=GoalKind.STANDING,
                title=title,
                description=description,
                priority=priority,
            )
            existing_titles.add(title.lower())
            n += 1
        return n

    # ── internals ───────────────────────────────────────────────────

    def _record_audit(
        self,
        conn: sqlite3.Connection,
        goal_id: int,
        action: str,
        *,
        note: str = "",
    ) -> None:
        conn.execute(
            """
            INSERT INTO goals_audit (goal_id, action, note, timestamp)
            VALUES (?, ?, ?, ?)
            """,
            (goal_id, action, note, _utcnow().isoformat(timespec="seconds")),
        )


# ────────────────────────────────────────────────────────────────────────
#  Helpers + singleton
# ────────────────────────────────────────────────────────────────────────


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _kind_str(kind: GoalKind | str) -> str:
    return kind.value if isinstance(kind, GoalKind) else str(kind)


def _status_str(status: GoalStatus | str) -> str:
    return status.value if isinstance(status, GoalStatus) else str(status)


def _row_to_goal(row: sqlite3.Row) -> Goal:
    return Goal(
        id=int(row["id"]),
        kind=GoalKind(row["kind"]),
        title=row["title"],
        description=row["description"] or "",
        parent_id=int(row["parent_id"]) if row["parent_id"] is not None else None,
        priority=int(row["priority"]),
        confidence=float(row["confidence"]),
        status=GoalStatus(row["status"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
        next_check_at=datetime.fromisoformat(row["next_check_at"])
        if row["next_check_at"]
        else None,
        last_progress_at=datetime.fromisoformat(row["last_progress_at"])
        if row["last_progress_at"]
        else None,
        success_metric=row["success_metric"] or "",
        evidence_links=json.loads(row["evidence_links"] or "[]"),
    )


_lock = threading.Lock()
_stack: Optional[GoalStack] = None


def get_stack(*, db_path: Optional[Path] = None) -> GoalStack:
    """Process-wide ``GoalStack`` singleton."""
    global _stack
    with _lock:
        if _stack is None or db_path is not None:
            _stack = GoalStack(db_path or DEFAULT_DB_PATH)
        return _stack


__all__ = [
    "AuditEntry",
    "Goal",
    "GoalKind",
    "GoalStack",
    "GoalStatus",
    "DEFAULT_DB_PATH",
    "get_stack",
]
