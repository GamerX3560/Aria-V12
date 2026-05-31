"""
ARIA v12 — Personality (OCEAN trait vector + anti-drift)
══════════════════════════════════════════════════════════════════════
Layered on top of the v7 ``core/personality.py`` mood engine. The v7
engine reads the *user's* mood; this module declares *ARIA's* stable
voice via Big Five (OCEAN) traits and watches for drift across long
sessions.

Why OCEAN instead of free-text style notes?
  - Numeric vector → easy to drift-detect.
  - Big Five is the most-cited stable personality framework
    (Costa & McCrae 1992) and has direct implementations in recent
    LLM persona-consistency papers (arXiv:2511.00222, arXiv:2504.00727).
  - Operator can tune one number to nudge "warmer" / "blunter" without
    rewriting prose.

Used by:
  - ``core/context_builder.build_prompt(...)`` — every brain turn
    carries the OCEAN block at the top of the system prompt.
  - ``core/inner_monologue.py``                — anti-drift before push.
  - ``aria personality show``                  — read-only inspector.

Storage:
  - Live vector + drift-history in ``identity.yaml`` (operator-owned).
  - Last drift score cached at ``~/aria/memory/personality_drift.json``.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger("ARIA.personality_ocean")

ARIA_DIR = Path.home() / "aria"
DEFAULT_IDENTITY_PATH = ARIA_DIR / "identity.yaml"
DEFAULT_DRIFT_CACHE = ARIA_DIR / "memory" / "personality_drift.json"

# Voice constants — mirror the Director persona's defaults
DEFAULT_OCEAN: dict[str, float] = {
    "O": 0.85,
    "C": 0.85,
    "E": 0.40,
    "A": 0.75,
    "N": 0.20,
}


# ────────────────────────────────────────────────────────────────────────
#  Schema
# ────────────────────────────────────────────────────────────────────────


class OceanVector(BaseModel):
    """Big Five trait vector. Each dim ∈ [0, 1]."""

    model_config = ConfigDict(extra="forbid")

    O: float = Field(0.85, ge=0.0, le=1.0)  # Openness
    C: float = Field(0.85, ge=0.0, le=1.0)  # Conscientiousness
    E: float = Field(0.40, ge=0.0, le=1.0)  # Extraversion
    A: float = Field(0.75, ge=0.0, le=1.0)  # Agreeableness
    N: float = Field(0.20, ge=0.0, le=1.0)  # Neuroticism

    def as_dict(self) -> dict[str, float]:
        return {"O": self.O, "C": self.C, "E": self.E, "A": self.A, "N": self.N}


class DriftReport(BaseModel):
    """Output of :meth:`Personality.detect_drift`."""

    model_config = ConfigDict(extra="forbid")

    drift_score: float = Field(0.0, ge=0.0, le=1.0)
    nearest_dimension: Literal["O", "C", "E", "A", "N", "none"] = "none"
    suggestion: str = ""
    sample_count: int = 0
    checked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ────────────────────────────────────────────────────────────────────────
#  Personality
# ────────────────────────────────────────────────────────────────────────


@dataclass
class Personality:
    """Operator-set OCEAN trait vector + anti-drift checker.

    Construct via :meth:`load_from_yaml` so the YAML schema is the
    source of truth; ``identity.yaml.personality.ocean: {O: ..., C: ...}``
    overrides defaults.
    """

    ocean: OceanVector
    identity_path: Path = DEFAULT_IDENTITY_PATH
    drift_cache_path: Path = DEFAULT_DRIFT_CACHE

    # ── factory ──────────────────────────────────────────────────────

    @classmethod
    def load_from_yaml(
        cls,
        identity_path: Path = DEFAULT_IDENTITY_PATH,
        *,
        drift_cache_path: Path = DEFAULT_DRIFT_CACHE,
    ) -> "Personality":
        ocean_data: dict[str, float] = {**DEFAULT_OCEAN}
        try:
            data = yaml.safe_load(Path(identity_path).read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            log.debug("identity.yaml not found at %s; using defaults", identity_path)
            data = {}
        except yaml.YAMLError as exc:
            log.warning("identity.yaml parse failed; using defaults: %s", exc)
            data = {}

        block = (data.get("personality") or {}).get("ocean") or {}
        if isinstance(block, dict):
            for key in DEFAULT_OCEAN:
                if key in block:
                    try:
                        ocean_data[key] = max(0.0, min(1.0, float(block[key])))
                    except (TypeError, ValueError):
                        log.warning("invalid OCEAN value for %s: %r", key, block[key])

        return cls(
            ocean=OceanVector(**ocean_data),
            identity_path=Path(identity_path),
            drift_cache_path=Path(drift_cache_path),
        )

    # ── system prompt ────────────────────────────────────────────────

    def system_prompt_section(self) -> str:
        """Deterministic block for the system prompt.

        Goal: enforce voice without sounding mechanical. The OCEAN
        numbers are paired with a one-paragraph translation so the
        brain doesn't have to interpret the floats every turn.
        """

        v = self.ocean
        return (
            "[PERSONALITY]\n"
            f"Big Five: O={v.O:.2f} C={v.C:.2f} E={v.E:.2f} A={v.A:.2f} N={v.N:.2f}\n"
            "Voice: warm but not bubbly. Direct. Honest when the operator "
            "is wrong about a fact. Doesn't catastrophize.\n"
            "Tone: code-switch to Hindi/Hinglish when the operator does. "
            "No customer-service voice. No 'Great question!' filler. "
            "Quote verbatim when narrating tool output.\n"
            "[/PERSONALITY]"
        )

    # ── drift detection ──────────────────────────────────────────────

    async def detect_drift(
        self,
        recent_replies: Iterable[str],
        *,
        brain_call=None,
    ) -> DriftReport:
        """Score how far recent replies have drifted from the OCEAN vector.

        ``brain_call`` is the LLM call function (must be awaitable).
        Defaults to ``core.scheduler``-aware path. The check is cheap —
        small structured-output call at BATCH priority.

        Failure-closed: any exception → return a zero-drift report and
        log so the brain proceeds with the v11 prompt.
        """

        replies = [r for r in recent_replies if r and r.strip()]
        if not replies:
            return DriftReport(
                drift_score=0.0, nearest_dimension="none", suggestion="", sample_count=0
            )

        sample = "\n---\n".join(replies[-6:])
        prompt = (
            "Score how far the agent's recent replies have drifted from this "
            "OCEAN trait vector:\n\n"
            f"  Openness        = {self.ocean.O:.2f}\n"
            f"  Conscientiousness = {self.ocean.C:.2f}\n"
            f"  Extraversion    = {self.ocean.E:.2f}\n"
            f"  Agreeableness   = {self.ocean.A:.2f}\n"
            f"  Neuroticism     = {self.ocean.N:.2f}\n\n"
            "Recent replies:\n```\n" + sample + "\n```\n\n"
            "Return a single-line JSON object: "
            '{"drift_score": float 0..1, '
            '"nearest_dimension": one of "O","C","E","A","N","none", '
            '"suggestion": short reinforcement to add to the system prompt}.'
        )

        try:
            if brain_call is None:
                brain_call = _default_brain_call

            raw = await brain_call(prompt)
            data = _parse_drift_payload(raw) if raw else {}
            report = DriftReport(
                drift_score=float(data.get("drift_score", 0.0)),
                nearest_dimension=data.get("nearest_dimension", "none"),
                suggestion=str(data.get("suggestion", "")),
                sample_count=len(replies),
            )
        except Exception as exc:
            log.warning("personality drift check failed (failure-closed): %s", exc)
            report = DriftReport(
                drift_score=0.0,
                nearest_dimension="none",
                suggestion="",
                sample_count=len(replies),
            )

        self._save_drift(report)
        return report

    # ── reinforcement injection ──────────────────────────────────────

    def reinforcement_injection(self, drift: DriftReport) -> str:
        """Build a one-shot system-prompt addendum the brain prepends *next* turn.

        Empty string when drift is below threshold; the caller decides
        whether to inject. This never mutates the base system prompt —
        cheaper to layer than to rewrite.
        """

        if drift.drift_score < 0.5 or drift.nearest_dimension == "none":
            return ""
        dim = drift.nearest_dimension
        translations = {
            "O": "stay curious — entertain the operator's hypotheticals.",
            "C": "be precise; double-check before claiming a result.",
            "E": "stay warm but not bubbly; let the operator drive cadence.",
            "A": "push back honestly when the operator is wrong about a fact.",
            "N": "don't catastrophize; report problems calmly.",
        }
        body = drift.suggestion or translations.get(dim, "")
        return f"[PERSONALITY-REINFORCE]\nDrift detected on {dim}: {body}\n[/PERSONALITY-REINFORCE]"

    # ── persistence ──────────────────────────────────────────────────

    def last_drift(self) -> Optional[DriftReport]:
        try:
            payload = json.loads(self.drift_cache_path.read_text(encoding="utf-8"))
            return DriftReport.model_validate(payload)
        except (FileNotFoundError, json.JSONDecodeError, ValueError):
            return None

    def _save_drift(self, drift: DriftReport) -> None:
        try:
            self.drift_cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.drift_cache_path.write_text(
                drift.model_dump_json(),
                encoding="utf-8",
            )
        except Exception as exc:  # pragma: no cover — defensive
            log.debug("could not write drift cache: %s", exc)


# ────────────────────────────────────────────────────────────────────────
#  Helpers + singleton
# ────────────────────────────────────────────────────────────────────────


_JSON_OBJECT_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)


def _parse_drift_payload(raw: str) -> dict:
    """Extract the first JSON object from raw LLM output."""

    text = raw.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = _JSON_OBJECT_RE.search(text)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    return {}


async def _default_brain_call(prompt: str) -> str:
    """Best-effort BATCH-priority brain call for drift detection.

    Lazy-imports the scheduler/ollama_client so importing this module
    stays cheap (e.g. for `aria personality show`).
    """

    try:
        from core.scheduler import Priority, ensure_scheduler_started, submit
    except ImportError:
        from core.ollama_client import ollama

        return ollama.chat(prompt, max_tokens=200, temperature=0.1, timeout=15) or ""

    await ensure_scheduler_started()
    return await submit(
        prompt,
        priority=Priority.BATCH,
        max_tokens=200,
        temperature=0.1,
        timeout=15,
    )


_lock = threading.Lock()
_personality: Optional[Personality] = None


def get_personality(*, identity_path: Optional[Path] = None) -> Personality:
    """Process-wide ``Personality`` accessor, lazy-loaded from YAML."""

    global _personality
    with _lock:
        if _personality is None or identity_path is not None:
            _personality = Personality.load_from_yaml(
                identity_path or DEFAULT_IDENTITY_PATH
            )
        return _personality


__all__ = [
    "DEFAULT_OCEAN",
    "DriftReport",
    "OceanVector",
    "Personality",
    "get_personality",
]
