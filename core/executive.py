"""
ARIA v12 — Executive layer
══════════════════════════════════════════════════════════════════════
The autonomous tick loop that turns ARIA from "task runner" into
"persistent intelligence with its own goals". Sits above the brain at
``Priority.BATCH`` so it never preempts a real user turn.

Three triggers (per proactiveagents.dev):

  TIME    — heartbeat every ``config.executive.tick_seconds`` (default 60)
  CHANGE  — ``on_memory_tree_leaf_added``, ``on_skill_failure``,
            ``on_integration_delta`` callbacks enqueue follow-up goals
  MESSAGE — already handled by the brain's user-input ingress; the
            Executive only updates ``_user_active_until``

Every tick:
  1. Skip if scheduler is busy or the operator was active recently.
  2. Pick the next goal via :meth:`GoalStack.pick_next`.
  3. Ask the brain (BATCH priority, structured-output) for an
     :class:`ExecutiveDecision` describing what to do.
  4. Dispatch via :func:`core.skill_executor.invoke` if the decision
     names a skill, ask the operator if confidence is high enough,
     otherwise mark progress and wait.
  5. Record an :class:`ExecutiveTick` to ``exec_history`` so the
     self-improvement daemon can learn from it.

Failure-closed everywhere: any exception in the loop becomes a logged
``skipped_reason`` on the ExecutiveTick, never a crash.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.goal_stack import (
    Goal,
    GoalKind,
    GoalStack,
    GoalStatus,
    get_stack,
)

log = logging.getLogger("ARIA.executive")

DEFAULT_TICK_SECONDS = 60
DEFAULT_QUEUE_THRESHOLD = 3
DEFAULT_USER_ACTIVE_WINDOW_S = 120
EXEC_HISTORY_KIND = "executive.tick"


# ────────────────────────────────────────────────────────────────────────
#  Datatypes
# ────────────────────────────────────────────────────────────────────────


class ExecutiveDecision(BaseModel):
    """What the brain decides at one tick."""

    model_config = ConfigDict(extra="ignore")

    action: str = Field(
        ...,
        description="dispatch_skill | ask_operator | wait | close_goal | split_goal",
    )
    confidence: float = Field(0.5, ge=0.0, le=1.0)
    rationale: str = ""
    skill_name: Optional[str] = None
    skill_args: list[str] = Field(default_factory=list)
    new_subgoals: list[str] = Field(default_factory=list)
    operator_question: Optional[str] = None
    target_status: Optional[str] = None  # for close_goal


@dataclass
class ExecutiveTick:
    """One tick of the Executive loop."""

    started_at: datetime
    goal_id: Optional[int]
    decision: Optional[ExecutiveDecision]
    dispatched_skill: Optional[str]
    verified: bool
    elapsed_ms: int
    notes: list[str] = field(default_factory=list)
    skipped_reason: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "goal_id": self.goal_id,
            "decision": self.decision.model_dump(mode="json")
            if self.decision
            else None,
            "dispatched_skill": self.dispatched_skill,
            "verified": self.verified,
            "elapsed_ms": self.elapsed_ms,
            "notes": list(self.notes),
            "skipped_reason": self.skipped_reason,
        }


# ────────────────────────────────────────────────────────────────────────
#  Configuration
# ────────────────────────────────────────────────────────────────────────


@dataclass
class ExecutiveConfig:
    """All knobs in one place. Loaded from ``config.yaml`` ``executive:``."""

    enabled: bool = True
    tick_seconds: int = DEFAULT_TICK_SECONDS
    queue_threshold: int = DEFAULT_QUEUE_THRESHOLD
    user_active_window_s: int = DEFAULT_USER_ACTIVE_WINDOW_S
    max_ticks_per_hour: int = 60
    confidence_floor: float = 0.4

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "ExecutiveConfig":
        if not data:
            return cls()
        return cls(
            enabled=bool(data.get("enabled", True)),
            tick_seconds=int(data.get("tick_seconds", DEFAULT_TICK_SECONDS)),
            queue_threshold=int(data.get("queue_threshold", DEFAULT_QUEUE_THRESHOLD)),
            user_active_window_s=int(
                data.get("user_active_window_s", DEFAULT_USER_ACTIVE_WINDOW_S)
            ),
            max_ticks_per_hour=int(data.get("max_ticks_per_hour", 60)),
            confidence_floor=float(data.get("confidence_floor", 0.4)),
        )


# ────────────────────────────────────────────────────────────────────────
#  Executive
# ────────────────────────────────────────────────────────────────────────


class Executive:
    """Autonomous tick loop. Single source of truth for "work on now"."""

    def __init__(
        self,
        *,
        config: Optional[ExecutiveConfig] = None,
        goal_stack: Optional[GoalStack] = None,
        brain_call: Optional[Callable[..., Awaitable[ExecutiveDecision]]] = None,
        skill_invoke: Optional[Callable[..., Awaitable[Any]]] = None,
        scheduler_busy: Optional[Callable[[], bool]] = None,
        operator_notify: Optional[Callable[[str, Any], Awaitable[None]]] = None,
        autonomy_lock: Optional[asyncio.Lock] = None,
    ) -> None:
        self.config = config or ExecutiveConfig()
        self.goals = goal_stack or get_stack()
        self._brain_call = brain_call or _default_decide
        self._skill_invoke = skill_invoke
        self._scheduler_busy = scheduler_busy or _default_scheduler_busy
        self._operator_notify = operator_notify
        self._autonomy_lock = autonomy_lock or asyncio.Lock()

        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._user_active_until: float = 0.0
        self._last_tick: Optional[ExecutiveTick] = None
        self._tick_history: list[ExecutiveTick] = []
        self._tick_count = 0

    # ── lifecycle ────────────────────────────────────────────────────

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        if not self.config.enabled:
            log.info("[EXEC] disabled in config; not starting")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="aria-executive")
        log.info("[EXEC] started; tick=%ds", self.config.tick_seconds)

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        log.info("[EXEC] stopped")

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("[EXEC] tick raised; continuing")
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.config.tick_seconds,
                )
            except asyncio.TimeoutError:
                continue

    # ── public API ───────────────────────────────────────────────────

    async def tick_once(self) -> ExecutiveTick:
        """Run a single tick. Always returns an ExecutiveTick.

        Public so cron jobs / tests / `aria executive run-once` can
        force a tick without spawning the loop.
        """

        started_at = datetime.now(timezone.utc)
        started_perf = time.perf_counter()
        notes: list[str] = []

        skip = self._maybe_skip_reason()
        if skip:
            tick = self._build_tick(
                started_at, None, None, None, False, started_perf, notes, skipped=skip
            )
            return self._record(tick)

        async with self._autonomy_lock:
            goal = self.goals.pick_next() or self.goals.pick_next(
                kind=GoalKind.STANDING
            )
            if goal is None:
                tick = self._build_tick(
                    started_at,
                    None,
                    None,
                    None,
                    False,
                    started_perf,
                    notes,
                    skipped="no_goals",
                )
                return self._record(tick)

            try:
                decision = await self._brain_call(goal, self)
            except asyncio.TimeoutError:
                notes.append("brain timeout")
                tick = self._build_tick(
                    started_at,
                    goal.id,
                    None,
                    None,
                    False,
                    started_perf,
                    notes,
                    skipped="brain_timeout",
                )
                return self._record(tick)
            except Exception as exc:
                log.warning("[EXEC] brain call failed: %s", exc)
                notes.append(f"brain error: {type(exc).__name__}: {exc}")
                tick = self._build_tick(
                    started_at,
                    goal.id,
                    None,
                    None,
                    False,
                    started_perf,
                    notes,
                    skipped="brain_error",
                )
                return self._record(tick)

            dispatched = None
            verified = False
            try:
                dispatched, verified = await self._apply(decision, goal, notes)
            except Exception as exc:
                log.exception("[EXEC] applying decision raised")
                notes.append(f"apply error: {type(exc).__name__}: {exc}")

            tick = self._build_tick(
                started_at,
                goal.id,
                decision,
                dispatched,
                verified,
                started_perf,
                notes,
            )
            return self._record(tick)

    def metrics(self) -> dict[str, Any]:
        last = self._tick_history[-1] if self._tick_history else None
        return {
            "enabled": self.config.enabled,
            "running": self._task is not None and not self._task.done(),
            "tick_count": self._tick_count,
            "tick_seconds": self.config.tick_seconds,
            "user_active_until": self._user_active_until,
            "last_tick": last.as_dict() if last else None,
        }

    def recent_ticks(self, *, limit: int = 5) -> list[ExecutiveTick]:
        return list(self._tick_history[-limit:])

    # ── change-trigger callbacks ─────────────────────────────────────

    def mark_user_active(self) -> None:
        """The brain calls this when it serves a user-facing turn."""
        self._user_active_until = time.monotonic() + float(
            self.config.user_active_window_s
        )

    def on_memory_tree_leaf_added(
        self,
        leaf_path: Path,
        *,
        domain: str = "general",
    ) -> Optional[Goal]:
        try:
            return self.goals.add(
                kind=GoalKind.SHORT_TERM,
                title=f"review new memory leaf: {Path(leaf_path).name}",
                description=f"domain={domain}\nleaf={leaf_path}",
                priority=2,
                next_check_at=datetime.now(timezone.utc) + timedelta(seconds=30),
                evidence_links=[str(leaf_path)],
            )
        except Exception as exc:  # pragma: no cover — defensive
            log.warning("[EXEC] on_memory_tree_leaf_added failed: %s", exc)
            return None

    def on_skill_failure(
        self,
        skill: str,
        failure_tag: str,
        *,
        summary: str = "",
    ) -> Optional[Goal]:
        try:
            return self.goals.add(
                kind=GoalKind.SHORT_TERM,
                title=f"diagnose {skill} {failure_tag}",
                description=summary,
                priority=4,
                next_check_at=datetime.now(timezone.utc) + timedelta(seconds=30),
            )
        except Exception as exc:  # pragma: no cover — defensive
            log.warning("[EXEC] on_skill_failure failed: %s", exc)
            return None

    def on_integration_delta(
        self,
        source: str,
        summary: str,
        *,
        priority: int = 3,
    ) -> Optional[Goal]:
        try:
            return self.goals.add(
                kind=GoalKind.SHORT_TERM,
                title=f"react to {source} update",
                description=summary,
                priority=priority,
                next_check_at=datetime.now(timezone.utc) + timedelta(seconds=30),
            )
        except Exception as exc:  # pragma: no cover — defensive
            log.warning("[EXEC] on_integration_delta failed: %s", exc)
            return None

    # ── internals ────────────────────────────────────────────────────

    def _maybe_skip_reason(self) -> Optional[str]:
        if not self.config.enabled:
            return "disabled"
        if self._user_active_until > time.monotonic():
            return "user_active"
        try:
            if self._scheduler_busy():
                return "queue_full"
        except Exception as exc:  # pragma: no cover — defensive
            log.debug("[EXEC] scheduler probe raised: %s", exc)
        return None

    async def _apply(
        self,
        decision: ExecutiveDecision,
        goal: Goal,
        notes: list[str],
    ) -> tuple[Optional[str], bool]:
        if decision.confidence < self.config.confidence_floor:
            notes.append(f"below confidence floor ({decision.confidence:.2f})")
            return None, False

        action = (decision.action or "").lower()
        if action == "wait":
            self.goals.mark_progress(goal.id, note="exec: wait")
            return None, False

        if action == "close_goal":
            target = decision.target_status or "done"
            try:
                self.goals.close(goal.id, status=GoalStatus(target))
                notes.append(f"closed as {target}")
                return None, True
            except (ValueError, Exception) as exc:
                notes.append(f"close failed: {exc}")
                return None, False

        if action == "split_goal":
            for title in decision.new_subgoals[:5]:
                self.goals.add(
                    kind=GoalKind.SHORT_TERM,
                    title=title.strip(),
                    parent_id=goal.id,
                    priority=max(1, goal.priority - 1),
                )
            notes.append(f"split into {len(decision.new_subgoals[:5])} subgoals")
            self.goals.mark_progress(goal.id, note="split")
            return None, True

        if action == "ask_operator" and decision.operator_question:
            if self._operator_notify is not None:
                try:
                    await self._operator_notify(decision.operator_question, goal)
                    notes.append("asked operator")
                    return None, True
                except Exception as exc:
                    notes.append(f"notify failed: {exc}")
                    return None, False
            else:
                notes.append("ask_operator decision but no notify channel wired")
                return None, False

        if action == "dispatch_skill" and decision.skill_name:
            if self._skill_invoke is None:
                notes.append("dispatch_skill decision but no executor wired")
                return None, False
            try:
                result = await self._skill_invoke(
                    decision.skill_name,
                    args=list(decision.skill_args),
                    channel="executive",
                    timeout=120,
                )
                verified = bool(getattr(result, "verified", False))
                self.goals.mark_progress(
                    goal.id,
                    note=f"dispatched {decision.skill_name} verified={verified}",
                )
                return decision.skill_name, verified
            except Exception as exc:
                notes.append(f"dispatch error: {exc}")
                return decision.skill_name, False

        notes.append(f"unhandled action: {action}")
        return None, False

    def _build_tick(
        self,
        started_at: datetime,
        goal_id: Optional[int],
        decision: Optional[ExecutiveDecision],
        dispatched: Optional[str],
        verified: bool,
        started_perf: float,
        notes: list[str],
        *,
        skipped: Optional[str] = None,
    ) -> ExecutiveTick:
        return ExecutiveTick(
            started_at=started_at,
            goal_id=goal_id,
            decision=decision,
            dispatched_skill=dispatched,
            verified=verified,
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            notes=notes,
            skipped_reason=skipped,
        )

    def _record(self, tick: ExecutiveTick) -> ExecutiveTick:
        self._tick_count += 1
        self._last_tick = tick
        self._tick_history.append(tick)
        if len(self._tick_history) > 32:
            self._tick_history = self._tick_history[-32:]

        try:
            from core.exec_history import record  # type: ignore

            record(
                kind=EXEC_HISTORY_KIND,
                ok=tick.skipped_reason is None and tick.verified,
                context=f"goal_id={tick.goal_id}",
                payload=tick.as_dict(),
            )
        except Exception as exc:  # pragma: no cover — defensive
            log.debug("[EXEC] exec_history record failed: %s", exc)

        return tick


# ────────────────────────────────────────────────────────────────────────
#  Default helpers
# ────────────────────────────────────────────────────────────────────────


def _default_scheduler_busy() -> bool:
    """Lazy check of the scheduler queue depth."""
    try:
        from core.scheduler import get_scheduler  # type: ignore
    except ImportError:
        return False
    try:
        s = get_scheduler()
        return s.queue_depth >= DEFAULT_QUEUE_THRESHOLD
    except Exception:
        return False


async def _default_decide(goal: Goal, executive: "Executive") -> ExecutiveDecision:
    """Real brain call wrapper. Tests pass a stub instead.

    Calls the scheduler at ``Priority.BATCH`` and parses the reply
    into an :class:`ExecutiveDecision`. Always returns *some* decision
    — falls back to ``wait`` on parse failure rather than raising.
    """

    try:
        from core.scheduler import Priority, ensure_scheduler_started, submit  # type: ignore
    except ImportError:
        log.warning("[EXEC] scheduler unavailable; defaulting to wait")
        return ExecutiveDecision(
            action="wait", confidence=0.0, rationale="scheduler unavailable"
        )

    prompt = _format_decision_prompt(goal)
    try:
        await ensure_scheduler_started()
        raw = await submit(
            prompt,
            priority=Priority.BATCH,
            max_tokens=400,
            temperature=0.2,
            timeout=20,
        )
    except Exception as exc:
        log.warning("[EXEC] scheduler.submit failed: %s", exc)
        return ExecutiveDecision(
            action="wait", confidence=0.0, rationale=f"scheduler error: {exc}"
        )

    return _parse_decision(raw)


def _format_decision_prompt(goal: Goal) -> str:
    return (
        "You are ARIA's Executive layer. Decide what to do for ONE goal in "
        "ONE tick. Reply with a single-line JSON object only.\n\n"
        f"Goal id: {goal.id}\n"
        f"Title: {goal.title}\n"
        f"Description: {goal.description or '(none)'}\n"
        f"Kind: {goal.kind}\n"
        f"Priority: {goal.priority}\n"
        f"Last progress: {goal.last_progress_at or '(never)'}\n\n"
        "Reply schema:\n"
        '{"action": "dispatch_skill"|"ask_operator"|"wait"|"close_goal"|"split_goal", '
        '"confidence": 0..1, '
        '"rationale": "...", '
        '"skill_name": "..." (only for dispatch_skill), '
        '"skill_args": [...] (only for dispatch_skill), '
        '"new_subgoals": [...] (only for split_goal), '
        '"operator_question": "..." (only for ask_operator), '
        '"target_status": "done"|"dropped"|"paused" (only for close_goal)}\n'
    )


def _parse_decision(raw: Any) -> ExecutiveDecision:
    text = ""
    if isinstance(raw, str):
        text = raw
    elif raw is None:
        text = ""
    else:
        text = getattr(raw, "content", str(raw))
    text = text.strip()
    if text.startswith("{"):
        candidate = text
    else:
        # Find first {...} block.
        import re

        match = re.search(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", text)
        candidate = match.group(0) if match else ""

    if not candidate:
        return ExecutiveDecision(
            action="wait",
            confidence=0.0,
            rationale="no JSON object in brain reply",
        )

    try:
        return ExecutiveDecision.model_validate_json(candidate)
    except (ValidationError, ValueError) as exc:
        log.debug("[EXEC] decision parse failed: %s", exc)
        return ExecutiveDecision(
            action="wait",
            confidence=0.0,
            rationale=f"unparseable decision: {type(exc).__name__}",
        )


# ────────────────────────────────────────────────────────────────────────
#  Singleton
# ────────────────────────────────────────────────────────────────────────


import threading as _threading  # local alias to avoid clashing with asyncio.Lock

_singleton_lock = _threading.Lock()
_executive: Optional[Executive] = None


def get_executive(**overrides: Any) -> Executive:
    """Process-wide ``Executive`` singleton."""
    global _executive
    with _singleton_lock:
        if _executive is None:
            _executive = Executive(**overrides)
        return _executive


def reset_executive() -> None:
    """Test helper — drop the singleton so a fresh one is built next call."""
    global _executive
    with _singleton_lock:
        _executive = None


__all__ = [
    "DEFAULT_TICK_SECONDS",
    "DEFAULT_QUEUE_THRESHOLD",
    "DEFAULT_USER_ACTIVE_WINDOW_S",
    "EXEC_HISTORY_KIND",
    "Executive",
    "ExecutiveConfig",
    "ExecutiveDecision",
    "ExecutiveTick",
    "get_executive",
    "reset_executive",
]
