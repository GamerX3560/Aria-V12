"""ARIA v11 eval harness — fixtures + scoring for prompt tuning.

The harness is intentionally LLM-agnostic: feed it any prompt-runner
``Callable[[str], str]`` and it returns a numeric score in [0, 1].

Used by:
  * ``services/dspy_tuner.py`` — picks the best prompt across a fixture set.
  * ``core/skill_evolver_gepa.py`` — A/B tests proposed mutations.
  * The diagnostics CLI — ad-hoc smoke checks.
"""

from core.evals.harness import (
    EvalCase,
    EvalResult,
    Scorer,
    contains_any_scorer,
    intent_scorer,
    json_schema_scorer,
    load_fixtures,
    run_eval,
)

__all__ = [
    "EvalCase",
    "EvalResult",
    "Scorer",
    "contains_any_scorer",
    "intent_scorer",
    "json_schema_scorer",
    "load_fixtures",
    "run_eval",
]
