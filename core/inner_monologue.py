"""
ARIA v12 — Inner monologue (proactive speech gate)
══════════════════════════════════════════════════════════════════════
Companion to ``core/executive.py``. Same low-cadence ``asyncio.Task``
shape but the monologue *only decides whether to speak*. It never
dispatches a skill — that's the Executive's job.

Workflow:

  1. Tick (default every 90s). Skip if user was active in last
     ``user_active_window_s`` and urgency != "now".
  2. Ask the brain at ``Priority.BATCH`` for an :class:`InnerThought`
     (Pydantic-validated structured output).
  3. Confidence gate at ``confidence_threshold`` (default 0.7).
  4. Daily quota check (default 8 spontaneous messages/day).
  5. If still "go", push via the channel adapter (Telegram by
     default).
  6. **Always** append the thought (sent or skipped) to
     ``~/aria/memory/inner_thoughts.jsonl`` so we can tune.

Failure-closed everywhere. The monologue and the Executive share a
single ``asyncio.Lock`` so only one BATCH-priority autonomy loop runs
at a time — important on a single-LLM-resident host.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

log = logging.getLogger("ARIA.inner_monologue")

DEFAULT_TICK_SECONDS = 90
DEFAULT_USER_ACTIVE_WINDOW_S = 300
DEFAULT_CONFIDENCE_THRESHOLD = 0.7
DEFAULT_MAX_PER_DAY = 8
DEFAULT_LOG_PATH = Path.home() / "aria" / "memory" / "inner_thoughts.jsonl"


# ────────────────────────────────────────────────────────────────────────
#  Schema
# ────────────────────────────────────────────────────────────────────────


Urgency = Literal["now", "next_idle", "later", "skip"]
Channel = Literal["voice", "telegram", "webui", "silent"]


class InnerThought(BaseModel):
    """One tick of the monologue. Mirrors the proactive-agents.dev shape."""

    model_config = ConfigDict(extra="ignore")

    has_thought: bool = False
    urgency: Urgency = "skip"
    channel: Channel = "silent"
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    body: Optional[str] = None
    reasoning: str = ""
    references: list[str] = Field(default_factory=list)


# ────────────────────────────────────────────────────────────────────────
#  Configuration
# ────────────────────────────────────────────────────────────────────────


@dataclass
class MonologueConfig:
    """Knobs from ``config.yaml`` ``monologue:``."""

    enabled: bool = True
    tick_seconds: int = DEFAULT_TICK_SECONDS
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD
    user_active_window_s: int = DEFAULT_USER_ACTIVE_WINDOW_S
    max_per_day: int = DEFAULT_MAX_PER_DAY
    default_channel: Channel = "telegram"
    log_path: Path = DEFAULT_LOG_PATH

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "MonologueConfig":
        if not data:
            return cls()
        log_path = data.get("log_path")
        return cls(
            enabled=bool(data.get("enabled", True)),
            tick_seconds=int(data.get("tick_seconds", DEFAULT_TICK_SECONDS)),
            confidence_threshold=float(
                data.get("confidence_threshold", DEFAULT_CONFIDENCE_THRESHOLD)
            ),
            user_active_window_s=int(
                data.get("user_active_window_s", DEFAULT_USER_ACTIVE_WINDOW_S)
            ),
            max_per_day=int(data.get("max_per_day", DEFAULT_MAX_PER_DAY)),
            default_channel=data.get("default_channel", "telegram"),
            log_path=Path(log_path).expanduser() if log_path else DEFAULT_LOG_PATH,
        )


# ────────────────────────────────────────────────────────────────────────
#  Push outcome (for tests + audit)
# ────────────────────────────────────────────────────────────────────────


@dataclass
class TickOutcome:
    started_at: datetime
    elapsed_ms: int
    thought: Optional[InnerThought]
    pushed: bool
    skipped_reason: Optional[str] = None
    channel: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        payload = {
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "elapsed_ms": self.elapsed_ms,
            "thought": self.thought.model_dump(mode="json") if self.thought else None,
            "pushed": self.pushed,
            "skipped_reason": self.skipped_reason,
            "channel": self.channel,
        }
        return payload


# ────────────────────────────────────────────────────────────────────────
#  InnerMonologue
# ────────────────────────────────────────────────────────────────────────


PushFn = Callable[[str, str], Awaitable[None]]
"""Signature: ``async def push(body: str, channel: str) -> None``."""


class InnerMonologue:
    """Low-cadence proactive-speech gate."""

    def __init__(
        self,
        *,
        config: Optional[MonologueConfig] = None,
        brain_call: Optional[Callable[..., Awaitable[InnerThought]]] = None,
        push_fn: Optional[PushFn] = None,
        autonomy_lock: Optional[asyncio.Lock] = None,
        recent_context_provider: Optional[Callable[[], Iterable[str]]] = None,
    ) -> None:
        self.config = config or MonologueConfig()
        self._brain_call = brain_call or _default_thought
        self._push_fn = push_fn
        self._autonomy_lock = autonomy_lock or asyncio.Lock()
        self._recent_context_provider = recent_context_provider

        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._user_active_until: float = 0.0
        self._daily_pushes: list[datetime] = []
        self._tick_count = 0
        self._last_thought: Optional[InnerThought] = None

    # ── lifecycle ────────────────────────────────────────────────────

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        if not self.config.enabled:
            log.info("[MONOLOGUE] disabled in config; not starting")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="aria-monologue")
        log.info("[MONOLOGUE] started; tick=%ds", self.config.tick_seconds)

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        log.info("[MONOLOGUE] stopped")

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("[MONOLOGUE] tick raised; continuing")
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.config.tick_seconds,
                )
            except asyncio.TimeoutError:
                continue

    # ── public API ───────────────────────────────────────────────────

    async def tick_once(self) -> TickOutcome:
        started_at = datetime.now(timezone.utc)
        started_perf = time.perf_counter()

        if not self.config.enabled:
            return self._record(
                TickOutcome(
                    started_at=started_at,
                    elapsed_ms=_elapsed_ms(started_perf),
                    thought=None,
                    pushed=False,
                    skipped_reason="disabled",
                )
            )

        if self._daily_quota_exceeded():
            return self._record(
                TickOutcome(
                    started_at=started_at,
                    elapsed_ms=_elapsed_ms(started_perf),
                    thought=None,
                    pushed=False,
                    skipped_reason="daily_quota_exceeded",
                )
            )

        async with self._autonomy_lock:
            try:
                recent = list(
                    self._recent_context_provider()
                    if self._recent_context_provider
                    else []
                )
                thought = await self._brain_call(recent, self.config)
            except asyncio.TimeoutError:
                return self._record(
                    TickOutcome(
                        started_at=started_at,
                        elapsed_ms=_elapsed_ms(started_perf),
                        thought=None,
                        pushed=False,
                        skipped_reason="brain_timeout",
                    )
                )
            except Exception as exc:
                log.warning("[MONOLOGUE] brain call failed: %s", exc)
                return self._record(
                    TickOutcome(
                        started_at=started_at,
                        elapsed_ms=_elapsed_ms(started_perf),
                        thought=None,
                        pushed=False,
                        skipped_reason=f"brain_error:{type(exc).__name__}",
                    )
                )

            self._last_thought = thought
            outcome = await self._gate_and_push(thought, started_at, started_perf)
            return self._record(outcome)

    def metrics(self) -> dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "running": self._task is not None and not self._task.done(),
            "tick_count": self._tick_count,
            "tick_seconds": self.config.tick_seconds,
            "daily_pushes": len(self._daily_pushes),
            "max_per_day": self.config.max_per_day,
            "last_thought": self._last_thought.model_dump(mode="json")
            if self._last_thought
            else None,
        }

    def mark_user_active(self) -> None:
        """Brain calls this when it serves a user-facing turn."""
        self._user_active_until = time.monotonic() + float(
            self.config.user_active_window_s
        )

    # ── internals ────────────────────────────────────────────────────

    async def _gate_and_push(
        self,
        thought: InnerThought,
        started_at: datetime,
        started_perf: float,
    ) -> TickOutcome:
        if not thought.has_thought:
            return TickOutcome(
                started_at=started_at,
                elapsed_ms=_elapsed_ms(started_perf),
                thought=thought,
                pushed=False,
                skipped_reason="has_thought=false",
            )

        if thought.confidence < self.config.confidence_threshold:
            return TickOutcome(
                started_at=started_at,
                elapsed_ms=_elapsed_ms(started_perf),
                thought=thought,
                pushed=False,
                skipped_reason=f"below_confidence({thought.confidence:.2f})",
            )

        if thought.channel == "silent" or thought.urgency == "skip":
            return TickOutcome(
                started_at=started_at,
                elapsed_ms=_elapsed_ms(started_perf),
                thought=thought,
                pushed=False,
                skipped_reason=f"channel={thought.channel}_urgency={thought.urgency}",
            )

        if self._user_active_until > time.monotonic() and thought.urgency != "now":
            return TickOutcome(
                started_at=started_at,
                elapsed_ms=_elapsed_ms(started_perf),
                thought=thought,
                pushed=False,
                skipped_reason="user_active",
            )

        body = thought.body or ""
        if not body.strip():
            return TickOutcome(
                started_at=started_at,
                elapsed_ms=_elapsed_ms(started_perf),
                thought=thought,
                pushed=False,
                skipped_reason="empty_body",
            )

        if self._push_fn is None:
            return TickOutcome(
                started_at=started_at,
                elapsed_ms=_elapsed_ms(started_perf),
                thought=thought,
                pushed=False,
                skipped_reason="no_push_channel",
                channel=thought.channel,
            )

        try:
            await self._push_fn(body, thought.channel)
        except Exception as exc:
            log.warning("[MONOLOGUE] push failed: %s", exc)
            return TickOutcome(
                started_at=started_at,
                elapsed_ms=_elapsed_ms(started_perf),
                thought=thought,
                pushed=False,
                skipped_reason=f"push_error:{type(exc).__name__}",
                channel=thought.channel,
            )

        self._daily_pushes.append(datetime.now(timezone.utc))
        return TickOutcome(
            started_at=started_at,
            elapsed_ms=_elapsed_ms(started_perf),
            thought=thought,
            pushed=True,
            channel=thought.channel,
        )

    def _daily_quota_exceeded(self) -> bool:
        cutoff = datetime.now(timezone.utc) - timedelta(days=1)
        self._daily_pushes = [t for t in self._daily_pushes if t > cutoff]
        return len(self._daily_pushes) >= self.config.max_per_day

    def _record(self, outcome: TickOutcome) -> TickOutcome:
        self._tick_count += 1
        try:
            log_path = Path(self.config.log_path).expanduser()
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(outcome.as_dict()) + "\n")
        except Exception as exc:  # pragma: no cover — defensive
            log.debug("[MONOLOGUE] could not append jsonl: %s", exc)
        return outcome


# ────────────────────────────────────────────────────────────────────────
#  Defaults + helpers
# ────────────────────────────────────────────────────────────────────────


def _elapsed_ms(started_perf: float) -> int:
    return int((time.perf_counter() - started_perf) * 1000)


_JSON_OBJECT_RE = re.compile(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", re.DOTALL)


def _parse_thought(raw: Any) -> InnerThought:
    text = ""
    if isinstance(raw, str):
        text = raw
    elif raw is None:
        text = ""
    else:
        text = getattr(raw, "content", str(raw))

    text = text.strip()
    candidate = text if text.startswith("{") else ""
    if not candidate:
        match = _JSON_OBJECT_RE.search(text)
        candidate = match.group(0) if match else ""
    if not candidate:
        return InnerThought()

    try:
        return InnerThought.model_validate_json(candidate)
    except (ValidationError, ValueError):
        return InnerThought()


async def _default_thought(
    recent_context: list[str],
    config: MonologueConfig,
) -> InnerThought:
    """Lazy-imports scheduler and asks the brain at BATCH priority."""

    try:
        from core.scheduler import Priority, ensure_scheduler_started, submit  # type: ignore
    except ImportError:
        return InnerThought()

    prompt = (
        "You are ARIA's inner monologue gate. Decide whether the agent has "
        "anything worth saying to the operator right now. Reply with a single "
        "JSON object only.\n\n"
        f"Recent context (last few messages):\n{chr(10).join(recent_context[-6:]) or '(none)'}\n\n"
        "Schema:\n"
        '{"has_thought": bool, '
        '"urgency": "now"|"next_idle"|"later"|"skip", '
        '"channel": "voice"|"telegram"|"webui"|"silent", '
        '"confidence": 0..1, '
        '"body": "short message text or null", '
        '"reasoning": "...", '
        '"references": [...] }\n\n'
        "Default to has_thought=false unless something materially useful would help the operator."
    )
    try:
        await ensure_scheduler_started()
        raw = await submit(
            prompt,
            priority=Priority.BATCH,
            max_tokens=300,
            temperature=0.2,
            timeout=15,
        )
    except Exception as exc:
        log.warning("[MONOLOGUE] scheduler.submit failed: %s", exc)
        return InnerThought()
    return _parse_thought(raw)


# ────────────────────────────────────────────────────────────────────────
#  Singleton
# ────────────────────────────────────────────────────────────────────────


import threading as _threading

_singleton_lock = _threading.Lock()
_monologue: Optional[InnerMonologue] = None


def get_monologue(**overrides: Any) -> InnerMonologue:
    global _monologue
    with _singleton_lock:
        if _monologue is None:
            _monologue = InnerMonologue(**overrides)
        return _monologue


def reset_monologue() -> None:
    """Test helper."""
    global _monologue
    with _singleton_lock:
        _monologue = None


__all__ = [
    "Channel",
    "InnerMonologue",
    "InnerThought",
    "MonologueConfig",
    "TickOutcome",
    "Urgency",
    "get_monologue",
    "reset_monologue",
]
