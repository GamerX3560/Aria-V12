"""
ARIA v10 — Dynamic Safety Tier Engine
═══════════════════════════════════════════════════════
AI-determined action safety classification. No hardcoded rules.

For each action, the LLM evaluates risk and decides:
  - AUTO:        Execute silently (monitoring, reading, calculations)
  - NOTIFY_AUTO: Execute and inform user (commits, drafts, settings)
  - ASK:         Ask permission first (send email, delete, install, call)

The engine LEARNS from user behavior:
  - User approves "auto-commit" 5 times → tier drops from ASK to NOTIFY_AUTO
  - User rejects "send email" → tier stays at ASK

Nothing is hardcoded. The LLM uses its own judgment + learned patterns.
"""

import json
import time
import logging
from pathlib import Path
from typing import Dict, Optional
from enum import Enum

log = logging.getLogger("ARIA.tiers")

ARIA_DIR = Path.home() / "aria"
TIER_HISTORY_PATH = ARIA_DIR / "memory" / "tier_history.json"


class ActionTier(Enum):
    AUTO = "auto"  # Execute silently
    NOTIFY_AUTO = "notify_auto"  # Execute + notify user
    ASK = "ask"  # Ask user first

    @classmethod
    def from_str(cls, s: str) -> "ActionTier":
        s = s.lower().replace("-", "_").strip()
        for tier in cls:
            if tier.value == s:
                return tier
        return cls.NOTIFY_AUTO  # Safe default


class TierDecision:
    """Represents a tier decision with reasoning."""

    def __init__(
        self,
        tier: ActionTier,
        reason: str = "",
        confidence: float = 0.8,
        source: str = "llm",
    ):
        self.tier = tier
        self.reason = reason
        self.confidence = confidence
        self.source = source  # "llm", "learned", "override"

    def __repr__(self):
        return f"TierDecision({self.tier.value}, conf={self.confidence:.0%}, src={self.source})"


