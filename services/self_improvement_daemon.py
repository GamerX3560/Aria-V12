"""ARIA v12 Phase E — Self-improvement daemon.

Once-per-day pass that:

1. Pulls the last 24h of skill invocations from
   ``memory/skill_metrics.db`` + ``memory/exec_history.jsonl``.
2. Clusters failures by ``(skill_name, failure_tag)``.
3. Routes each cluster by tag to the right remediation lane:
     - ``prompt_bug``       → GEPA queue
     - ``skill_bug``         → Genesis queue
     - ``tool_missing``      → skill-discovery queue
     - ``verifier_blocked``  → "review verifier rule" alert
     - ``runtime_error``     → "investigate runtime" alert
     - ``timeout``           → "raise timeout?" suggestion
     - ``trust_blocked``     → informational
     - ``ambiguous_input``   → "needs clarifying-question loop"
4. For prompts promoted in the last 7 days that have regressed
   ≥ 10 percentage points in success rate, calls
   ``core.prompt_versions.revert_last_promotion`` (auto-rollback).

Routing is **alert-only** in v12.0 — the daemon writes a
``~/aria/memory/improvement_queue.jsonl`` line per cluster. Live
remediation runs when the operator invokes
``aria gepa --apply <skill>`` / ``aria evolve <skill>``. Auto-rollback
is the one exception: it's the cheapest reversal we have, and the
threshold is conservative.

All steps are wrapped in try/except. The daemon never crashes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("ARIA.self_improvement")

ARIA_DIR = Path.home() / "aria"
DEFAULT_QUEUE_PATH = ARIA_DIR / "memory" / "improvement_queue.jsonl"
DEFAULT_EXEC_HISTORY = ARIA_DIR / "memory" / "exec_history.jsonl"

# Tags → remediation lanes
ROUTING: dict[str, str] = {
    "prompt_bug": "gepa",
    "skill_bug": "genesis",
    "tool_missing": "skill_discovery",
    "verifier_blocked": "verifier_review",
    "runtime_error": "runtime_investigate",
    "timeout": "timeout_review",
    "trust_blocked": "informational",
    "ambiguous_input": "self_grounding",
}


# ─────────────────────────────────────────────────────────────────────
#  Data classes
# ─────────────────────────────────────────────────────────────────────


@dataclass
class FailureCluster:
    skill_name: str
    failure_tag: str
    count: int
    recent_input_hashes: list[str] = field(default_factory=list)
    recent_summaries: list[str] = field(default_factory=list)
    p50_elapsed_ms: int = 0
    p90_elapsed_ms: int = 0
    last_seen_at: Optional[str] = None

    @property
    def lane(self) -> str:
        return ROUTING.get(self.failure_tag, "informational")

    @property
    def digest(self) -> str:
        """Stable hash for dedupe within a 24h window."""
        payload = {
            "s": self.skill_name,
            "t": self.failure_tag,
            "c": min(self.count, 10),
            "h": sorted(self.recent_input_hashes)[:3],
        }
        blob = json.dumps(payload, sort_keys=True).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()[:12]


@dataclass
class DaemonReport:
    started_at: datetime
    elapsed_s: float = 0.0
    clusters_emitted: int = 0
    rollbacks_applied: int = 0
    rollback_candidates: int = 0
    skipped_reason: Optional[str] = None
    failures: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "elapsed_s": round(self.elapsed_s, 3),
            "clusters_emitted": self.clusters_emitted,
            "rollbacks_applied": self.rollbacks_applied,
            "rollback_candidates": self.rollback_candidates,
            "skipped_reason": self.skipped_reason,
            "failures": list(self.failures),
        }


# ─────────────────────────────────────────────────────────────────────
#  Daemon
# ─────────────────────────────────────────────────────────────────────


@dataclass
class DaemonConfig:
    enabled: bool = True
    auto_rollback: bool = True
    rollback_window_days: int = 7
    rollback_min_invocations: int = 20
    rollback_drop_pp: float = 10.0  # percentage points
    queue_path: Path = DEFAULT_QUEUE_PATH
    exec_history_path: Path = DEFAULT_EXEC_HISTORY
    daily_at: str = "03:30"  # local


class SelfImprovementDaemon:
    """Once-per-day failure clustering + auto-rollback runner."""

    def __init__(
        self,
        *,
        config: Optional[DaemonConfig] = None,
        metrics: Any = None,
        prompt_store: Any = None,
        clock_now: Optional[Any] = None,
    ) -> None:
        self.config = config or DaemonConfig()
        self._metrics = metrics
        self._prompt_store = prompt_store
        self._clock_now = clock_now or (lambda: datetime.now(timezone.utc))
        self._last_report: Optional[DaemonReport] = None

    # ── public API ───────────────────────────────────────────────────

    def run_once(self) -> DaemonReport:
        report = DaemonReport(started_at=self._clock_now())
        started_perf = time.perf_counter()

        if not self.config.enabled:
            report.skipped_reason = "disabled"
            report.elapsed_s = time.perf_counter() - started_perf
            self._last_report = report
            return report

        try:
            rows = self._load_recent_invocations(hours=24)
        except Exception as exc:
            log.exception("[improve] could not load metrics")
            report.failures.append({"step": "load_invocations", "error": str(exc)})
            rows = []

        clusters = self._cluster(rows)

        try:
            self._write_queue(clusters)
            report.clusters_emitted = len(clusters)
        except Exception as exc:
            log.exception("[improve] queue write failed")
            report.failures.append({"step": "write_queue", "error": str(exc)})

        if self.config.auto_rollback:
            try:
                applied, candidates = self._auto_rollback(rows)
                report.rollbacks_applied = applied
                report.rollback_candidates = candidates
            except Exception as exc:
                log.exception("[improve] auto-rollback failed")
                report.failures.append({"step": "auto_rollback", "error": str(exc)})

        report.elapsed_s = time.perf_counter() - started_perf
        self._last_report = report
        return report

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "auto_rollback": self.config.auto_rollback,
            "queue_path": str(self.config.queue_path),
            "last_report": self._last_report.as_dict() if self._last_report else None,
        }

    # ── steps ────────────────────────────────────────────────────────

    def _load_recent_invocations(self, *, hours: int) -> list[Any]:
        if self._metrics is None:
            from core.skill_metrics import get_metrics

            self._metrics = get_metrics()
        cutoff = self._clock_now() - timedelta(hours=hours)
        try:
            with self._metrics._connect() as conn:  # type: ignore[attr-defined]
                rows = conn.execute(
                    """
                    SELECT * FROM invocations
                    WHERE started_at >= ?
                    ORDER BY started_at ASC
                    """,
                    (cutoff.isoformat(timespec="seconds"),),
                ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error as exc:
            log.warning("[improve] sqlite read failed: %s", exc)
            return []

    def _cluster(self, rows: list[dict[str, Any]]) -> list[FailureCluster]:
        groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            tag = (row.get("failure_tag") or "ok").strip().lower()
            if tag in ("ok", "", None):
                continue
            key = (row.get("skill_name") or "<unknown>", tag)
            groups[key].append(row)

        clusters: list[FailureCluster] = []
        for (skill, tag), items in groups.items():
            elapsed = sorted(int(r.get("elapsed_ms") or 0) for r in items)
            p50 = _percentile(elapsed, 0.5)
            p90 = _percentile(elapsed, 0.9)
            recent = sorted(
                items,
                key=lambda r: r.get("started_at") or "",
                reverse=True,
            )[:5]
            clusters.append(
                FailureCluster(
                    skill_name=skill,
                    failure_tag=tag,
                    count=len(items),
                    recent_input_hashes=[
                        (r.get("input_hash") or "")[:12] for r in recent
                    ],
                    recent_summaries=[
                        (r.get("summary") or "").split("\n")[0][:200] for r in recent
                    ],
                    p50_elapsed_ms=int(p50),
                    p90_elapsed_ms=int(p90),
                    last_seen_at=recent[0].get("started_at") if recent else None,
                )
            )

        # Highest-count clusters first
        clusters.sort(key=lambda c: c.count, reverse=True)
        return clusters

    def _write_queue(self, clusters: list[FailureCluster]) -> None:
        if not clusters:
            return

        path = Path(self.config.queue_path)
        path.parent.mkdir(parents=True, exist_ok=True)

        existing_digests = self._read_recent_digests(path, hours=24)

        with path.open("a", encoding="utf-8") as fh:
            now = self._clock_now().isoformat(timespec="seconds")
            for cluster in clusters:
                digest = cluster.digest
                if digest in existing_digests:
                    continue
                row = {
                    "ts": now,
                    "digest": digest,
                    "skill": cluster.skill_name,
                    "tag": cluster.failure_tag,
                    "lane": cluster.lane,
                    "count": cluster.count,
                    "p50_ms": cluster.p50_elapsed_ms,
                    "p90_ms": cluster.p90_elapsed_ms,
                    "recent_input_hashes": cluster.recent_input_hashes,
                    "recent_summaries": cluster.recent_summaries,
                }
                fh.write(json.dumps(row) + "\n")

    @staticmethod
    def _read_recent_digests(path: Path, *, hours: int) -> set[str]:
        out: set[str] = set()
        if not path.exists():
            return out
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        try:
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except Exception:
                        continue
                    ts_str = record.get("ts") or ""
                    try:
                        ts = datetime.fromisoformat(ts_str)
                    except Exception:
                        continue
                    if ts >= cutoff and "digest" in record:
                        out.add(record["digest"])
        except Exception as exc:  # pragma: no cover
            log.debug("[improve] queue read failed: %s", exc)
        return out

    # ── auto-rollback ────────────────────────────────────────────────

    def _auto_rollback(self, rows: list[dict[str, Any]]) -> tuple[int, int]:
        """Revert prompt promotions that regressed.

        Returns (applied_count, candidate_count).
        """

        if self._prompt_store is None:
            try:
                from core.prompt_versions import get_store

                self._prompt_store = get_store()
            except Exception as exc:
                log.warning("[improve] prompt store unavailable: %s", exc)
                return 0, 0

        applied = 0
        candidates = 0

        # Find recent promotions
        try:
            with self._prompt_store._conn() as conn:  # type: ignore[attr-defined]
                cutoff_ts = (
                    self._clock_now() - timedelta(days=self.config.rollback_window_days)
                ).timestamp()
                promo_rows = conn.execute(
                    """
                    SELECT name, version, body, score, promoted_at
                    FROM prompts
                    WHERE promoted = 1 AND promoted_at >= ?
                    """,
                    (cutoff_ts,),
                ).fetchall()
        except Exception as exc:
            log.warning("[improve] prompt promotion read failed: %s", exc)
            return 0, 0

        for promo in promo_rows:
            if isinstance(promo, sqlite3.Row):
                name = promo["name"]
                promoted_at = promo["promoted_at"]
            elif isinstance(promo, dict):
                name = promo.get("name")
                promoted_at = promo.get("promoted_at")
            else:
                name = promo[0]
                promoted_at = promo[4]
            if not name or not promoted_at:
                continue

            try:
                promoted_dt = datetime.fromtimestamp(
                    float(promoted_at), tz=timezone.utc
                )
            except Exception:
                continue

            post_rows = [
                r
                for r in rows
                if (r.get("skill_name") or "") == name
                and _parse_iso(r.get("started_at")) >= promoted_dt
            ]
            if len(post_rows) < self.config.rollback_min_invocations:
                continue

            candidates += 1
            post_success = sum(1 for r in post_rows if r.get("verified")) / len(
                post_rows
            )

            # Pre-promotion baseline: same window length BEFORE promotion
            window = self._clock_now() - promoted_dt
            pre_start = promoted_dt - window
            pre_rows = self._load_invocations_in_window(name, pre_start, promoted_dt)
            if not pre_rows:
                continue
            pre_success = sum(1 for r in pre_rows if r.get("verified")) / len(pre_rows)

            drop_pp = (pre_success - post_success) * 100.0
            if drop_pp < self.config.rollback_drop_pp:
                continue

            try:
                msg = self._prompt_store.revert_last_promotion(name)
                applied += 1
                self._record_rollback(name, drop_pp, msg)
            except Exception as exc:
                log.warning("[improve] rollback %s failed: %s", name, exc)

        return applied, candidates

    def _load_invocations_in_window(
        self,
        skill_name: str,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        if self._metrics is None:
            return []
        try:
            with self._metrics._connect() as conn:  # type: ignore[attr-defined]
                rows = conn.execute(
                    """
                    SELECT * FROM invocations
                    WHERE skill_name = ?
                      AND started_at >= ?
                      AND started_at < ?
                    """,
                    (
                        skill_name,
                        start.isoformat(timespec="seconds"),
                        end.isoformat(timespec="seconds"),
                    ),
                ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error:
            return []

    def _record_rollback(
        self,
        name: str,
        drop_pp: float,
        message: str,
    ) -> None:
        path = Path(self.config.queue_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": self._clock_now().isoformat(timespec="seconds"),
            "lane": "auto_rollback",
            "skill": name,
            "drop_pp": round(drop_pp, 2),
            "message": message,
        }
        try:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
        except Exception as exc:  # pragma: no cover
            log.warning("[improve] could not record rollback: %s", exc)

        try:
            with self.config.exec_history_path.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": self._clock_now().isoformat(timespec="seconds"),
                            "kind": "self_improvement.rollback",
                            "skill": name,
                            "drop_pp": round(drop_pp, 2),
                            "message": message,
                        }
                    )
                    + "\n"
                )
        except Exception as exc:  # pragma: no cover
            log.debug("[improve] could not append exec_history: %s", exc)


# ─────────────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────────────


def _percentile(sorted_values: list[int], p: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    index = int(round(p * (len(sorted_values) - 1)))
    return float(sorted_values[index])


def _parse_iso(value: Any) -> datetime:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except Exception:
            pass
    return datetime.now(timezone.utc)


# ─────────────────────────────────────────────────────────────────────
#  Singleton
# ─────────────────────────────────────────────────────────────────────


_singleton: Optional[SelfImprovementDaemon] = None


def get_daemon(*, config: Optional[DaemonConfig] = None) -> SelfImprovementDaemon:
    global _singleton
    if _singleton is None:
        _singleton = SelfImprovementDaemon(config=config)
    return _singleton


def reset_daemon() -> None:
    """Test helper — drop the singleton."""
    global _singleton
    _singleton = None
