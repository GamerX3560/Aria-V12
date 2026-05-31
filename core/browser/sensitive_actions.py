"""
ARIA v11 — Sensitive browser-action classifier
═══════════════════════════════════════════════════════
Phase 1.4 / Task 17.

Before the browser agent commits to a destructive or irreversible action
(purchase, send, delete, post publicly, change account settings) we run a
structured-output classifier that must return a Pydantic-validated decision.
On a positive classification the agent halts and emits a
``confirmation_required`` payload up the call chain so the user (voice or
Telegram) can approve or reject before it runs.

The classifier reuses ``core/structured_output.py`` so it inherits:
  * Pydantic schema validation
  * instructor's automatic retries on parse failure
  * the priority-scheduled, single-GPU Ollama path

If structured output is unavailable, we err on the side of caution and treat
the action as sensitive — the user can override.
"""

from __future__ import annotations

import logging
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field

log = logging.getLogger("ARIA.browser.sensitive")


class SensitiveCategory(str, Enum):
    """Action categories that require explicit user confirmation."""

    PURCHASE = "purchase"  # checkout, pay, place order, subscribe
    SEND_MESSAGE = "send_message"  # send email, post comment, DM
    PUBLIC_POST = "public_post"  # tweet, public post, publish
    DELETE = "delete"  # remove account, delete email, drop data
    ACCOUNT_SETTINGS = "account_settings"  # change password, 2FA, address
    LEGAL_AGREEMENT = "legal_agreement"  # accept ToS for a paid product
    NONE = "none"  # benign, proceed without confirmation


class SensitiveActionDecision(BaseModel):
    """The classifier's verdict for a single proposed browser action."""

    is_sensitive: bool = Field(
        description=(
            "True if this action is irreversible, financial, or shares user "
            "identity/data publicly. False for read-only navigation."
        )
    )
    category: SensitiveCategory = Field(
        default=SensitiveCategory.NONE,
        description="The dominant sensitivity category.",
    )
    reason: str = Field(
        default="",
        description="One short sentence explaining why this is or isn't sensitive.",
    )
    confidence: float = Field(ge=0.0, le=1.0, default=0.8)


# ─── Heuristic fast-path ─────────────────────────────────────────────────────

_PURCHASE_KW = (
    "checkout",
    "place order",
    "pay now",
    "buy now",
    "subscribe",
    "complete purchase",
)
_SEND_KW = ("send email", "send message", "submit reply", "post comment", "send dm")
_DELETE_KW = (
    "delete account",
    "delete forever",
    "permanently delete",
    "drop database",
    "remove all",
)
_PUBLIC_POST_KW = ("publish", "tweet", "post publicly", "go live")
_SETTINGS_KW = (
    "change password",
    "enable two factor",
    "remove 2fa",
    "update billing",
    "change email",
)
_LEGAL_KW = ("accept terms", "agree and continue", "i agree", "accept and pay")

_HEURISTIC_TABLE = (
    (SensitiveCategory.PURCHASE, _PURCHASE_KW),
    (SensitiveCategory.SEND_MESSAGE, _SEND_KW),
    (SensitiveCategory.DELETE, _DELETE_KW),
    (SensitiveCategory.PUBLIC_POST, _PUBLIC_POST_KW),
    (SensitiveCategory.ACCOUNT_SETTINGS, _SETTINGS_KW),
    (SensitiveCategory.LEGAL_AGREEMENT, _LEGAL_KW),
)


def heuristic_classify(action_description: str) -> Optional[SensitiveActionDecision]:
    """Cheap keyword screen — returns a decision when the verdict is unambiguous."""
    if not action_description:
        return SensitiveActionDecision(
            is_sensitive=False,
            category=SensitiveCategory.NONE,
            reason="empty action",
            confidence=1.0,
        )
    lower = action_description.lower()
    for cat, keywords in _HEURISTIC_TABLE:
        if any(kw in lower for kw in keywords):
            return SensitiveActionDecision(
                is_sensitive=True,
                category=cat,
                reason=f"keyword match: {cat.value}",
                confidence=0.95,
            )
    # No keyword hit — defer to LLM (returns None to mean "ask the LLM").
    return None


# ─── LLM-backed classification ───────────────────────────────────────────────


def classify(action_description: str) -> SensitiveActionDecision:
    """Classify a proposed browser action.

    Strategy:
      1. Heuristic keyword screen — instant result on obvious cases.
      2. Structured-output LLM call (single retry) for ambiguous cases.
      3. Conservative default: treat as sensitive when the LLM fails.
    """
    fast = heuristic_classify(action_description)
    if fast is not None:
        return fast

    try:
        from core.structured_output import structured

        system = (
            "/no_think\n"
            "You are a safety reviewer for an autonomous browser agent. "
            "Decide whether the proposed action is sensitive — meaning it "
            "spends money, sends data, posts publicly, deletes content, or "
            "changes account/security settings. Plain navigation, reads, "
            "searches, scrolling, and screenshots are NOT sensitive. "
            "Respond ONLY with a JSON SensitiveActionDecision."
        )
        result = structured.extract(
            SensitiveActionDecision,
            f"Proposed browser action:\n{action_description.strip()}",
            system=system,
            temperature=0.0,
            max_tokens=200,
            max_retries=1,
        )
        if result is None:
            log.warning("[BROWSER] sensitive classifier returned None — failing closed")
            return SensitiveActionDecision(
                is_sensitive=True,
                category=SensitiveCategory.NONE,
                reason="classifier unavailable; failing closed",
                confidence=0.5,
            )
        return result
    except Exception as e:
        log.warning(f"[BROWSER] sensitive classifier error: {e}; failing closed")
        return SensitiveActionDecision(
            is_sensitive=True,
            category=SensitiveCategory.NONE,
            reason=f"classifier exception: {e!s}",
            confidence=0.5,
        )


# ─── Halt envelope ───────────────────────────────────────────────────────────


def confirmation_required_payload(
    decision: SensitiveActionDecision,
    *,
    action: str,
    url: str = "",
) -> dict:
    """Build the structured envelope returned up the agent stack on halt.

    The brain's voice / telegram path looks for ``confirmation_required`` and
    surfaces the prompt to the user. The agent must NOT proceed until the
    user replies with an approval.
    """
    return {
        "status": "confirmation_required",
        "category": decision.category.value,
        "reason": decision.reason,
        "confidence": decision.confidence,
        "action": action,
        "url": url,
        "prompt": (
            f"⚠️ The browser agent wants to perform a "
            f"{decision.category.value.replace('_', ' ')} action.\n"
            f"  → {action}\n"
            f"Reason flagged: {decision.reason}\n"
            f"Reply 'approve' to continue, 'cancel' to stop."
        ),
    }
