"""ARIA v12 Phase G — Multi-intent decomposition.

Compound prompts (e.g. "open Brave, search for benchmarks, screenshot
the top result, email it to me") are decomposed into a DAG of atomic
intents that the existing :mod:`core.skill_executor` runs in
topological order. Each intent's verifier ``summary`` is substituted
into downstream intents that reference it via ``{{intent_id.output}}``.

Failure-closed: any decomposition error falls back to the brain's
existing single-skill dispatch path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

log = logging.getLogger("ARIA.multi_intent")

PLACEHOLDER_RE = re.compile(r"\{\{(?P<id>[A-Za-z0-9_]+)\.output\}\}")


# ─────────────────────────────────────────────────────────────────────
#  Schemas
# ─────────────────────────────────────────────────────────────────────


class Intent(BaseModel):
    """One atomic intent in the DAG."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., description="Short snake_case identifier, unique per DAG")
    description: str = Field(..., description="Human-readable goal")
    skill_hint: Optional[str] = Field(
        None, description="Best-guess skill name (e.g. 'browser_agent')"
    )
    args_hint: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    expected_output: Optional[str] = Field(
        None, description="What this intent should produce, in plain English"
    )

    @field_validator("id")
    @classmethod
    def _id_is_snake(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", v):
            raise ValueError(
                f"intent id {v!r} must be lowercase snake_case starting with a letter"
            )
        return v


class IntentList(BaseModel):
    """Result of a successful decomposition."""

    model_config = ConfigDict(extra="ignore")

    intents: list[Intent]
    rationale: Optional[str] = None

    def topological_order(self) -> list[Intent]:
        """Kahn's algorithm; raises on cycles or missing deps."""
        by_id: dict[str, Intent] = {i.id: i for i in self.intents}
        if len(by_id) != len(self.intents):
            raise ValueError("duplicate intent ids")
        indeg: dict[str, int] = {i.id: 0 for i in self.intents}
        for intent in self.intents:
            for dep in intent.depends_on:
                if dep not in by_id:
                    raise ValueError(
                        f"intent {intent.id!r} depends on unknown id {dep!r}"
                    )
                indeg[intent.id] += 1
        # Stable-by-input-order traversal
        queue = [i for i in self.intents if indeg[i.id] == 0]
        out: list[Intent] = []
        while queue:
            current = queue.pop(0)
            out.append(current)
            for intent in self.intents:
                if current.id in intent.depends_on:
                    indeg[intent.id] -= 1
                    if indeg[intent.id] == 0:
                        queue.append(intent)
        if len(out) != len(self.intents):
            raise ValueError("cycle detected in intent DAG")
        return out


# ─────────────────────────────────────────────────────────────────────
#  Heuristic decomposer (no-LLM trigger detection)
# ─────────────────────────────────────────────────────────────────────


_CONNECTIVES = (
    " then ",
    " and then ",
    " after that ",
    "; then ",
    "; ",
    ", then ",
)


def looks_compound(prompt: str) -> bool:
    """Cheap pre-LLM check — only ask for a DAG when there's likely one."""
    if not prompt:
        return False
    lower = prompt.lower()
    return any(token in lower for token in _CONNECTIVES) or lower.count(",") >= 2


# ─────────────────────────────────────────────────────────────────────
#  LLM-driven decomposer
# ─────────────────────────────────────────────────────────────────────


_DECOMPOSE_SYSTEM = """You are ARIA's multi-intent decomposer. Given a compound user prompt,
output a DAG of atomic intents that ARIA's skill executor can run in
topological order.

RULES:
1. Each intent must be doable by ONE skill invocation. Do NOT bundle
   "open browser AND search" into one intent — split them.
2. Each intent has a stable, lowercase snake_case id (e.g. "open_app",
   "search_web", "screenshot_screen").
3. ``depends_on`` lists ids that must finish first.
4. To reference an upstream output, embed `{{<upstream_id>.output}}` in
   the description or args_hint.
5. ``skill_hint`` names a likely skill from this catalog:
   ``email_agent``, ``browser_agent``, ``file_intelligence``,
   ``screenshot_agent``, ``desktop_agent``, ``deep_research_agent``,
   ``git_status_aria``, ``social_agent``, ``memory_agent``,
   ``aider_agent``. If unsure, leave skill_hint null.
6. Return at most 6 intents. If the prompt isn't actually compound,
   return a single-intent list.

Reply with ONLY the JSON object — no prose around it.
"""


async def decompose(
    prompt: str,
    *,
    timeout: float = 45.0,
) -> Optional[IntentList]:
    """Ask the brain for a DAG. Returns None on any failure (fail-open)."""
    if not prompt or not looks_compound(prompt):
        return None

    try:
        from core.ollama_client import ollama  # type: ignore
    except Exception as exc:  # pragma: no cover — defensive
        log.debug("multi_intent: ollama_client unavailable: %s", exc)
        return None

    try:
        payload = await asyncio.wait_for(
            asyncio.to_thread(
                ollama.chat_json,
                prompt,
                system=_DECOMPOSE_SYSTEM,
                temperature=0.2,
                max_tokens=600,
                timeout=int(timeout),
            ),
            timeout=timeout + 10,
        )
    except asyncio.TimeoutError:
        log.info("multi_intent: brain timed out after %ss", timeout)
        return None
    except Exception as exc:
        log.info("multi_intent: brain call failed: %s", exc)
        return None

    return _validate_payload(payload)


def _validate_payload(payload: Any) -> Optional[IntentList]:
    """Validate a parsed JSON payload (dict OR list) into an IntentList.

    Tolerant of:
    - ``[<intent>, …]`` — model returned the list directly
    - ``{"intents": [...]}`` — canonical
    - ``{"intent_id": "..."}`` instead of ``{"id": "..."}`` field names
    """
    # Normalize to canonical {"intents": [...]} shape
    if isinstance(payload, list):
        payload = {"intents": payload}
    if not isinstance(payload, dict):
        return None
    intents = payload.get("intents") or []
    if not isinstance(intents, list):
        return None

    # Field aliasing — model often uses intent_id / output instead of id
    normalized: list[dict[str, Any]] = []
    for raw in intents:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        if "id" not in item and "intent_id" in item:
            item["id"] = item.pop("intent_id")
        # args_hint may be a string when the model collapses it; coerce to list
        ah = item.get("args_hint")
        if isinstance(ah, str):
            item["args_hint"] = [ah]
        elif ah is None:
            item["args_hint"] = []
        # depends_on similarly
        deps = item.get("depends_on")
        if isinstance(deps, str):
            item["depends_on"] = [deps] if deps else []
        elif deps is None:
            item["depends_on"] = []
        normalized.append(item)

    try:
        ilist = IntentList.model_validate(
            {"intents": normalized, "rationale": payload.get("rationale")}
        )
    except Exception as exc:
        log.debug("multi_intent: schema validate failed: %s", exc)
        return None
    if not ilist.intents:
        return None
    try:
        ilist.topological_order()
    except ValueError as exc:
        log.info("multi_intent: invalid DAG: %s", exc)
        return None
    return ilist


def _parse_to_intent_list(raw: str) -> Optional[IntentList]:
    """Parse a raw text reply from the brain into an IntentList.

    Kept for tests and as a fallback for callers that already have raw
    text. Production path uses ``ollama.chat_json`` which returns a
    pre-parsed dict.
    """
    if not raw:
        return None
    try:
        first = raw.index("{")
        last = raw.rindex("}")
    except ValueError:
        log.debug("multi_intent: no JSON braces in reply")
        return None
    try:
        payload = json.loads(raw[first : last + 1])
    except json.JSONDecodeError as exc:
        log.debug("multi_intent: JSON decode failed: %s", exc)
        return None
    return _validate_payload(payload)


# ─────────────────────────────────────────────────────────────────────
#  DAG runner
# ─────────────────────────────────────────────────────────────────────


@dataclass
class IntentResult:
    intent: Intent
    status: str  # 'ok' | 'unverified' | 'blocked' | 'confirm' | 'skipped'
    summary: str = ""
    elapsed_ms: int = 0


@dataclass
class DagRunReport:
    started_at: datetime
    elapsed_s: float = 0.0
    overall_status: str = "ok"  # 'ok' | 'partial' | 'failed' | 'confirm'
    results: list[IntentResult] = field(default_factory=list)

    def render_envelope(self) -> str:
        """Multi-line verifier envelope the brain quotes verbatim."""
        if self.overall_status == "ok":
            head = "[VERIFIED] multi-intent — all steps succeeded"
        elif self.overall_status == "partial":
            head = "[PARTIAL] multi-intent — some steps failed"
        elif self.overall_status == "confirm":
            head = "[CONFIRM] multi-intent — paused awaiting confirmation"
        else:
            head = "[UNVERIFIED] multi-intent — DAG halted"
        lines = [head]
        for i, result in enumerate(self.results, 1):
            badge = {
                "ok": "✓",
                "unverified": "✗",
                "blocked": "■",
                "confirm": "?",
                "skipped": "·",
            }.get(result.status, "?")
            short = (result.summary or "").splitlines()[0][:120]
            lines.append(f"  {badge} step {i} ({result.intent.id}): {short}")
        return "\n".join(lines)


def _substitute_placeholders(
    args: list[str],
    upstream: dict[str, str],
) -> list[str]:
    """Replace `{{intent_id.output}}` tokens with upstream summaries."""
    out: list[str] = []
    for arg in args:

        def _swap(match: re.Match[str]) -> str:
            return upstream.get(match.group("id"), match.group(0))

        out.append(PLACEHOLDER_RE.sub(_swap, arg))
    return out


async def run_dag(
    ilist: IntentList,
    *,
    channel: str = "cli",
    timeout_per_intent: int = 60,
    halt_on_failure: bool = True,
) -> DagRunReport:
    """Execute the DAG via the verifier-aware skill executor."""
    from core.skill_executor import invoke as skill_invoke  # local import

    started = datetime.now(timezone.utc)
    started_perf = asyncio.get_event_loop().time()
    report = DagRunReport(started_at=started)

    upstream: dict[str, str] = {}
    halted = False

    for intent in ilist.topological_order():
        if halted:
            report.results.append(
                IntentResult(intent=intent, status="skipped", summary="(skipped)")
            )
            continue

        if not intent.skill_hint:
            report.results.append(
                IntentResult(
                    intent=intent,
                    status="unverified",
                    summary="no skill_hint provided",
                )
            )
            if halt_on_failure:
                halted = True
            continue

        # Substitute placeholders from upstream summaries
        args = _substitute_placeholders(list(intent.args_hint), upstream)

        try:
            result = await skill_invoke(
                intent.skill_hint,
                args=args,
                channel=channel,
                timeout=timeout_per_intent,
            )
        except Exception as exc:
            report.results.append(
                IntentResult(
                    intent=intent,
                    status="unverified",
                    summary=f"executor raised: {exc}",
                )
            )
            if halt_on_failure:
                halted = True
            continue

        if result.confirmation_required:
            report.results.append(
                IntentResult(
                    intent=intent,
                    status="confirm",
                    summary=result.summary,
                    elapsed_ms=result.elapsed_ms,
                )
            )
            halted = True  # Always pause for confirmation
            continue

        if result.verified:
            upstream[intent.id] = result.summary
            report.results.append(
                IntentResult(
                    intent=intent,
                    status="ok",
                    summary=result.summary,
                    elapsed_ms=result.elapsed_ms,
                )
            )
        else:
            report.results.append(
                IntentResult(
                    intent=intent,
                    status="unverified",
                    summary=result.summary,
                    elapsed_ms=result.elapsed_ms,
                )
            )
            if halt_on_failure:
                halted = True

    # Determine overall status
    statuses = [r.status for r in report.results]
    if any(s == "confirm" for s in statuses):
        report.overall_status = "confirm"
    elif all(s == "ok" for s in statuses):
        report.overall_status = "ok"
    elif any(s == "ok" for s in statuses):
        report.overall_status = "partial"
    else:
        report.overall_status = "failed"

    report.elapsed_s = asyncio.get_event_loop().time() - started_perf
    return report
