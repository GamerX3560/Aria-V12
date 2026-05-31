"""
ARIA v11 — Phase 1.5 unit tests (self-optimization).

Covers:
  * core/prompt_versions.py — versioning, swap, revert
  * core/evals/harness.py — fixture loading + scoring
  * core/skill_evolver_gepa.py — failure mining (no live LLM)
  * services/dspy_tuner.py — example mining (no live LLM)
  * core/diagnostics/__main__.py — prompts + rollback subcommand
  * core/tool_executor.py — failure path writes to exec_history
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ─── prompt_versions ────────────────────────────────────────────────────────


class PromptVersionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        from core.prompt_versions import PromptStore

        self.store = PromptStore(db_path=self.tmp.name)

    def tearDown(self):
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_versioning_swap_revert(self):
        v1 = self.store.add_version("voice_intent", "PROMPT v1", promote=True, score=0.6)
        self.assertEqual(v1, 1)
        active = self.store.get_active("voice_intent")
        self.assertIsNotNone(active)
        self.assertEqual(active.version, 1)
        self.assertEqual(active.body, "PROMPT v1")

        v2 = self.store.add_version("voice_intent", "PROMPT v2", score=0.8)
        self.assertEqual(v2, 2)
        # v2 not promoted yet.
        self.assertEqual(self.store.get_active("voice_intent").version, 1)

        msg = self.store.swap("voice_intent", v2, reason="test")
        self.assertIn("v1", msg)
        self.assertIn("v2", msg)
        self.assertEqual(self.store.get_active("voice_intent").version, 2)

        # Revert
        msg = self.store.revert_last_promotion("voice_intent")
        self.assertIn("v1", msg)
        self.assertEqual(self.store.get_active("voice_intent").version, 1)

    def test_swap_to_nonexistent_version_is_noop(self):
        self.store.add_version("voice_intent", "PROMPT v1", promote=True)
        msg = self.store.swap("voice_intent", 999)
        self.assertIn("no such version", msg)

    def test_swap_to_same_version_is_noop(self):
        v1 = self.store.add_version("voice_intent", "PROMPT v1", promote=True)
        msg = self.store.swap("voice_intent", v1)
        self.assertIn("no-op", msg)

    def test_revert_with_no_history_explains(self):
        msg = self.store.revert_last_promotion("voice_intent")
        self.assertIn("no promotions", msg)


# ─── eval harness ───────────────────────────────────────────────────────────


class EvalHarnessTest(unittest.TestCase):
    def test_loads_shipped_fixtures(self):
        from core.evals import load_fixtures

        fx = load_fixtures()
        self.assertIn("intent_classification", fx)
        self.assertIn("sensitive_action", fx)
        self.assertGreater(len(fx["intent_classification"]), 0)

    def test_run_eval_scores_correctly(self):
        from core.evals import EvalCase, contains_any_scorer, run_eval

        cases = [
            EvalCase(
                name="positive",
                intent="x",
                input="open firefox",
                expected={"contains_any": ["firefox"]},
            ),
            EvalCase(
                name="negative",
                intent="x",
                input="open chrome",
                expected={"contains_any": ["firefox"]},
            ),
        ]

        def runner(text: str) -> str:
            return text

        result = run_eval(cases, runner, contains_any_scorer, label="x")
        self.assertEqual(result.total, 2)
        self.assertEqual(result.passed, 1)
        self.assertAlmostEqual(result.score, 0.5)
        self.assertEqual(len(result.failures), 1)


# ─── GEPA + DSPy mining (no live LLM) ───────────────────────────────────────


class FailureAndExampleMiningTest(unittest.TestCase):
    def setUp(self):
        from core.exec_history import HISTORY_FILE

        self.original_path = HISTORY_FILE
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.fake_path = Path(self.tmp_dir.name) / "exec_history.jsonl"
        # Seed the file with a mix of failures and successes for two prompts.
        rows = [
            {"ts": 1.0, "cmd": "open firefox", "obs": "ok", "ok": True, "ctx": "voice_intent"},
            {"ts": 2.0, "cmd": "open chr0me", "obs": "ERROR", "ok": False, "ctx": "voice_intent"},
            {"ts": 3.0, "cmd": "browse hn", "obs": "ok", "ok": True, "ctx": "browser_step_verification"},
            {"ts": 4.0, "cmd": "search foo", "obs": "ok", "ok": True, "ctx": "voice_intent"},
        ]
        self.fake_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_gepa_collect_failures(self):
        from core.skill_evolver_gepa import collect_failures

        with patch("core.exec_history.HISTORY_FILE", self.fake_path):
            failures = collect_failures("voice_intent")
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].cmd, "open chr0me")

    def test_dspy_mine_examples(self):
        from services.dspy_tuner import mine_training_examples

        with patch("core.exec_history.HISTORY_FILE", self.fake_path):
            examples = mine_training_examples("voice_intent")
        # 2 successful rows tagged with voice_intent ("open firefox", "search foo").
        self.assertEqual(len(examples), 2)
        self.assertEqual({e.input for e in examples}, {"open firefox", "search foo"})


# ─── diagnostics rollback subcommand ────────────────────────────────────────


class DiagnosticsRollbackTest(unittest.TestCase):
    def test_rollback_subcommand_uses_prompt_versions(self):
        from core.diagnostics import __main__ as diag

        with patch(
            "core.prompt_versions.revert_last_promotion",
            return_value="✅ rolled back",
        ):
            out = diag._rollback_prompt("voice_intent")
        self.assertIn("rolled back", out)


# ─── tool_executor failure capture ──────────────────────────────────────────


class ToolExecutorFailureLoggingTest(unittest.TestCase):
    def test_timeout_path_logs_failure(self):
        import core.tool_executor as te

        # Force the subprocess.run path to raise TimeoutExpired
        with patch.object(te.subprocess, "run") as run_mock, \
             patch("core.exec_history.log_execution") as log_mock:
            run_mock.side_effect = te.subprocess.TimeoutExpired(cmd="sleep 10", timeout=1)
            output = te.execute("sleep 10", timeout=1, verify=False)
        self.assertIn("timed out", output.lower())
        self.assertTrue(log_mock.called)
        kwargs = log_mock.call_args.kwargs
        self.assertFalse(kwargs.get("success"))


if __name__ == "__main__":
    unittest.main()
