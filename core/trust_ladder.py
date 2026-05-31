"""
ARIA v12 — Trust ladder
══════════════════════════════════════════════════════════════════════
Tracks operator confirmations of skill invocations and auto-promotes
shapes that have been confirmed N times so the operator stops being
asked about routine actions.

Five tiers (matches ``core.skill_schema.TrustTier``):

  0  read-only           — never gated
  1  reversible          — never gated
  2  outbound            — dry-run + confirm; auto-promotes after N ok's
  3  destructive         — always confirm; never auto-promotes
  4  first-time tool     — always confirm with a one-line "what this
                            will touch" summary

The ladder is keyed by ``(skill_name, input_hash)`` so the operator
can blanket-trust "send a self-test email to me" without having
trusted "send anything to anyone".

Storage: SQLite at ``memory/trust_ladder.db`` (created lazily). The
database is intentionally simple — two tables, no migrations.

CLI: ``aria trust list / audit / promote / demote / check``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal, Optional

from core.skill_schema import TrustTier

log = logging.getLogger("ARIA.trust_ladder")

DEFAULT_DB_PATH = Path.home() / "aria" / "memory" / "trust_ladder.db"


# ────────────────────────────────────────────────────────────────────────
#  Datatypes
# ────────────────────────────────────────────────────────────────────────


Decision = Literal["allow", "dry_run", "ask"]


@dataclass(frozen=True)
class TrustQuery:
    skill_name: str
    input_hash: str
    declared_tier: TrustTier
    promotion_threshold: int = 3


@dataclass(frozen=True)
class TrustVerdict:
    decision: Decision
    effective_tier: TrustTier
    reason: str


@dataclass
class ConfirmationRow:
    skill_name: str
    input_hash: str
    channel: str
    decision: bool
    timestamp: datetime
    note: Optional[str] = None


@dataclass
class PromotionRow:
    skill_name: str
    input_hash: str
    promoted_to: TrustTier
    promoted_at: datetime
    reason: str


def hash_input(
    args: list[str] | None = None, kwargs: dict[str, Any] | None = None
) -> str:
    """Deterministic hash of a (argv, kwargs) pair.

    Used as the trust ladder key so "send X to Y" and "send Y to X"
    are treated as different shapes.
    """

    payload = {
        "args": list(args or []),
        "kwargs": dict(sorted((kwargs or {}).items())),
    }
    blob = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


# ────────────────────────────────────────────────────────────────────────
#  Schema
# ────────────────────────────────────────────────────────────────────────


_SCHEMA = """
CREATE TABLE IF NOT EXISTS confirmations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name  TEXT NOT NULL,
    input_hash  TEXT NOT NULL,
    channel     TEXT NOT NULL,
    decision    INTEGER NOT NULL,        -- 1 = confirmed, 0 = denied
    note        TEXT,
    timestamp   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_confirmations_lookup
    ON confirmations(skill_name, input_hash, decision);

CREATE TABLE IF NOT EXISTS promotions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name  TEXT NOT NULL,
    input_hash  TEXT NOT NULL,
    promoted_to INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    promoted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_promotions_lookup
    ON promotions(skill_name, input_hash);
