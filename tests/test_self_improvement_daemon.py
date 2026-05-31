"""Tests for services/self_improvement_daemon — Phase E."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import self_improvement_daemon as sid  # noqa: E402


# ─────────────────────────────────────────────────────────────────────
#  Fakes
# ─────────────────────────────────────────────────────────────────────


def _row(skill_name, tag, *, verified=False, started_at=None, elapsed=100, summary="msg"):
    """Build a fake invocation row dict matching the metrics schema."""
    if started_at is None:
        started_at = datetime.now(timezone.utc)
    return {
        "skill_name": skill_name,
        "started_at": started_at.isoformat(timespec="seconds"),
        "elapsed_ms": elapsed,
        "exit_code": 0 if verified else 1,
        "verified": 1 if verified else 0,
        "input_hash": "abcd" * 4,
        "channel": "cli",
        "failure_tag": tag,
        "summary": summary,
        "extra": "{}",
    }


class FakeMetrics:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def _connect(self):
        # Return a context manager exposing .execute returning fetchall
        rows = self.rows
        outer = self

        class _Conn:
            def execute(self, sql, params=()):
                # Simple filter: support our SELECT clauses
                cutoff = params[0] if params else ""
                filt = [r for r in rows if r["started_at"] >= cutoff]
                if "skill_name = ?" in sql and len(params) >= 3:
                    name = params[0]
                    start = params[1]
                    end = params[2]
                    filt = [
                        r
                        for r in rows
                        if r["skill_name"] == name
                        and start <= r["started_at"] < end
                    ]
                # mimic sqlite3.Row behaviour: dict-like
                return SimpleNamespace(fetchall=lambda: filt)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return _Conn()


class FakePromptStore:
    def __init__(self, promotions: list[dict]) -> None:
        self._promotions = promotions
        self.reverted: list[str] = []

    def _conn(self):
        promos = self._promotions

        class _Conn:
            def execute(self, sql, params=()):
                if "promoted = 1" in sql:
                    cutoff = params[0]
                    filt = [p for p in promos if p["promoted_at"] >= cutoff]
                    return SimpleNamespace(fetchall=lambda: filt)
                return SimpleNamespace(fetchall=lambda: [])

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return _Conn()

    def revert_last_promotion(self, name: str) -> str:
        self.reverted.append(name)
        return f"reverted {name}"


# ─────────────────────────────────────────────────────────────────────
#  Tests
# ─────────────────────────────────────────────────────────────────────


class ClusteringTests(unittest.TestCase):
    def test_cluster_groups_by_skill_and_tag(self) -> None:
        rows = [
            _row("a", "prompt_bug"),
            _row("a", "prompt_bug"),
            _row("a", "runtime_error"),
            _row("b", "tool_missing"),
            _row("c", "ok", verified=True),  # filtered out
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sid.DaemonConfig(
                queue_path=Path(tmpdir) / "queue.jsonl",
                exec_history_path=Path(tmpdir) / "exec.jsonl",
                auto_rollback=False,
            )
            daemon = sid.SelfImprovementDaemon(
                config=cfg,
                metrics=FakeMetrics(rows),
            )
            report = daemon.run_once()

        self.assertEqual(report.clusters_emitted, 3)

    def test_cluster_dedupe_within_24h(self) -> None:
        rows = [_row("a", "prompt_bug"), _row("a", "prompt_bug")]
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sid.DaemonConfig(
                queue_path=Path(tmpdir) / "queue.jsonl",
                exec_history_path=Path(tmpdir) / "exec.jsonl",
                auto_rollback=False,
            )
            daemon = sid.SelfImprovementDaemon(
                config=cfg,
                metrics=FakeMetrics(rows),
            )
            r1 = daemon.run_once()
            r2 = daemon.run_once()
            # Read inside the with-block — temp dir is destroyed on exit
            with cfg.queue_path.open() as fh:
                lines = fh.readlines()
        self.assertEqual(len(lines), 1)


class RoutingTests(unittest.TestCase):
    def test_six_known_tags_route(self) -> None:
        rows = [
            _row("s_prompt", "prompt_bug"),
            _row("s_skill", "skill_bug"),
            _row("s_tool", "tool_missing"),
            _row("s_verifier", "verifier_blocked"),
            _row("s_runtime", "runtime_error"),
            _row("s_timeout", "timeout"),
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sid.DaemonConfig(
                queue_path=Path(tmpdir) / "queue.jsonl",
                exec_history_path=Path(tmpdir) / "exec.jsonl",
                auto_rollback=False,
            )
            daemon = sid.SelfImprovementDaemon(
                config=cfg,
                metrics=FakeMetrics(rows),
            )
            daemon.run_once()
            written = [
                json.loads(line) for line in cfg.queue_path.read_text().splitlines()
            ]
        lanes = sorted(r["lane"] for r in written)
        self.assertIn("gepa", lanes)
        self.assertIn("genesis", lanes)
        self.assertIn("skill_discovery", lanes)
        self.assertIn("verifier_review", lanes)
        self.assertIn("runtime_investigate", lanes)
        self.assertIn("timeout_review", lanes)


class AutoRollbackTests(unittest.TestCase):
    def test_rollback_when_drop_exceeds_threshold(self) -> None:
        now = datetime.now(timezone.utc)
        promoted_at = now - timedelta(hours=2)
        # 25 post-promotion runs, 90% failures
        post_rows = [
            _row(
                "my_prompt",
                "prompt_bug",
                started_at=promoted_at + timedelta(minutes=i),
                verified=(i % 10 == 0),
            )
            for i in range(25)
        ]
        # Pre-promotion baseline: same window before, all verified
        pre_window = now - promoted_at
        pre_start = promoted_at - pre_window
        pre_rows = [
            _row(
                "my_prompt",
                "ok",
                started_at=pre_start + timedelta(minutes=i),
                verified=True,
            )
            for i in range(25)
        ]

        rows = pre_rows + post_rows

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sid.DaemonConfig(
                queue_path=Path(tmpdir) / "queue.jsonl",
                exec_history_path=Path(tmpdir) / "exec.jsonl",
                auto_rollback=True,
                rollback_min_invocations=20,
                rollback_drop_pp=10.0,
            )
            store = FakePromptStore(
                promotions=[
                    {
                        "name": "my_prompt",
                        "version": 2,
                        "body": "...",
                        "score": 0.5,
                        "promoted_at": promoted_at.timestamp(),
                    }
                ]
            )
            daemon = sid.SelfImprovementDaemon(
                config=cfg,
                metrics=FakeMetrics(rows),
                prompt_store=store,
            )
            report = daemon.run_once()

        self.assertEqual(report.rollbacks_applied, 1)
        self.assertEqual(store.reverted, ["my_prompt"])

    def test_rollback_skipped_below_min_invocations(self) -> None:
        now = datetime.now(timezone.utc)
        promoted_at = now - timedelta(hours=2)
        rows = [
            _row(
                "my_prompt",
                "prompt_bug",
                started_at=promoted_at + timedelta(minutes=i),
                verified=False,
            )
            for i in range(5)
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sid.DaemonConfig(
                queue_path=Path(tmpdir) / "queue.jsonl",
                exec_history_path=Path(tmpdir) / "exec.jsonl",
                auto_rollback=True,
                rollback_min_invocations=20,
            )
            store = FakePromptStore(
                promotions=[
                    {
                        "name": "my_prompt",
                        "version": 2,
                        "body": "...",
                        "score": 0.5,
                        "promoted_at": promoted_at.timestamp(),
                    }
                ]
            )
            daemon = sid.SelfImprovementDaemon(
                config=cfg,
                metrics=FakeMetrics(rows),
                prompt_store=store,
            )
            report = daemon.run_once()
        self.assertEqual(report.rollbacks_applied, 0)


class DisableTests(unittest.TestCase):
    def test_disabled_skips(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sid.DaemonConfig(
                enabled=False,
                queue_path=Path(tmpdir) / "queue.jsonl",
                exec_history_path=Path(tmpdir) / "exec.jsonl",
            )
            daemon = sid.SelfImprovementDaemon(config=cfg, metrics=FakeMetrics([]))
            report = daemon.run_once()
        self.assertEqual(report.skipped_reason, "disabled")
        self.assertEqual(report.clusters_emitted, 0)


class FailureClosedTests(unittest.TestCase):
    def test_metrics_failure_does_not_crash(self) -> None:
        class BoomMetrics:
            def _connect(self):
                raise RuntimeError("metrics db is on fire")

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = sid.DaemonConfig(
                queue_path=Path(tmpdir) / "queue.jsonl",
                exec_history_path=Path(tmpdir) / "exec.jsonl",
                auto_rollback=False,
            )
            daemon = sid.SelfImprovementDaemon(
                config=cfg, metrics=BoomMetrics()
            )
            # Should NOT raise
            report = daemon.run_once()
        self.assertEqual(report.clusters_emitted, 0)
        self.assertTrue(any(f["step"] == "load_invocations" for f in report.failures))


class ClusterDigestTests(unittest.TestCase):
    def test_digest_stable(self) -> None:
        c1 = sid.FailureCluster(
            skill_name="a",
            failure_tag="prompt_bug",
            count=5,
            recent_input_hashes=["h1", "h2", "h3"],
        )
        c2 = sid.FailureCluster(
            skill_name="a",
            failure_tag="prompt_bug",
            count=5,
            recent_input_hashes=["h3", "h2", "h1"],  # reordered
        )
        self.assertEqual(c1.digest, c2.digest)

    def test_lane_falls_back_to_informational(self) -> None:
        c = sid.FailureCluster(
            skill_name="a", failure_tag="weird_unknown_tag", count=1
        )
        self.assertEqual(c.lane, "informational")


if __name__ == "__main__":
    unittest.main()
