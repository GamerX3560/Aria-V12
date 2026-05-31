"""Unit tests for core/skill_verifier.py.

Pure rule evaluation against synthetic ExecState. No skill body runs,
no I/O outside of the optional FileSnapshot calls (which use
TemporaryDirectory).
"""

from __future__ import annotations

import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from core.skill_schema import VerifierRule
from core.skill_verifier import (
    ExecState,
    FileSnapshot,
    eval_rule,
    eval_rules,
)


class TestExitCode(unittest.TestCase):
    def test_simple_zero(self) -> None:
        rule = VerifierRule(kind="exit_code", spec="0")
        result = eval_rule(rule, ExecState(exit_code=0))
        self.assertTrue(result.passed)

    def test_explicit_eq(self) -> None:
        rule = VerifierRule(kind="exit_code", spec="== 0")
        result = eval_rule(rule, ExecState(exit_code=0))
        self.assertTrue(result.passed)

    def test_ne(self) -> None:
        rule = VerifierRule(kind="exit_code", spec="!= 1")
        self.assertTrue(eval_rule(rule, ExecState(exit_code=0)).passed)
        self.assertFalse(eval_rule(rule, ExecState(exit_code=1)).passed)

    def test_le(self) -> None:
        rule = VerifierRule(kind="exit_code", spec="<= 2")
        self.assertTrue(eval_rule(rule, ExecState(exit_code=0)).passed)
        self.assertTrue(eval_rule(rule, ExecState(exit_code=2)).passed)
        self.assertFalse(eval_rule(rule, ExecState(exit_code=3)).passed)

    def test_unparseable_spec(self) -> None:
        rule = VerifierRule(kind="exit_code", spec="lol nope")
        self.assertFalse(eval_rule(rule, ExecState(exit_code=0)).passed)


class TestOutputContains(unittest.TestCase):
    def test_substring_pass(self) -> None:
        rule = VerifierRule(kind="output_contains", spec="✓")
        state = ExecState(stdout="email sent ✓ to mangesh")
        self.assertTrue(eval_rule(rule, state).passed)

    def test_substring_fail(self) -> None:
        rule = VerifierRule(kind="output_contains", spec="boom")
        state = ExecState(stdout="all good")
        self.assertFalse(eval_rule(rule, state).passed)


class TestOutputMatches(unittest.TestCase):
    def test_simple_regex(self) -> None:
        rule = VerifierRule(kind="output_matches", spec=r"^Triaged \d+ messages$")
        state = ExecState(stdout="Triaged 42 messages")
        self.assertTrue(eval_rule(rule, state).passed)

    def test_regex_no_match(self) -> None:
        rule = VerifierRule(kind="output_matches", spec=r"^Triaged \d+ messages$")
        state = ExecState(stdout="failed to triage")
        self.assertFalse(eval_rule(rule, state).passed)

    def test_invalid_regex_returns_failed(self) -> None:
        rule = VerifierRule(kind="output_matches", spec="(unbalanced")
        state = ExecState(stdout="anything")
        result = eval_rule(rule, state)
        self.assertFalse(result.passed)
        self.assertIn("invalid regex", result.reason)


class TestFileExists(unittest.TestCase):
    def test_file_present(self) -> None:
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.txt"
            target.write_text("hi")
            rule = VerifierRule(kind="file_exists", spec=str(target))
            self.assertTrue(eval_rule(rule, ExecState()).passed)

    def test_file_missing(self) -> None:
        rule = VerifierRule(kind="file_exists", spec="/tmp/_aria_test_missing_file_xyz")
        self.assertFalse(eval_rule(rule, ExecState()).passed)


class TestFileChanged(unittest.TestCase):
    def test_changed_via_pre_post_snapshots(self) -> None:
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.txt"
            target.write_text("before")
            pre = FileSnapshot.capture(target)
            time.sleep(0.01)
            target.write_text("after")
            post = FileSnapshot.capture(target)
            state = ExecState(
                pre_files={str(target): pre},
                post_files={str(target): post},
            )
            rule = VerifierRule(kind="file_changed", spec=str(target))
            self.assertTrue(eval_rule(rule, state).passed)

    def test_unchanged_returns_failed(self) -> None:
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.txt"
            target.write_text("same")
            snap = FileSnapshot.capture(target)
            state = ExecState(
                pre_files={str(target): snap},
                post_files={str(target): snap},
            )
            rule = VerifierRule(kind="file_changed", spec=str(target))
            self.assertFalse(eval_rule(rule, state).passed)

    def test_no_pre_snapshot_returns_failed(self) -> None:
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.txt"
            target.write_text("only post")
            post = FileSnapshot.capture(target)
            state = ExecState(post_files={str(target): post})
            rule = VerifierRule(kind="file_changed", spec=str(target))
            result = eval_rule(rule, state)
            self.assertFalse(result.passed)
            self.assertIn("no pre-snapshot", result.reason)


class TestJsonField(unittest.TestCase):
    def test_simple_eq(self) -> None:
        rule = VerifierRule(kind="json_field", spec="result.success == true")
        state = ExecState(stdout=json.dumps({"result": {"success": True}}))
        self.assertTrue(eval_rule(rule, state).passed)

    def test_numeric_compare(self) -> None:
        rule = VerifierRule(kind="json_field", spec="count >= 5")
        state = ExecState(stdout=json.dumps({"count": 7}))
        self.assertTrue(eval_rule(rule, state).passed)

    def test_contains(self) -> None:
        rule = VerifierRule(kind="json_field", spec="status contains 'ok'")
        state = ExecState(stdout=json.dumps({"status": "all-ok"}))
        self.assertTrue(eval_rule(rule, state).passed)

    def test_array_index(self) -> None:
        rule = VerifierRule(kind="json_field", spec="items[0] == 'first'")
        state = ExecState(stdout=json.dumps({"items": ["first", "second"]}))
        self.assertTrue(eval_rule(rule, state).passed)

    def test_missing_field(self) -> None:
        rule = VerifierRule(kind="json_field", spec="nope.path == 1")
        state = ExecState(stdout=json.dumps({"a": 1}))
        result = eval_rule(rule, state)
        self.assertFalse(result.passed)
        self.assertIn("not found", result.reason)

    def test_non_json_stdout(self) -> None:
        rule = VerifierRule(kind="json_field", spec="x == 1")
        state = ExecState(stdout="plain text")
        result = eval_rule(rule, state)
        self.assertFalse(result.passed)


class TestUnknownRule(unittest.TestCase):
    def test_returns_failed(self) -> None:
        rule = VerifierRule.model_construct(kind="totally_unknown", spec="x")  # bypass validation
        result = eval_rule(rule, ExecState())
        self.assertFalse(result.passed)
        self.assertIn("unknown verifier kind", result.reason)


class TestEvalRulesBatch(unittest.TestCase):
    def test_evaluates_all_rules(self) -> None:
        rules = [
            VerifierRule(kind="exit_code", spec="0"),
            VerifierRule(kind="output_contains", spec="ok"),
            VerifierRule(kind="output_matches", spec=r"\d+"),
        ]
        state = ExecState(exit_code=0, stdout="42 things ok")
        results = eval_rules(rules, state)
        self.assertEqual(len(results), 3)
        self.assertTrue(all(r.passed for r in results))


if __name__ == "__main__":
    unittest.main(verbosity=2)