"""


# ────────────────────────────────────────────────────────────────────────
#  TrustLadder
# ────────────────────────────────────────────────────────────────────────


class TrustLadder:
    """SQLite-backed trust store with safe defaults.

    Failure modes:
      * DB unreachable → fail-closed: every tier ≥ 2 returns ``ask``.
      * Tier 3 (destructive) → never auto-promotes, even on N ok's.
      * Tier 4 (first-time)  → always returns ``ask`` with a summary
        request.
    """

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path).expanduser()
        self._lock = threading.RLock()
        self._initialized = False

    # ── lifecycle ────────────────────────────────────────────────────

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

    # ── public API ───────────────────────────────────────────────────

    def check(self, query: TrustQuery) -> TrustVerdict:
        """Return what the executor should do for this invocation."""

        # Tiers 0/1 always allow.
        if int(query.declared_tier) <= int(TrustTier.REVERSIBLE):
            return TrustVerdict(
                decision="allow",
                effective_tier=query.declared_tier,
                reason=f"tier {query.declared_tier.name.lower()} runs without confirmation",
            )

        if query.declared_tier == TrustTier.FIRST_TIME:
            return TrustVerdict(
                decision="ask",
                effective_tier=TrustTier.FIRST_TIME,
                reason="first-time tool always asks",
            )

        # Tier 2 may have been auto-promoted (down to 1).
        try:
            effective = self._effective_tier(query)
        except sqlite3.Error as exc:
            log.warning("trust DB error, failing closed: %s", exc)
            return TrustVerdict("ask", query.declared_tier, f"db error: {exc}")

        if effective == TrustTier.REVERSIBLE:
            return TrustVerdict(
                "allow",
                effective,
                f"trust ladder promoted {query.skill_name}/{query.input_hash} to reversible",
            )

        if effective == TrustTier.OUTBOUND:
            return TrustVerdict(
                "dry_run",
                effective,
                "tier outbound: dry-run, then confirm",
            )

        # tier 3 destructive — always ask
        return TrustVerdict(
            "ask",
            effective,
            "tier destructive: explicit confirmation required every time",
        )

    def record_confirmation(
        self,
        skill_name: str,
        input_hash: str,
        *,
        channel: str,
        decision: bool,
        note: Optional[str] = None,
    ) -> None:
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO confirmations
                        (skill_name, input_hash, channel, decision, note, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (skill_name, input_hash, channel, int(bool(decision)), note, ts),
                )
        except sqlite3.Error as exc:
            log.warning("could not record confirmation: %s", exc)

    def maybe_promote(
        self,
        query: TrustQuery,
        *,
        threshold: Optional[int] = None,
    ) -> Optional[TrustTier]:
        """Promote a shape one tier lower if it has enough confirmations.

        Returns the new effective tier, or ``None`` if no promotion
        happened. Tier 3 never auto-promotes.
        """

        if query.declared_tier == TrustTier.DESTRUCTIVE:
            return None
        if query.declared_tier <= TrustTier.REVERSIBLE:
            return None

        n = threshold if threshold is not None else query.promotion_threshold
        if n <= 0:
            return None

        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT COUNT(*) AS confirmed_count
                    FROM confirmations
                    WHERE skill_name = ?
                      AND input_hash = ?
                      AND decision = 1
                    """,
                    (query.skill_name, query.input_hash),
                ).fetchone()
                confirmed = int(rows["confirmed_count"])
        except sqlite3.Error as exc:
            log.warning("trust promotion query failed: %s", exc)
            return None

        if confirmed < n:
            return None

        # Already promoted? Don't double-promote.
        existing = self._effective_tier(query)
        if existing < query.declared_tier:
            return existing

        new_tier = TrustTier(int(query.declared_tier) - 1)
        self._record_promotion(
            query.skill_name,
            query.input_hash,
            new_tier,
            reason=f"auto-promoted after {confirmed} confirmations",
        )
        return new_tier

    def manual_promote(
        self,
        skill_name: str,
        *,
        target_tier: TrustTier = TrustTier.REVERSIBLE,
        input_hash: str = "*",
        reason: str = "operator manually promoted",
    ) -> None:
        self._record_promotion(skill_name, input_hash, target_tier, reason=reason)

    def manual_demote(self, skill_name: str, *, input_hash: str = "*") -> int:
        """Drop every promotion row for ``skill_name``. Returns rows deleted."""
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM promotions WHERE skill_name = ? AND input_hash = ?",
                    (skill_name, input_hash),
                )
                return cur.rowcount or 0
        except sqlite3.Error as exc:
            log.warning("trust demote failed: %s", exc)
            return 0

    def audit(
        self,
        *,
        skill_name: Optional[str] = None,
        limit: int = 20,
    ) -> list[ConfirmationRow]:
        try:
            with self._connect() as conn:
                if skill_name:
                    rows = conn.execute(
                        """
                        SELECT * FROM confirmations
                        WHERE skill_name = ?
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (skill_name, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM confirmations ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
        except sqlite3.Error as exc:
            log.warning("trust audit failed: %s", exc)
            return []
        return [
            ConfirmationRow(
                skill_name=row["skill_name"],
                input_hash=row["input_hash"],
                channel=row["channel"],
                decision=bool(row["decision"]),
                note=row["note"],
                timestamp=datetime.fromisoformat(row["timestamp"]),
            )
            for row in rows
        ]

    def list_promotions(self) -> list[PromotionRow]:
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM promotions ORDER BY id DESC"
                ).fetchall()
        except sqlite3.Error as exc:
            log.warning("trust promotions list failed: %s", exc)
            return []
        return [
            PromotionRow(
                skill_name=row["skill_name"],
                input_hash=row["input_hash"],
                promoted_to=TrustTier(int(row["promoted_to"])),
                promoted_at=datetime.fromisoformat(row["promoted_at"]),
                reason=row["reason"],
            )
            for row in rows
        ]

    # ── internals ────────────────────────────────────────────────────

    def _effective_tier(self, query: TrustQuery) -> TrustTier:
        """Lowest declared/promoted tier for this (name, hash)."""
        try:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT MIN(promoted_to) AS lowest
                    FROM promotions
                    WHERE skill_name = ?
                      AND (input_hash = ? OR input_hash = '*')
                    """,
                    (query.skill_name, query.input_hash),
                ).fetchone()
        except sqlite3.Error:
            return query.declared_tier
        if row is None or row["lowest"] is None:
            return query.declared_tier
        return TrustTier(min(int(row["lowest"]), int(query.declared_tier)))

    def _record_promotion(
        self,
        skill_name: str,
        input_hash: str,
        new_tier: TrustTier,
        *,
        reason: str,
    ) -> None:
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO promotions
                        (skill_name, input_hash, promoted_to, reason, promoted_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (skill_name, input_hash, int(new_tier), reason, ts),
                )
        except sqlite3.Error as exc:
            log.warning("could not record promotion: %s", exc)


