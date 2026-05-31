"""
ARIA v11 — Eval harness
═══════════════════════════════════════════════════════
Phase 1.5 / Task 21.

A tiny, dependency-free fixture runner that:

  * loads fixtures from JSON files under ``core/evals/fixtures/<intent>.json``
  * runs each case through a user-provided callable
  * scores with a pluggable function and returns a [0, 1] aggregate

The harness is sync — DSPy / GEPA wrap it in a thread when they need async.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

log = logging.getLogger("ARIA.evals")

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

# A scorer takes (case, predicted_output) and returns a float in [0, 1].
Scorer = Callable[["EvalCase", str], float]
# A runner takes the case input and returns the prediction string.
Runner = Callable[[str], str]


# ─── Data classes ────────────────────────────────────────────────────────────


@dataclass
class EvalCase:
    """A single fixture row."""

    name: str
    intent: str
    input: str
    expected: Dict[str, object] = field(default_factory=dict)
    notes: str = ""

    @classmethod
    def from_dict(cls, intent: str, raw: dict) -> "EvalCase":
        return cls(
            name=raw.get("name") or raw.get("input", "")[:40],
            intent=intent,
            input=raw["input"],
            expected=raw.get("expected") or {},
            notes=raw.get("notes", ""),
        )


@dataclass
class EvalResult:
    intent: str
    total: int
    passed: int
    score: float
    elapsed_s: float
    failures: List[Dict[str, object]] = field(default_factory=list)

    @property
    def percent(self) -> float:
        return self.score * 100.0

    def summary(self) -> str:
        return (
            f"{self.intent}: {self.passed}/{self.total} "
            f"({self.percent:.1f}%) in {self.elapsed_s:.2f}s"
        )


# ─── Fixture loader ──────────────────────────────────────────────────────────


def load_fixtures(intent: Optional[str] = None) -> Dict[str, List[EvalCase]]:
    """Load fixtures from disk.

    If ``intent`` is given, only that file is read; otherwise every
    ``*.json`` under ``fixtures/`` is loaded. Missing files yield an empty
    list (so callers don't have to special-case empty intents).
    """
    out: Dict[str, List[EvalCase]] = {}
    if not FIXTURES_DIR.is_dir():
        return out

    files: Iterable[Path]
    if intent:
        files = [FIXTURES_DIR / f"{intent}.json"]
    else:
        files = sorted(FIXTURES_DIR.glob("*.json"))

    for path in files:
        if not path.is_file():
            out[path.stem] = []
            continue
        try:
            data = json.loads(path.read_text())
        except Exception as e:
            log.warning(f"failed to load fixtures from {path}: {e}")
            out[path.stem] = []
            continue
        cases = [EvalCase.from_dict(path.stem, row) for row in data]
        out[path.stem] = cases
    return out


# ─── Built-in scorers ────────────────────────────────────────────────────────


def contains_any_scorer(case: EvalCase, predicted: str) -> float:
    """Score 1.0 if the prediction contains any expected substring."""
    expected = case.expected.get("contains_any") or []
    if not expected:
        return 1.0  # no expectation => trivially passing
    pred = (predicted or "").lower()
    return 1.0 if any(s.lower() in pred for s in expected) else 0.0


def intent_scorer(case: EvalCase, predicted: str) -> float:
    """For intent-classification fixtures: substring-match the expected ``action``."""
    expected = (case.expected.get("action") or "").lower()
    if not expected:
        return 1.0
    return 1.0 if expected in (predicted or "").lower() else 0.0


def json_schema_scorer(case: EvalCase, predicted: str) -> float:
    """Score 1.0 if the prediction parses as JSON and matches the expected keys."""
    required = case.expected.get("required_keys") or []
    try:
        obj = json.loads(predicted)
    except Exception:
        return 0.0
    if not isinstance(obj, dict):
        return 0.0
    missing = [k for k in required if k not in obj]
    return 1.0 if not missing else 0.0


# ─── Runner ──────────────────────────────────────────────────────────────────


def run_eval(
    cases: List[EvalCase],
    runner: Runner,
    scorer: Scorer = contains_any_scorer,
    *,
    label: str = "eval",
) -> EvalResult:
    """Run a list of cases through ``runner`` and aggregate ``scorer`` outputs."""
    started = time.monotonic()
    total = len(cases)
    passed = 0
    failures: List[Dict[str, object]] = []

    for case in cases:
        try:
            predicted = runner(case.input)
        except Exception as e:
            failures.append(
                {"case": case.name, "input": case.input[:60], "error": f"{e!r}"}
            )
            continue
        score = float(scorer(case, predicted))
        if score >= 0.5:
            passed += 1
        else:
            failures.append(
                {
                    "case": case.name,
                    "input": case.input[:60],
                    "predicted": (predicted or "")[:120],
                    "score": score,
                }
            )

    elapsed = time.monotonic() - started
    score = (passed / total) if total else 1.0
    return EvalResult(
        intent=label,
        total=total,
        passed=passed,
        score=score,
        elapsed_s=elapsed,
        failures=failures,
    )
