"""Persona dispatch state — tiny module-level singleton.

When ``core/skill_executor.invoke`` runs a skill whose frontmatter has
``persona: True``, it writes a :class:`PersonaPayload` here. The next
turn's prompt assembly (`core/context_builder.build_prompt`) checks for
a non-expired payload and overrides the system prompt accordingly.

The TTL defaults to 1 turn — operator picks a topic, the persona takes
the mic for that turn, then relinquishes. Multi-turn personas
(e.g. ``reflect_with_me``) re-dispatch every turn explicitly.

Failure-closed everywhere: any unset / corrupt state results in
``current()`` returning ``None`` and the brain falling back to the
default system prompt. Anti-pattern: never raise from this module.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Optional

__all__ = [
    "PersonaPayload",
    "set_pending",
    "current",
    "consume",
    "clear",
]


@dataclass
class PersonaPayload:
    """A queued persona override for the next prompt assembly."""

    name: str
    system_prompt: str
    retrieval_slice: list[str] = field(default_factory=list)
    toolset: list[str] = field(default_factory=list)
    ttl_turns: int = 1


_LOCK = threading.RLock()
_pending: Optional[PersonaPayload] = None


def set_pending(payload: Optional[PersonaPayload]) -> None:
    """Queue a persona payload for the next prompt assembly.

    Pass ``None`` to clear. Callers should not mutate the payload after
    handing it over — make a fresh dataclass each dispatch.
    """

    global _pending
    with _LOCK:
        _pending = payload


def current() -> Optional[PersonaPayload]:
    """Read the currently queued payload without consuming it."""

    with _LOCK:
        return _pending


def consume() -> Optional[PersonaPayload]:
    """Read the queued payload and decrement TTL.

    Returns the payload to apply *for this turn*. When TTL reaches 0
    the payload is cleared. ``build_prompt`` calls this once per turn.
    """

    global _pending
    with _LOCK:
        if _pending is None:
            return None
        snapshot = PersonaPayload(
            name=_pending.name,
            system_prompt=_pending.system_prompt,
            retrieval_slice=list(_pending.retrieval_slice),
            toolset=list(_pending.toolset),
            ttl_turns=_pending.ttl_turns,
        )
        _pending.ttl_turns -= 1
        if _pending.ttl_turns <= 0:
            _pending = None
        return snapshot


def clear() -> None:
    """Force-clear the pending persona. For tests + emergency reset."""

    global _pending
    with _LOCK:
        _pending = None