# ────────────────────────────────────────────────────────────────────────
#  Singleton
# ────────────────────────────────────────────────────────────────────────


_lock = threading.Lock()
_ladder: Optional[TrustLadder] = None


def get_ladder(*, db_path: Optional[Path] = None) -> TrustLadder:
    global _ladder
    with _lock:
        if _ladder is None or db_path is not None:
            _ladder = TrustLadder(db_path or DEFAULT_DB_PATH)
        return _ladder


# ────────────────────────────────────────────────────────────────────────
#  CLI — `aria trust …`
# ────────────────────────────────────────────────────────────────────────


def _format_audit_row(row: ConfirmationRow) -> str:
    decision = "✓" if row.decision else "✗"
    note = f" ({row.note})" if row.note else ""
    return (
        f"  {row.timestamp.isoformat(timespec='seconds')}  "
        f"{decision} {row.skill_name:<26}  "
        f"hash={row.input_hash[:8]}  via {row.channel}{note}"
    )


def cmd_audit(args: argparse.Namespace) -> int:
    ladder = get_ladder()
    rows = ladder.audit(skill_name=args.skill, limit=args.limit)
    if not rows:
        print("(no confirmations yet)")
        return 0
    for row in rows:
        print(_format_audit_row(row))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    ladder = get_ladder()
    promos = ladder.list_promotions()
    if not promos:
        print("(no manual or auto promotions yet)")
        return 0
    print("promotions:")
    for p in promos:
        print(
            f"  {p.promoted_at.isoformat(timespec='seconds')}  "
            f"{p.skill_name:<26} hash={p.input_hash[:8]}  "
            f"→ {p.promoted_to.name.lower()}  ({p.reason})"
        )
    return 0


def cmd_promote(args: argparse.Namespace) -> int:
    ladder = get_ladder()
    target = TrustTier(args.tier) if args.tier is not None else TrustTier.REVERSIBLE
    ladder.manual_promote(
        args.skill,
        target_tier=target,
        input_hash=args.input_hash,
        reason=args.reason or "operator manually promoted via CLI",
    )
    print(f"promoted {args.skill} → {target.name.lower()} for hash={args.input_hash}")
    return 0


def cmd_demote(args: argparse.Namespace) -> int:
    ladder = get_ladder()
    n = ladder.manual_demote(args.skill, input_hash=args.input_hash)
    print(f"demoted {args.skill}: removed {n} promotion(s)")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    ladder = get_ladder()
    tier = TrustTier(args.tier) if args.tier is not None else TrustTier.OUTBOUND
    verdict = ladder.check(
        TrustQuery(
            skill_name=args.skill,
            input_hash=args.input_hash,
            declared_tier=tier,
        )
    )
    print(
        f"{verdict.decision.upper():9s}  "
        f"effective={verdict.effective_tier.name.lower():11s}  "
        f"{verdict.reason}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aria trust")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="list promotions")
    p_list.set_defaults(func=cmd_list)

    p_audit = sub.add_parser("audit", help="recent confirmations")
    p_audit.add_argument("skill", nargs="?", default=None)
    p_audit.add_argument("--limit", type=int, default=20)
    p_audit.set_defaults(func=cmd_audit)

    p_promote = sub.add_parser("promote", help="manually promote a skill")
    p_promote.add_argument("skill")
    p_promote.add_argument(
        "--tier", type=int, default=None, help="target tier (default 1 = reversible)"
    )
    p_promote.add_argument(
        "--input-hash",
        default="*",
        help="apply to a specific input shape; default '*' = blanket",
    )
    p_promote.add_argument("--reason", default=None)
    p_promote.set_defaults(func=cmd_promote)

    p_demote = sub.add_parser("demote", help="remove promotions for a skill")
    p_demote.add_argument("skill")
    p_demote.add_argument("--input-hash", default="*")
    p_demote.set_defaults(func=cmd_demote)

    p_check = sub.add_parser("check", help="dry-run a trust check")
    p_check.add_argument("skill")
    p_check.add_argument("--input-hash", default="probe")
    p_check.add_argument("--tier", type=int, default=None)
    p_check.set_defaults(func=cmd_check)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