class DynamicTierEngine:
    """
    AI-determined safety classification that learns from user behavior.

    Usage:
        engine = DynamicTierEngine()
        decision = engine.classify_tier(
            action="send_email",
            description="Send assignment to professor",
            context={"recipient": "professor@adypu.edu.in"}
        )

        if decision.tier == ActionTier.ASK:
            # Ask user
            user_approved = await ask_user(...)
            engine.record_decision("send_email", user_approved)
    """

    def __init__(self):
        self._history = self._load_history()
        self._approval_patterns: Dict[str, Dict] = self._history.get("patterns", {})
        self._total_decisions = self._history.get("total_decisions", 0)

    def classify_tier(
        self,
        action: str,
        description: str = "",
        context: dict = None,
        intent: dict = None,
    ) -> TierDecision:
        """
        Determine the safety tier for an action.

        Priority:
        1. Check learned patterns (if user has approved similar actions before)
        2. Use intent engine's suggestion (if available)
        3. Apply general heuristics based on action category
        """
        self._total_decisions += 1

        # 1. Check learned patterns first
        learned = self._check_learned_pattern(action)
        if learned:
            return learned

        # 2. Use intent engine's tier suggestion if available
        if intent and "tier" in intent:
            suggested_tier = ActionTier.from_str(intent["tier"])
            return TierDecision(
                tier=suggested_tier,
                reason=intent.get("reasoning", "LLM classification"),
                confidence=0.8,
                source="llm",
            )

        # 3. General category-based defaults (these are NOT hardcoded keywords,
        #    they're broad categories that the Intent Engine already classified)
        return self._category_default(action, description)

    def _check_learned_pattern(self, action: str) -> Optional[TierDecision]:
        """
        Check if we've learned the user's preference for this action type.

        Logic:
        - If user approved action 5+ times → NOTIFY_AUTO (or AUTO if 10+)
        - If user rejected action 3+ times → stays at ASK
        - Otherwise → no learned pattern, fall through
        """
        pattern = self._approval_patterns.get(action)
        if not pattern:
            return None

        approvals = pattern.get("approved", 0)
        rejections = pattern.get("rejected", 0)
        total = approvals + rejections

        if total < 3:
            return None  # Not enough data

        approval_rate = approvals / total if total > 0 else 0

        if approvals >= 10 and approval_rate > 0.9:
            return TierDecision(
                tier=ActionTier.AUTO,
                reason=f"Learned: user approved {approvals}/{total} times",
                confidence=approval_rate,
                source="learned",
            )
        elif approvals >= 5 and approval_rate > 0.7:
            return TierDecision(
                tier=ActionTier.NOTIFY_AUTO,
                reason=f"Learned: user approved {approvals}/{total} times",
                confidence=approval_rate,
                source="learned",
            )
        elif rejections >= 3 and approval_rate < 0.3:
            return TierDecision(
                tier=ActionTier.ASK,
                reason=f"Learned: user rejected {rejections}/{total} times",
                confidence=1.0 - approval_rate,
                source="learned",
            )

        return None

    def _category_default(self, action: str, description: str) -> TierDecision:
        """
        Default tier based on broad action category.
        These are safety-first defaults — the learning system
        will adjust them over time based on user behavior.
        """
        # Read-only actions → AUTO
        read_categories = {
            "information",
            "monitoring",
            "conversation",
            "system_control_query",
            "time_check",
        }

        # Low-risk write actions → NOTIFY_AUTO
        notify_categories = {
            "code",
            "file_ops_local",
            "voice_config",
            "self_management",
            "reminder",
            "system_control",
        }

        # High-risk actions → ASK
        ask_categories = {
            "communication_send",
            "file_ops_delete",
            "system_control_destructive",
            "social_media_post",
            "life_management_external",
        }

        action_lower = action.lower()

        if action_lower in read_categories:
            return TierDecision(ActionTier.AUTO, "Read-only action", 0.9, "default")
        elif action_lower in ask_categories:
            return TierDecision(
                ActionTier.ASK, "Potentially destructive", 0.7, "default"
            )
        elif action_lower in notify_categories:
            return TierDecision(
                ActionTier.NOTIFY_AUTO, "Low-risk modification", 0.8, "default"
            )

        # Default: notify + auto (safe middle ground)
        return TierDecision(
            ActionTier.NOTIFY_AUTO, "Unclassified action", 0.5, "default"
        )

    def record_decision(self, action: str, approved: bool):
        """
        Record a user's approval/rejection of an action.
        This trains the tier engine over time.
        """
        if action not in self._approval_patterns:
            self._approval_patterns[action] = {
                "approved": 0,
                "rejected": 0,
                "first_seen": time.time(),
                "last_seen": time.time(),
            }

        pattern = self._approval_patterns[action]
        if approved:
            pattern["approved"] = pattern.get("approved", 0) + 1
        else:
            pattern["rejected"] = pattern.get("rejected", 0) + 1
        pattern["last_seen"] = time.time()

        self._save_history()

        log.info(
            f"[Tier] Recorded {'✅' if approved else '❌'} for '{action}' "
            f"(total: {pattern['approved']}✅ / {pattern['rejected']}❌)"
        )

    def get_stats(self) -> str:
        patterns = len(self._approval_patterns)
        learned = sum(
            1
            for p in self._approval_patterns.values()
            if p.get("approved", 0) + p.get("rejected", 0) >= 5
        )
        return (
            f"⚖️ Tier Engine Stats:\n"
            f"  Total decisions: {self._total_decisions}\n"
            f"  Action patterns: {patterns}\n"
            f"  Learned preferences: {learned}"
        )

    def _load_history(self) -> dict:
        try:
            if TIER_HISTORY_PATH.exists():
                return json.loads(TIER_HISTORY_PATH.read_text())
        except Exception:
            pass
        return {"patterns": {}, "total_decisions": 0}

    def _save_history(self):
        try:
            TIER_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "patterns": self._approval_patterns,
                "total_decisions": self._total_decisions,
                "last_saved": time.time(),
            }
            TIER_HISTORY_PATH.write_text(json.dumps(data, indent=2))
        except Exception as e:
            log.error(f"[Tier] Save failed: {e}")


# ─── Singleton ───────────────────────────────────────────────────────────────

_engine = None


def get_tier_engine() -> DynamicTierEngine:
    global _engine
    if _engine is None:
        _engine = DynamicTierEngine()
    return _engine
