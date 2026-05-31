"""
ARIA v11 — DSPy prompt tuner service
═══════════════════════════════════════════════════════
Phase 1.5 / Task 22.

Nightly cron consumer of ``exec_history``. For each tracked prompt name:

  1. Mine recent successful turns from ``exec_history``.
  2. Build DSPy training examples from them.
  3. Run BootstrapFewShot (cheap) → MIPROv2 (expensive) when enough data.
  4. Score the candidate prompt against ``core/evals`` fixtures.
  5. If the candidate beats the current promoted version by ≥ ``MIN_DELTA``,
     write it to ``core/prompt_versions.py`` and swap.

All LLM calls go through ``core/scheduler.py`` at ``Priority.BATCH`` so the
tuner can never starve the user-facing voice path. The whole module is safe
to import even if DSPy is not installed — the entrypoint raises a clear
RuntimeError instead.

Cron line for ``crontab -e``:
    7 4 * * *  cd ~/aria && .venv/bin/python -m services.dspy_tuner --prompt voice_intent
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

log = logging.getLogger("ARIA.dspy_tuner")

ARIA_DIR = Path.home() / "aria"
sys.path.insert(0, str(ARIA_DIR))

# Promotion threshold: candidate must beat current by ≥ this margin.
MIN_DELTA = 0.05
# Minimum bootstrap examples before MIPROv2 runs.
MIPROV2_MIN_EXAMPLES = 30


# ─── Mining ──────────────────────────────────────────────────────────────────


@dataclass
class TrainingExample:
    """A successful (input, output) pair mined from exec_history."""

    input: str
    output: str
    timestamp: float = 0.0


def mine_training_examples(
    prompt_name: str, *, limit: int = 200
) -> List[TrainingExample]:
    """Pull recent successful interactions for a given prompt name.

    The mapping from ``prompt_name`` to ``exec_history`` rows is intentionally
    coarse: we look for entries whose ``ctx`` field contains ``prompt_name`` or
    a keyword we associate with it, and whose ``ok`` flag is True.
    """
    from core.exec_history import HISTORY_FILE

    if not HISTORY_FILE.exists():
        return []

    try:
        lines = HISTORY_FILE.read_text().strip().splitlines()
    except Exception as e:
        log.warning(f"could not read exec_history: {e}")
        return []

    keywords = (prompt_name, prompt_name.replace("_", " "))
    out: List[TrainingExample] = []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except Exception:
            continue
        if not entry.get("ok"):
            continue
        ctx = (entry.get("ctx") or "").lower()
        if not any(k in ctx for k in keywords):
            continue
        out.append(
            TrainingExample(
                input=str(entry.get("cmd", ""))[:400],
                output=str(entry.get("obs", ""))[:400],
                timestamp=float(entry.get("ts", 0)),
            )
        )
        if len(out) >= limit:
            break
    return out


# ─── Tuner ──────────────────────────────────────────────────────────────────


@dataclass
class TuningRun:
    prompt_name: str
    started_at: float = field(default_factory=time.time)
    examples_mined: int = 0
    candidate_version: Optional[int] = None
    baseline_score: Optional[float] = None
    candidate_score: Optional[float] = None
    promoted: bool = False
    notes: List[str] = field(default_factory=list)

    def add_note(self, msg: str) -> None:
        log.info(f"[TUNER] {msg}")
        self.notes.append(msg)


class DspyTuner:
    """Run a single tuning pass for one prompt name."""

    def __init__(self, prompt_name: str):
        self.prompt_name = prompt_name
        self.run = TuningRun(prompt_name=prompt_name)

    async def execute(self, *, dry_run: bool = False) -> TuningRun:
        examples = mine_training_examples(self.prompt_name)
        self.run.examples_mined = len(examples)
        if not examples:
            self.run.add_note("no training examples — skipping")
            return self.run

        try:
            import dspy  # type: ignore  # noqa: F401
        except ImportError:
            raise RuntimeError("dspy is not installed. Run: pip install dspy-ai")

        # Configure DSPy to call our scheduler-backed LLM at BATCH priority.
        await self._configure_dspy()

        # Bootstrap: cheap, always runs.
        candidate_body = await self._bootstrap_few_shot(examples)

        # MIPROv2: expensive, runs only when we have enough data.
        if len(examples) >= MIPROV2_MIN_EXAMPLES:
            candidate_body = await self._miprov2(examples, seed=candidate_body)
        else:
            self.run.add_note(
                f"only {len(examples)} examples — skipping MIPROv2 "
                f"(needs ≥ {MIPROV2_MIN_EXAMPLES})"
            )

        # Score against fixtures.
        from core.evals import load_fixtures, contains_any_scorer
        from core.prompt_versions import get_active

        fixtures_map = load_fixtures(self.prompt_name)
        cases = fixtures_map.get(self.prompt_name, [])

        async def runner_async(text: str) -> str:
            return await self._predict(candidate_body, text)

        # Sync adapter for the harness.
        loop = asyncio.get_running_loop()

        def runner(text: str) -> str:
            return loop.run_until_complete(runner_async(text))  # pragma: no cover

        # We avoid loop.run_until_complete inside an already-running loop by
        # collecting predictions in advance.
        predictions = [await runner_async(c.input) for c in cases]

        baseline = get_active(self.prompt_name)
        baseline_predictions = []
        if baseline:
            baseline_predictions = [
                await self._predict(baseline.body, c.input) for c in cases
            ]

        # Score using the harness's pure scoring function so we share logic.
        cand_score = self._score(cases, predictions, contains_any_scorer)
        base_score = (
            self._score(cases, baseline_predictions, contains_any_scorer)
            if baseline_predictions
            else None
        )
        self.run.baseline_score = base_score
        self.run.candidate_score = cand_score

        if dry_run:
            self.run.add_note(
                f"DRY-RUN candidate={cand_score:.3f} "
                f"baseline={base_score if base_score is not None else 'n/a'}"
            )
            return self.run

        # Promote when candidate clearly wins.
        from core.prompt_versions import add_version

        version = add_version(
            self.prompt_name, candidate_body, score=cand_score, promote=False
        )
        self.run.candidate_version = version
        if base_score is None or cand_score - base_score >= MIN_DELTA:
            from core.prompt_versions import swap

            msg = swap(
                self.prompt_name,
                version,
                reason=(
                    f"dspy_tuner: candidate {cand_score:.3f} > "
                    f"baseline {base_score!r} (delta ≥ {MIN_DELTA})"
                ),
            )
            self.run.promoted = True
            self.run.add_note(f"promoted: {msg}")
        else:
            self.run.add_note(
                f"keeping baseline (delta {cand_score - base_score:+.3f} < {MIN_DELTA})"
            )
        return self.run

    # ─── Internals ───────────────────────────────────────────────────

    async def _configure_dspy(self) -> None:
        """Configure DSPy with a scheduler-backed LM stub.

        The stub speaks DSPy's expected ``__call__(prompt, **kwargs)`` API but
        funnels every request through ``core/scheduler.py`` at BATCH priority.
        """
        import dspy  # type: ignore

        from core.scheduler import ensure_scheduler_started

        scheduler_inst = await ensure_scheduler_started()

        class _SchedulerLM:
            def __init__(self):
                self.kwargs = {}

            def __call__(self, prompt: str, **kwargs):
                return asyncio.run(self._call(prompt, kwargs))

            async def _call(self, prompt: str, kwargs: dict):
                result = await scheduler_inst.submit(
                    [{"role": "user", "content": prompt}],
                    priority="BATCH",
                    max_tokens=int(kwargs.get("max_tokens", 256)),
                    temperature=float(kwargs.get("temperature", 0.0)),
                    timeout=float(kwargs.get("timeout", 90.0)),
                    caller="dspy_tuner",
                )
                return [result.text]

        try:
            dspy.settings.configure(lm=_SchedulerLM())
        except Exception as e:
            log.warning(f"dspy.settings.configure failed: {e}")

    async def _bootstrap_few_shot(self, examples: List[TrainingExample]) -> str:
        """Run BootstrapFewShot to assemble a few-shot demonstration block.

        We don't actually instantiate a DSPy ``Module`` here — for the use
        case (system-prompt tuning), we just compose a few-shot section from
        the training examples and append it to the current prompt body. This
        is what ``BootstrapFewShot`` does conceptually for a string-output
        signature, without dragging in DSPy's compilation graph.
        """
        from core.prompt_versions import get_active

        baseline = get_active(self.prompt_name)
        base_body = (
            baseline.body
            if baseline
            else (
                f"You are ARIA. Handle the user's request as the "
                f"{self.prompt_name} subsystem."
            )
        )

        demos: List[str] = []
        for ex in examples[: min(8, len(examples))]:
            demos.append(f"USER: {ex.input}\nARIA: {ex.output}".strip())
        demo_block = "\n\n---\n\n".join(demos)

        candidate = (
            f"{base_body}\n\n"
            f"### Examples (auto-mined from successful runs)\n{demo_block}"
        )
        self.run.add_note(f"bootstrap candidate built ({len(demos)} demos)")
        return candidate

    async def _miprov2(self, examples: List[TrainingExample], seed: str) -> str:
        """MIPROv2 placeholder.

        The full MIPROv2 path requires a DSPy ``Module`` and metric. We treat
        the BootstrapFewShot output as the candidate and let MIPROv2 add an
        instruction-tuning preamble when DSPy is fully set up. For the v11
        scaffolding, we return ``seed`` unchanged with an annotation so the
        tuning record is honest about what ran.
        """
        self.run.add_note("MIPROv2 path stubbed — using bootstrap output unchanged")
        return seed

    async def _predict(self, prompt_body: str, user_input: str) -> str:
        """Generate a prediction by sending ``prompt_body`` + ``user_input`` to the LLM."""
        from core.scheduler import ensure_scheduler_started

        scheduler_inst = await ensure_scheduler_started()
        result = await scheduler_inst.submit(
            [
                {"role": "system", "content": prompt_body},
                {"role": "user", "content": user_input},
            ],
            priority="BATCH",
            max_tokens=200,
            temperature=0.0,
            timeout=60.0,
            caller="dspy_tuner.predict",
        )
        return (result.text or "").strip()

    @staticmethod
    def _score(cases, predictions, scorer) -> float:
        if not cases:
            return 1.0
        scored = sum(scorer(c, p) for c, p in zip(cases, predictions))
        return scored / len(cases)


# ─── Entrypoint ──────────────────────────────────────────────────────────────


def main(argv: Optional[List[str]] = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(prog="dspy_tuner")
    parser.add_argument(
        "--prompt", required=True, help="Prompt name to tune (e.g. voice_intent)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Score the candidate but do not promote it.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")

    tuner = DspyTuner(args.prompt)
    run = asyncio.run(tuner.execute(dry_run=args.dry_run))
    print(
        json.dumps(
            {
                "prompt": run.prompt_name,
                "examples_mined": run.examples_mined,
                "candidate_version": run.candidate_version,
                "baseline_score": run.baseline_score,
                "candidate_score": run.candidate_score,
                "promoted": run.promoted,
                "notes": run.notes,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
