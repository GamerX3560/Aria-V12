"""ARIA v12 Phase W — Self-grounding clarifying questions.

Before tier-3 (destructive) skill invocations, ask the brain a small
confidence question. If the brain isn't confident the operator's intent
is clear, return a structured `[CONFIRM]` payload with a *targeted*
question instead of the trust ladder's generic "are you sure?" prompt.

Failure-closed: any error → skip the check, fall through to the
existing trust ladder.

Audit log at ``~/aria/memory/self_grounding.jsonl`` records every check
(asked + skipped) so the operator can tune the threshold later.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("ARIA.self_grounding")

ARIA_DIR = Path.home() / "aria"
DEFAULT_AUDIT_PATH = ARIA_DIR / "memory" / "self_grounding.jsonl"
DEFAULT_THRESHOLD = 0.7
DEFAULT_TIMEOUT = 8.0


_GROUNDING_SYSTEM = """You are ARIA's self-grounding gate. Given a destructive
or outbound skill the operator is about to invoke, decide whether the
intent is unambiguous.

Output strictly this JSON shape:

{
  "confidence": 0.0..1.0,         // how sure you are the operator's intent is clear
  "needs_clarification": true|false,
  "question": "short follow-up question, or empty if no clarification needed"
}

GUIDELINES:
- High confidence (>=0.8) when the action is clearly scoped (file path
  named, recipient given, target specified).
- Low confidence (<0.5) when the args are vague, broad, or the action
  could affect more than the operator likely intends.
- The question must be ONE specific yes/no clarification, not generic
  ("delete *all* files in /home/gamerx/projects/old?" — yes).
- Reply with ONLY the JSON object.
"""


@dataclass
class GroundingResult:
    confidence: float
    needs_clarification: bool
    question: str
    asked: bool
    skipped_reason: Optional[str] = None


@dataclass
class GroundingConfig:
    enabled: bool = True
    threshold: float = DEFAULT_THRESHOLD
    timeout: float = DEFAULT_TIMEOUT
    audit_path: Path = DEFAULT_AUDIT_PATH
    min_tier: int = 3  # tier 3+ get the check; tier 2 already dry-runs


# ─────────────────────────────────────────────────────────────────────
#  Audit log (append-only JSONL)
# ─────────────────────────────────────────────────────────────────────


def _append_audit(
    path: Path,
    *,
    skill: str,
    args_hash: str,
    confidence: float,
    threshold: float,
    asked: bool,
    question: str,
    skipped_reason: Optional[str] = None,
) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "skill": skill,
            "args_hash": args_hash,
            "confidence": round(float(confidence), 3),
            "threshold": float(threshold),
            "asked": bool(asked),
            "question": question,
        }
        if skipped_reason:
            record["skipped_reason"] = skipped_reason
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    except Exception as exc:  # pragma: no cover — defensive
        log.debug("self_grounding: audit write failed: %s", exc)


# ─────────────────────────────────────────────────────────────────────
#  Brain call
# ─────────────────────────────────────────────────────────────────────


async def _ask_brain(
    skill_name: str,
    description: str,
    args: list[str],
    *,
    timeout: float,
) -> Optional[dict[str, Any]]:
    try:
        from core.ollama_client import ollama  # type: ignore
    except Exception as exc:
        log.debug("self_grounding: ollama_client unavailable: %s", exc)
        return None

    user_msg = f"Skill: {skill_name}\nDescription: {description}\nArgs: {args!r}"
    try:
        payload = await asyncio.wait_for(
            asyncio.to_thread(
                ollama.chat_json,
                user_msg,
                system=_GROUNDING_SYSTEM,
                temperature=0.2,
                max_tokens=200,
                timeout=int(timeout),
            ),
            timeout=timeout + 5,
        )
    except asyncio.TimeoutError:
        log.info("self_grounding: brain timed out after %ss", timeout)
        return None
    except Exception as exc:
        log.info("self_grounding: brain call failed: %s", exc)
        return None

    if isinstance(payload, dict):
        return payload
    return None


# ─────────────────────────────────────────────────────────────────────
#  Public API
# ─────────────────────────────────────────────────────────────────────


async def check(
    *,
    skill_name: str,
    description: str,
    args: list[str],
    args_hash: str,
    declared_tier: int,
    config: Optional[GroundingConfig] = None,
) -> GroundingResult:
    """Run the self-grounding check for one invocation.

    Returns a :class:`GroundingResult`. ``asked=True`` means the
    executor SHOULD return a `[CONFIRM]` envelope using ``question``.
    ``asked=False`` means the executor SHOULD proceed (or fall through
    to the next trust-ladder gate).
    """
    cfg = config or GroundingConfig()

    if not cfg.enabled:
        result = GroundingResult(
            confidence=1.0,
            needs_clarification=False,
            question="",
            asked=False,
            skipped_reason="disabled",
        )
        _append_audit(
            cfg.audit_path,
            skill=skill_name,
            args_hash=args_hash,
            confidence=1.0,
            threshold=cfg.threshold,
            asked=False,
            question="",
            skipped_reason="disabled",
        )
        return result

    if declared_tier < cfg.min_tier:
        result = GroundingResult(
            confidence=1.0,
            needs_clarification=False,
            question="",
            asked=False,
            skipped_reason="tier_below_threshold",
        )
        return result

    payload = await _ask_brain(skill_name, description, args, timeout=cfg.timeout)
    if payload is None:
        # Failure-closed — let the existing trust ladder handle it.
        result = GroundingResult(
            confidence=0.0,
            needs_clarification=False,
            question="",
            asked=False,
            skipped_reason="brain_unavailable",
        )
        _append_audit(
            cfg.audit_path,
            skill=skill_name,
            args_hash=args_hash,
            confidence=0.0,
            threshold=cfg.threshold,
            asked=False,
            question="",
            skipped_reason="brain_unavailable",
        )
        return result

    try:
        confidence = float(payload.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    needs_clarification = bool(payload.get("needs_clarification", False))
    question = str(payload.get("question") or "").strip()

    asked = needs_clarification and confidence < cfg.threshold and bool(question)

    _append_audit(
        cfg.audit_path,
        skill=skill_name,
        args_hash=args_hash,
        confidence=confidence,
        threshold=cfg.threshold,
        asked=asked,
        question=question,
    )

    return GroundingResult(
        confidence=confidence,
        needs_clarification=needs_clarification,
        question=question,
        asked=asked,
    )
