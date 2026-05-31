"""
ARIA v12 — Verifier engine
══════════════════════════════════════════════════════════════════════
Pure-function evaluator for the ``verifies:`` block declared in a
SKILL.md frontmatter. The executor (``core/skill_executor.py``) calls
us *after* a skill body finishes but *before* the brain narrates the
result.

The contract: give us an ``ExecState`` (stdout, stderr, exit_code,
elapsed_ms, fs snapshots, parsed-json output) plus a single
``VerifierRule`` and we return ``(passed, reason)``.

Why "pure-function"?  Because the executor calls every rule against
captured state and we don't want the verifier itself to launch
processes or hit the network. The supported kinds map to *bounded*
Python primitives — no ``eval``, no ``exec``, no shell.

Supported rule kinds (matches ``core/skill_schema.VerifierKind``):

* ``exit_code``      — ``"0"``, ``"== 0"``, ``"!= 1"``, ``"<= 2"``
* ``output_contains`` — spec is a substring (case-sensitive)
* ``output_matches``  — spec is a Python ``re.search`` pattern
* ``file_exists``     — spec is a filesystem path (``~`` expanded)
* ``file_changed``    — spec is a path; passes when mtime *or* sha256
                         differs between pre/post snapshots
* ``json_field``      — spec is ``"<dotted.path> == <value>"`` (or
                         ``!=``, ``contains``, ``in``); operates on the
                         parsed-JSON view of stdout when available
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from operator import eq, ge, gt, le, lt, ne
from pathlib import Path
from typing import Any, Callable, Optional

from core.skill_schema import VerifierRule

log = logging.getLogger("ARIA.skill_verifier")


# ────────────────────────────────────────────────────────────────────────
#  ExecState — what every verifier rule sees
# ────────────────────────────────────────────────────────────────────────


@dataclass
class FileSnapshot:
    """mtime + sha256 of a file at a particular point in time."""

    path: Path
    exists: bool
    mtime_ns: Optional[int]
    sha256: Optional[str]

    @classmethod
    def capture(cls, path: Path) -> "FileSnapshot":
        path = Path(path).expanduser()
        if not path.exists():
            return cls(path=path, exists=False, mtime_ns=None, sha256=None)
        try:
            stat = path.stat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            return cls(path=path, exists=True, mtime_ns=stat.st_mtime_ns, sha256=digest)
        except (OSError, PermissionError) as exc:
            log.debug("cannot snapshot %s: %s", path, exc)
            return cls(path=path, exists=path.exists(), mtime_ns=None, sha256=None)


@dataclass
class ExecState:
    """All the state a verifier rule may inspect.

    Built by ``core/skill_executor.py`` from a finished skill run.
    """

    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    elapsed_ms: int = 0
    pre_files: dict[str, FileSnapshot] = field(default_factory=dict)
    post_files: dict[str, FileSnapshot] = field(default_factory=dict)

    @property
    def output(self) -> str:
        """Stdout + stderr concatenated (handy for fuzzy matchers)."""
        if self.stderr:
            return f"{self.stdout}\n{self.stderr}".strip()
        return self.stdout

    def parsed_json(self) -> Optional[Any]:
        """Try to parse stdout as JSON; return ``None`` on failure."""
        text = self.stdout.strip()
        if not text or text[0] not in "[{":
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None


# ────────────────────────────────────────────────────────────────────────
#  Result of one rule
# ────────────────────────────────────────────────────────────────────────


@dataclass
class RuleResult:
    rule: VerifierRule
    passed: bool
    reason: str


# ────────────────────────────────────────────────────────────────────────
#  Rule evaluators
# ────────────────────────────────────────────────────────────────────────


_COMPARISONS: dict[str, Callable[[Any, Any], bool]] = {
    "==": eq,
    "!=": ne,
    "<": lt,
    "<=": le,
    ">": gt,
    ">=": ge,
}

_EXIT_CODE_PATTERN = re.compile(
    r"""^\s*
        (?P<op>==|!=|<=|>=|<|>)?\s*
        (?P<value>-?\d+)
        \s*$
    """,
    re.VERBOSE,
)

_JSON_FIELD_PATTERN = re.compile(
    r"""^\s*
        (?P<path>[A-Za-z_][\w\.\[\]]*)\s*
        (?P<op>==|!=|<=|>=|<|>|contains|not\s+contains|in|not\s+in)\s+
        (?P<value>.+?)
        \s*$
    """,
    re.VERBOSE,
)


def _eval_exit_code(rule: VerifierRule, state: ExecState) -> RuleResult:
    spec = rule.spec.strip()
    match = _EXIT_CODE_PATTERN.match(spec)
    if not match:
        return RuleResult(
            rule, False, f"exit_code spec {spec!r} not parseable (e.g. '0' or '!= 1')"
        )
    op = match.group("op") or "=="
    expected = int(match.group("value"))
    cmp = _COMPARISONS[op]
    passed = cmp(state.exit_code, expected)
    return RuleResult(
        rule,
        passed,
        f"exit_code {state.exit_code} {op} {expected}: {'pass' if passed else 'fail'}",
    )


def _eval_output_contains(rule: VerifierRule, state: ExecState) -> RuleResult:
    needle = rule.spec
    passed = needle in state.output
    return RuleResult(
        rule, passed, f"output {'contains' if passed else 'missing'} {needle!r}"
    )


def _eval_output_matches(rule: VerifierRule, state: ExecState) -> RuleResult:
    try:
        pattern = re.compile(rule.spec)
    except re.error as exc:
        return RuleResult(rule, False, f"invalid regex: {exc}")

    match = pattern.search(state.output)
    if match:
        excerpt = match.group(0)[:64]
        return RuleResult(rule, True, f"output matches /{rule.spec}/ at {excerpt!r}")
    return RuleResult(rule, False, f"output does not match /{rule.spec}/")


def _eval_file_exists(rule: VerifierRule, state: ExecState) -> RuleResult:
    target = Path(rule.spec).expanduser()
    snap = state.post_files.get(str(target)) or FileSnapshot.capture(target)
    if snap.exists:
        return RuleResult(rule, True, f"file exists: {target}")
    return RuleResult(rule, False, f"file missing: {target}")


def _eval_file_changed(rule: VerifierRule, state: ExecState) -> RuleResult:
    target = Path(rule.spec).expanduser()
    key = str(target)
    pre = state.pre_files.get(key)
    post = state.post_files.get(key) or FileSnapshot.capture(target)
    if pre is None:
        return RuleResult(
            rule,
            False,
            f"no pre-snapshot recorded for {target} (executor must capture it)",
        )
    if not post.exists:
        return RuleResult(rule, False, f"file missing after run: {target}")
    if pre.exists and (
        pre.mtime_ns == post.mtime_ns
        and (pre.sha256 == post.sha256 or pre.sha256 is None or post.sha256 is None)
    ):
        return RuleResult(rule, False, f"file unchanged: {target}")
    return RuleResult(
        rule,
        True,
        f"file changed: {target} (mtime {pre.mtime_ns}->{post.mtime_ns})",
    )


def _eval_json_field(rule: VerifierRule, state: ExecState) -> RuleResult:
    parsed = state.parsed_json()
    if parsed is None:
        return RuleResult(rule, False, "stdout is not valid JSON")
    match = _JSON_FIELD_PATTERN.match(rule.spec)
    if not match:
        return RuleResult(rule, False, f"json_field spec {rule.spec!r} not parseable")
    dotted, op, raw_value = (
        match.group("path"),
        match.group("op").strip(),
        match.group("value").strip(),
    )
    actual = _resolve_dotted(parsed, dotted)
    if actual is _MISSING:
        return RuleResult(rule, False, f"json path {dotted} not found")

    expected = _coerce_literal(raw_value)
    try:
        if op in _COMPARISONS:
            passed = _COMPARISONS[op](actual, expected)
        elif op == "contains":
            passed = expected in (actual or "")
        elif op == "not contains":
            passed = expected not in (actual or "")
        elif op == "in":
            passed = actual in (
                expected
                if isinstance(expected, (list, tuple, set, str))
                else [expected]
            )
        elif op == "not in":
            passed = actual not in (
                expected
                if isinstance(expected, (list, tuple, set, str))
                else [expected]
            )
        else:
            return RuleResult(rule, False, f"unsupported json_field op: {op}")
    except TypeError as exc:
        return RuleResult(rule, False, f"json compare error: {exc}")

    return RuleResult(
        rule,
        passed,
        f"json {dotted}={actual!r} {op} {expected!r}: {'pass' if passed else 'fail'}",
    )


_RULE_DISPATCH: dict[str, Callable[[VerifierRule, ExecState], RuleResult]] = {
    "exit_code": _eval_exit_code,
    "output_contains": _eval_output_contains,
    "output_matches": _eval_output_matches,
    "file_exists": _eval_file_exists,
    "file_changed": _eval_file_changed,
    "json_field": _eval_json_field,
}


def eval_rule(rule: VerifierRule, state: ExecState) -> RuleResult:
    """Evaluate a single rule against captured exec state.

    Always returns a ``RuleResult``. Any exception thrown by a rule
    evaluator becomes a ``passed=False`` with the exception message.
    """

    fn = _RULE_DISPATCH.get(rule.kind)
    if fn is None:
        return RuleResult(rule, False, f"unknown verifier kind: {rule.kind}")
    try:
        return fn(rule, state)
    except Exception as exc:  # pragma: no cover — defensive
        log.exception("verifier rule %s raised", rule.kind)
        return RuleResult(rule, False, f"verifier raised: {type(exc).__name__}: {exc}")


def eval_rules(rules: list[VerifierRule], state: ExecState) -> list[RuleResult]:
    return [eval_rule(rule, state) for rule in rules]


# ────────────────────────────────────────────────────────────────────────
#  Helpers
# ────────────────────────────────────────────────────────────────────────


_MISSING: object = object()


def _resolve_dotted(payload: Any, dotted: str) -> Any:
    """Walk a dotted path through a parsed-JSON structure."""

    parts = re.split(r"\.|\[(\d+)\]", dotted)
    parts = [p for p in parts if p not in (None, "")]
    cur = payload
    for part in parts:
        if cur is None:
            return _MISSING
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return _MISSING
        elif isinstance(cur, dict):
            if part not in cur:
                return _MISSING
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _coerce_literal(raw: str) -> Any:
    """Best-effort YAML-ish literal coercion: numbers, bools, null, strings."""

    text = raw.strip()
    if text.startswith(('"', "'")) and text[0] == text[-1] and len(text) >= 2:
        return text[1:-1]
    lowered = text.lower()
    if lowered in {"true", "yes"}:
        return True
    if lowered in {"false", "no"}:
        return False
    if lowered in {"null", "none"}:
        return None
    try:
        if "." in text:
            return float(text)
        return int(text)
    except ValueError:
        return text


__all__ = [
    "ExecState",
    "FileSnapshot",
    "RuleResult",
    "eval_rule",
    "eval_rules",
]
