"""
ARIA v11 — GEPA-inspired skill evolver
═══════════════════════════════════════════════════════
Phase 1.5 / Task 23.

The GEPA (Generic Evolutionary Prompt Adaptation) loop:

    detect_failure → reflect → propose mutation → A/B test → promote/discard

We use it to evolve prompts associated with skills/intents. Failures come
from ``exec_history`` (rows with ``ok=false``); the LLM reflects on them
in natural language, proposes a mutation to the active prompt, the eval
harness A/B tests both prompts on the appropriate fixture set, and we
promote the winner via ``core/prompt_versions.py``.

This module owns the *prompt* side of skill evolution. Code-level skill
discovery / install lives in ``core/skill_evolver.py`` (untouched).

Non-goals: full GEPA paper fidelity. The point is a self-contained, safe
loop that can run as a cron job and prove value before we layer on more.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import List, Optional

log = logging.getLogger("ARIA.gepa")

# Promote when the candidate beats the baseline by at least this margin.
PROMOTE_DELTA = 0.05
# Look at the last N exec_history rows when collecting failures.
HISTORY_TAIL = 500


# ─── Failure mining ──────────────────────────────────────────────────────────


@dataclass
class FailureRow:
    cmd: str
    obs: str
    ctx: str
    ts: float


def collect_failures(prompt_name: str, *, limit: int = 30) -> List[FailureRow]:
    """Pull recent failed rows tagged with ``prompt_name`` (or its keyword)."""
    from core.exec_history import HISTORY_FILE

    if not HISTORY_FILE.exists():
        return []

    try:
        lines = HISTORY_FILE.read_text().strip().splitlines()
    except Exception as e:
        log.warning(f"could not read exec_history: {e}")
        return []

    keyword = prompt_name.replace("_", " ")
    out: List[FailureRow] = []
    for line in reversed(lines[-HISTORY_TAIL:]):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except Exception:
            continue
        if entry.get("ok"):
            continue
        ctx = (entry.get("ctx") or "").lower()
        if prompt_name not in ctx and keyword not in ctx:
            continue
        out.append(
            FailureRow(
                cmd=str(entry.get("cmd", ""))[:400],
                obs=str(entry.get("obs", ""))[:400],
                ctx=str(entry.get("ctx", "")),
                ts=float(entry.get("ts", 0)),
            )
        )
        if len(out) >= limit:
            break
    return out


# ─── GEPA cycle ──────────────────────────────────────────────────────────────


@dataclass
class GepaCycle:
    prompt_name: str
    started_at: float = field(default_factory=time.time)
    failures_used: int = 0
    reflection: str = ""
    candidate_body: str = ""
    baseline_score: Optional[float] = None
    candidate_score: Optional[float] = None
    promoted: bool = False
    notes: List[str] = field(default_factory=list)

    def add_note(self, msg: str) -> None:
        log.info(f"[GEPA] {msg}")
        self.notes.append(msg)


class SkillEvolverGEPA:
    """Run a single GEPA cycle for a named prompt."""

    def __init__(self, prompt_name: str):
        self.prompt_name = prompt_name
        self.cycle = GepaCycle(prompt_name=prompt_name)

    async def run(self, *, dry_run: bool = False) -> GepaCycle:
        # 1. detect_failure
        failures = collect_failures(self.prompt_name)
        self.cycle.failures_used = len(failures)
        if not failures:
            self.cycle.add_note("no failures — skipping")
            return self.cycle

        # 2. reflect
        reflection = await self._reflect(failures)
        self.cycle.reflection = reflection
        if not reflection:
            self.cycle.add_note("reflection failed — skipping")
            return self.cycle

        # 3. propose mutation
        candidate = await self._propose_mutation(reflection)
        if not candidate:
            self.cycle.add_note("mutation proposal failed — skipping")
            return self.cycle
        self.cycle.candidate_body = candidate

        # 4. A/B test
        from core.evals import contains_any_scorer, load_fixtures
        from core.prompt_versions import add_version, get_active, swap

        fixtures_map = load_fixtures(self.prompt_name)
        cases = fixtures_map.get(self.prompt_name, [])
        if not cases:
            self.cycle.add_note("no fixtures — cannot A/B test, skipping promotion")
            return self.cycle

        baseline = get_active(self.prompt_name)
        baseline_predictions = []
        if baseline:
            baseline_predictions = [
                await self._predict(baseline.body, c.input) for c in cases
            ]
        candidate_predictions = [await self._predict(candidate, c.input) for c in cases]

        cand_score = self._score(cases, candidate_predictions, contains_any_scorer)
        base_score = (
            self._score(cases, baseline_predictions, contains_any_scorer)
            if baseline_predictions
            else None
        )
        self.cycle.baseline_score = base_score
        self.cycle.candidate_score = cand_score
        self.cycle.add_note(f"A/B candidate={cand_score:.3f} baseline={base_score!r}")

        if dry_run:
            self.cycle.add_note("DRY-RUN — not promoting")
            return self.cycle

        # 5. promote / discard
        version = add_version(
            self.prompt_name,
            candidate,
            score=cand_score,
            promote=False,
        )
        if base_score is None or cand_score - base_score >= PROMOTE_DELTA:
            msg = swap(
                self.prompt_name,
                version,
                reason=(
                    f"gepa: candidate {cand_score:.3f} > "
                    f"baseline {base_score!r} (delta ≥ {PROMOTE_DELTA})"
                ),
            )
            self.cycle.promoted = True
            self.cycle.add_note(f"promoted: {msg}")
        else:
            self.cycle.add_note(
                f"discarded — delta {cand_score - (base_score or 0):+.3f} < {PROMOTE_DELTA}"
            )
        return self.cycle

    # ─── Internals ───────────────────────────────────────────────────

    async def _reflect(self, failures: List[FailureRow]) -> str:
        """Ask the LLM to summarize root causes across recent failures."""
        from core.scheduler import ensure_scheduler_started

        scheduler_inst = await ensure_scheduler_started()
        rows = "\n".join(
            f"- input: {f.cmd[:120]} | observed: {f.obs[:120]}" for f in failures
        )
        result = await scheduler_inst.submit(
            [
                {
                    "role": "system",
                    "content": (
                        "/no_think\nYou are an autonomous-agent post-mortem analyst. "
                        "Read the failure rows and write 3-5 short bullets describing "
                        "ROOT CAUSES (not symptoms). No fluff, no apologies."
                    ),
                },
                {"role": "user", "content": rows},
            ],
            priority="BATCH",
            max_tokens=400,
            temperature=0.2,
            timeout=90.0,
            caller="gepa.reflect",
        )
        return (result.text or "").strip()

    async def _propose_mutation(self, reflection: str) -> str:
        """Ask the LLM to mutate the active prompt body to address ``reflection``."""
        from core.prompt_versions import get_active
        from core.scheduler import ensure_scheduler_started

        baseline = get_active(self.prompt_name)
        base_body = (
            baseline.body
            if baseline
            else (
                f"You are the {self.prompt_name} subsystem of ARIA. Handle the user's "
                f"request safely and concisely."
            )
        )

        scheduler_inst = await ensure_scheduler_started()
        result = await scheduler_inst.submit(
            [
                {
                    "role": "system",
                    "content": (
                        "/no_think\nYou are a prompt engineer. Rewrite the BASE PROMPT "
                        "to fix the ROOT CAUSES listed. Preserve tone and length. "
                        "Do not introduce new tools or capabilities the system "
                        "doesn't already have. Output ONLY the new prompt body — "
                        "no commentary."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"BASE PROMPT:\n{base_body}\n\nROOT CAUSES:\n{reflection}"
                    ),
                },
            ],
            priority="BATCH",
            max_tokens=800,
            temperature=0.3,
            timeout=120.0,
            caller="gepa.mutate",
        )
        return (result.text or "").strip()

    async def _predict(self, prompt_body: str, user_input: str) -> str:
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
            caller="gepa.predict",
        )
        return (result.text or "").strip()

    @staticmethod
    def _score(cases, predictions, scorer) -> float:
        if not cases:
            return 1.0
        scored = sum(scorer(c, p) for c, p in zip(cases, predictions))
        return scored / len(cases)


# ─── Convenience entrypoint ──────────────────────────────────────────────────


async def run_cycle(prompt_name: str, *, dry_run: bool = False) -> GepaCycle:
    return await SkillEvolverGEPA(prompt_name).run(dry_run=dry_run)
