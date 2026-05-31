"""
ARIA v9 — Living User Model

The dynamic, self-learning representation of the user. This is NOT a config file.
This is a LIVING MODEL that observes, learns, and evolves every minute.

It knows:
  - Your daily patterns (when you wake, when you code, when you browse)
  - Your interests (what you search, what repos you star, what you read)
  - Your mood (typing speed, app usage, time of day patterns)
  - Your relationships (who you message, who you call, frequency)
  - Your accounts (all emails, GitHub, social — from identity.yaml)
  - Your devices (laptop state, phone state, connectivity)
  - Your habits (screen time, break frequency, coding velocity)

It predicts:
  - What you'll need next based on time + context
  - Who you might want to contact based on patterns
  - What tasks are coming based on your schedule
  - What mood you're in based on behavioral signals

Everything is stored locally in ~/aria/memory/user_model.json
Nothing is ever transmitted externally.
"""

import os
import json
import logging
import subprocess
from pathlib import Path
from datetime import datetime
from typing import List, Tuple
from collections import defaultdict

log = logging.getLogger("ARIA.user_model")

ARIA_DIR = Path.home() / "aria"
MODEL_PATH = ARIA_DIR / "memory" / "user_model.json"
ACTIVITY_LOG_PATH = ARIA_DIR / "memory" / "activity_log.json"
IDENTITY_PATH = ARIA_DIR / "identity.yaml"


class UserModel:
    """
    ARIA's understanding of its user — a living, learning model.

    This is the core of what makes ARIA human-like. Instead of waiting
    for commands, ARIA uses this model to ANTICIPATE needs.

    Usage:
        model = UserModel()
        model.observe()  # Captures current state

        prediction = model.predict_need()
        # → "User usually starts coding around now. Git has 3 uncommitted files."

        mood = model.estimate_mood()
        # → "focused" (based on: coding app active, no social media, late night)
    """

    def __init__(self):
        self._data = self._load()
        self._identity = self._load_identity()
        self._activity_buffer = []
        self._session_start = datetime.now().isoformat()

    # ─── Core Data Structure ─────────────────────────────────

    def _default_model(self) -> dict:
        return {
            "version": "9.0",
            "created": datetime.now().isoformat(),
            "last_updated": datetime.now().isoformat(),
            # Identity (seeded from identity.yaml, then enriched)
            "identity": {
                "name": "",
                "alias": "",
                "age": 0,
                "location": "",
                "timezone": "Asia/Kolkata",
                "languages": [],
                "bio": "",
            },
            # Learned daily patterns
            "patterns": {
                "wake_time": None,  # Learned: average first activity time
                "sleep_time": None,  # Learned: average last activity time
                "peak_coding_hours": [],  # Learned: hours with most code editor usage
                "peak_browsing_hours": [],
                "break_frequency": 0,  # Average minutes between breaks
                "avg_session_length": 0,  # Minutes per active session
            },
            # Interests (learned + seeded)
            "interests": {
                "topics": [],  # Learned from searches, repos, articles
                "github_starred": [],  # Repos user engages with
                "recent_searches": [],  # Last 50 search themes
                "learning_goals": [],  # Explicitly stated or inferred
                "content_consumed": [],  # Articles, videos, papers recently accessed
            },
            # Communication style (learned from conversations)
            "communication": {
                "style": "casual",  # casual / formal / technical
                "avg_message_length": 0,
                "uses_emoji": True,
                "preferred_language": "English",
                "typing_speed_wpm": 0,
            },
            # Mood tracking (inferred, not measured)
            "mood": {
                "current": "neutral",  # focused, stressed, relaxed, bored, creative
                "confidence": 0.0,  # 0-1 confidence in mood estimate
                "last_updated": None,
                "history": [],  # Last 20 mood snapshots
            },
            # Relationships
            "relationships": {},  # name → {platform, last_contact, frequency, importance}
            # Habits
            "habits": {
                "daily_screen_time_hours": 0,
                "coding_sessions_today": 0,
                "breaks_taken_today": 0,
                "apps_used_today": [],
                "websites_today": [],
                "last_break_time": None,
                "consecutive_coding_minutes": 0,
            },
            # Activity log (rolling 7-day summary)
            "activity_summary": {
                "today": {},
                "week": {},
            },
            # Predictions cache
            "predictions": {
                "next_likely_action": "",
                "suggested_tasks": [],
                "upcoming_events": [],
            },
            # Learning history
            "learning_log": [],  # What ARIA has learned about the user, timestamped
        }

    # ─── Observation Engine ──────────────────────────────────

    def observe(self) -> dict:
        """
        Capture the current state of the user's world.
        Called every heartbeat (30s) by the daemon.
        Returns a snapshot of what changed.
        """
        now = datetime.now()
        snapshot = {
            "timestamp": now.isoformat(),
            "hour": now.hour,
            "day": now.strftime("%A"),
        }

        # What app is in focus right now?
        active_window = self._get_active_window()
        snapshot["active_window"] = active_window

        # What category of activity?
        activity = self._classify_activity(active_window)
        snapshot["activity"] = activity

        # Track the activity
        self._track_activity(activity, now)

        # Update mood estimate
        self._update_mood(activity, now)

        # Update patterns
        self._update_patterns(now)

        # Check if user needs a break
        snapshot["needs_break"] = self._check_break_needed(now)

        # Save periodically (every 5 minutes)
        if len(self._activity_buffer) >= 10:
            self._flush_buffer()
            self.save()

        self._activity_buffer.append(snapshot)
        self._data["last_updated"] = now.isoformat()

        return snapshot

    def _get_active_window(self) -> dict:
        """Get the currently focused window using Hyprland IPC."""
        try:
            result = subprocess.run(
                ["hyprctl", "activewindow", "-j"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if result.returncode == 0 and result.stdout.strip():
                data = json.loads(result.stdout)
                return {
                    "class": data.get("class", ""),
                    "title": data.get("title", "")[:100],
                    "pid": data.get("pid", 0),
                }
        except Exception:
            pass
        return {"class": "", "title": "", "pid": 0}

    def _classify_activity(self, window: dict) -> str:
        """Classify the current activity from the active window."""
        wclass = (window.get("class") or "").lower()
        title = (window.get("title") or "").lower()

        # Coding
        if any(
            c in wclass
            for c in [
                "code",
                "vscodium",
                "neovim",
                "vim",
                "kitty",
                "alacritty",
                "wezterm",
            ]
        ):
            if any(
                t in title
                for t in [".py", ".js", ".ts", ".rs", ".go", ".java", ".cpp", "git"]
            ):
                return "coding"
            return "terminal"

        # Browsing
        if any(c in wclass for c in ["brave", "firefox", "chromium", "chrome"]):
            if any(
                t in title
                for t in ["github", "stackoverflow", "docs.", "api.", "documentation"]
            ):
                return "dev_browsing"
            if any(
                t in title
                for t in [
                    "youtube",
                    "twitch",
                    "netflix",
                    "reddit",
                    "twitter",
                    "instagram",
                ]
            ):
                return "entertainment"
            if any(t in title for t in ["gmail", "mail", "inbox"]):
                return "email"
            return "browsing"

        # Communication
        if any(c in wclass for c in ["telegram", "discord", "whatsapp", "signal"]):
            return "messaging"

        # Media
        if any(c in wclass for c in ["mpv", "vlc", "spotify"]):
            return "media"

        # File management
        if any(c in wclass for c in ["thunar", "nautilus", "dolphin"]):
            return "file_management"

        # Gaming
        if any(c in wclass for c in ["steam", "lutris"]):
            return "gaming"

        if not wclass:
            return "idle"

        return "other"

    def _track_activity(self, activity: str, now: datetime):
        """Track activity patterns over time."""
        hour = now.hour
        day = now.strftime("%Y-%m-%d")

        habits = self._data["habits"]

        # Reset daily counters at midnight
        today_key = day
        summary = self._data["activity_summary"]
        if summary.get("_current_day") != today_key:
            # New day — archive yesterday
            if summary.get("_current_day"):
                week = summary.get("week", {})
                week[summary["_current_day"]] = summary.get("today", {})
                # Keep only 7 days
                if len(week) > 7:
                    oldest = sorted(week.keys())[0]
                    del week[oldest]
                summary["week"] = week
            summary["today"] = {}
            summary["_current_day"] = today_key
            habits["coding_sessions_today"] = 0
            habits["breaks_taken_today"] = 0
            habits["apps_used_today"] = []
            habits["websites_today"] = []

        # Track hourly activity
        today = summary.setdefault("today", {})
        hour_key = str(hour)
        if hour_key not in today:
            today[hour_key] = {}
        hour_data = today[hour_key]
        hour_data[activity] = hour_data.get(activity, 0) + 1

        # Track app usage
        if activity == "coding":
            habits["consecutive_coding_minutes"] = (
                habits.get("consecutive_coding_minutes", 0) + 0.5
            )
        else:
            if habits.get("consecutive_coding_minutes", 0) > 5:
                habits["coding_sessions_today"] = (
                    habits.get("coding_sessions_today", 0) + 1
                )
            habits["consecutive_coding_minutes"] = 0

    def _update_mood(self, activity: str, now: datetime):
        """Estimate user mood from behavioral signals."""
        hour = now.hour

        mood = "neutral"
        confidence = 0.3

        # Late night coding → focused or stressed
        if activity == "coding" and (hour >= 22 or hour <= 3):
            mood = "focused"
            confidence = 0.7

        # Browsing entertainment → relaxed
        elif activity == "entertainment":
            mood = "relaxed"
            confidence = 0.6

        # Rapid app switching (from buffer) → stressed or distracted
        elif len(self._activity_buffer) >= 3:
            recent = [b.get("activity", "") for b in self._activity_buffer[-6:]]
            if len(set(recent)) >= 4:
                mood = "distracted"
                confidence = 0.5

        # Active messaging → social
        elif activity == "messaging":
            mood = "social"
            confidence = 0.5

        # Deep coding for a long stretch → in the zone
        elif (
            activity == "coding"
            and self._data["habits"].get("consecutive_coding_minutes", 0) > 30
        ):
            mood = "in_the_zone"
            confidence = 0.8

        # Just woke up (early activity after detected sleep)
        elif hour >= 6 and hour <= 9 and activity != "idle":
            mood = "starting_day"
            confidence = 0.4

        self._data["mood"]["current"] = mood
        self._data["mood"]["confidence"] = confidence
        self._data["mood"]["last_updated"] = now.isoformat()

        # Keep history (last 50)
        history = self._data["mood"].setdefault("history", [])
        history.append(
            {"mood": mood, "confidence": confidence, "time": now.strftime("%H:%M")}
        )
        if len(history) > 50:
            self._data["mood"]["history"] = history[-50:]

    def _update_patterns(self, now: datetime):
        """Learn daily patterns over time."""
        hour = now.hour
        patterns = self._data["patterns"]

        # Detect wake/sleep times
        if not patterns.get("wake_time") and hour >= 5 and hour <= 12:
            patterns["wake_time"] = f"{hour:02d}:00"

        # Track peak coding hours from this week's data
        week = self._data["activity_summary"].get("week", {})
        coding_hours = defaultdict(int)
        for day_data in week.values():
            if isinstance(day_data, dict):
                for h, activities in day_data.items():
                    if isinstance(activities, dict):
                        coding_hours[h] += activities.get("coding", 0)

        if coding_hours:
            top_hours = sorted(
                coding_hours.keys(), key=lambda h: coding_hours[h], reverse=True
            )[:4]
            patterns["peak_coding_hours"] = [int(h) for h in top_hours]

    def _check_break_needed(self, now: datetime) -> bool:
        """Check if user has been working too long without a break."""
        consecutive = self._data["habits"].get("consecutive_coding_minutes", 0)
        return consecutive > 90  # Suggest break after 90 min continuous coding

    # ─── Prediction Engine ───────────────────────────────────

    def predict_need(self) -> List[str]:
        """
        Predict what the user might need right now based on patterns.
        This is what makes ARIA proactive — acting before being asked.
        """
        now = datetime.now()
        hour = now.hour
        day = now.strftime("%A")
        predictions = []

        patterns = self._data["patterns"]
        habits = self._data["habits"]
        mood = self._data["mood"]["current"]

        # Break reminder
        if self._check_break_needed(now):
            mins = habits.get("consecutive_coding_minutes", 0)
            predictions.append(
                f"🧘 You've been coding for {mins:.0f} minutes straight. "
                f"Time for a break? I can suggest a stretch routine."
            )

        # Peak coding hour approaching
        peak_hours = patterns.get("peak_coding_hours", [])
        if hour + 1 in peak_hours and mood != "in_the_zone":
            predictions.append(
                "🔥 Your peak coding time starts in ~1 hour. "
                "Want me to clear notifications and set focus mode?"
            )

        # Morning routine
        if 6 <= hour <= 9 and mood == "starting_day":
            predictions.append(
                "☀️ Good morning! Here's your day: check college emails, "
                "review GitHub notifications, and continue pending tasks."
            )

        # Git check — look for uncommitted work
        try:
            result = subprocess.run(
                ["git", "-C", str(ARIA_DIR), "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if result.stdout.strip():
                lines = result.stdout.strip().split("\n")
                predictions.append(
                    f"📝 You have {len(lines)} uncommitted changes in aria/. "
                    f"Want me to commit and push?"
                )
        except Exception:
            pass

        # Social check — have we contacted key people recently?
        relationships = self._data.get("relationships", {})
        for name, info in relationships.items():
            last = info.get("last_contact")
            if last:
                try:
                    last_dt = datetime.fromisoformat(last)
                    days_ago = (now - last_dt).days
                    if days_ago > info.get("expected_frequency_days", 7):
                        predictions.append(
                            f"👋 You haven't contacted {name} in {days_ago} days. "
                            f"Want me to draft a message?"
                        )
                except Exception:
                    pass

        self._data["predictions"]["suggested_tasks"] = predictions[:5]
        return predictions

    def estimate_mood(self) -> Tuple[str, float]:
        """Return current estimated mood and confidence."""
        return (
            self._data["mood"].get("current", "neutral"),
            self._data["mood"].get("confidence", 0.0),
        )

    # ─── Context for LLM ────────────────────────────────────

    def get_context_for_llm(self) -> str:
        """
        Generate a compact context string about the user
        that gets injected into every LLM prompt.
        """
        mood, confidence = self.estimate_mood()
        habits = self._data["habits"]
        patterns = self._data["patterns"]
        identity = self._data.get("identity", {})

        parts = [
            "--- USER CONTEXT ---",
            f"Name: {identity.get('name', 'Unknown')} ({identity.get('alias', '')})",
            f"Mood: {mood} (confidence: {confidence:.0%})",
        ]

        if habits.get("consecutive_coding_minutes", 0) > 5:
            parts.append(
                f"Activity: Coding for {habits['consecutive_coding_minutes']:.0f}min"
            )

        if patterns.get("peak_coding_hours"):
            peaks = ", ".join(f"{h}:00" for h in patterns["peak_coding_hours"][:3])
            parts.append(f"Peak hours: {peaks}")

        interests = self._data.get("interests", {}).get("topics", [])
        if interests:
            parts.append(f"Interests: {', '.join(interests[:5])}")

        predictions = self._data.get("predictions", {}).get("suggested_tasks", [])
        if predictions:
            parts.append(f"Proactive: {predictions[0][:80]}")

        parts.append("--- END USER CONTEXT ---")
        return "\n".join(parts)

    # ─── Learning from Conversations ─────────────────────────

    def learn_from_message(self, message: str):
        """
        Extract learnable information from user messages.
        Called automatically by the agent loop.
        """
        msg_lower = message.lower()

        # Interest detection
        interest_signals = {
            "interested in": "topic_stated",
            "i like": "preference",
            "i want to learn": "learning_goal",
            "working on": "current_project",
            "building": "current_project",
        }

        for signal, category in interest_signals.items():
            if signal in msg_lower:
                idx = msg_lower.index(signal) + len(signal)
                topic = message[idx : idx + 50].strip().strip(".,!?")
                if topic and len(topic) > 2:
                    self._add_interest(topic, category)

        # Communication style learning
        comm = self._data["communication"]
        comm["avg_message_length"] = (
            comm.get("avg_message_length", 0) * 0.9 + len(message) * 0.1
        )
        comm["uses_emoji"] = any(ord(c) > 127 for c in message)

    def _add_interest(self, topic: str, category: str):
        """Add a learned interest."""
        interests = self._data["interests"]
        topics = interests.setdefault("topics", [])
        if topic not in topics:
            topics.append(topic)
            if len(topics) > 50:
                topics.pop(0)
            log.info(f"[UserModel] Learned interest: {topic} ({category})")
            self._data["learning_log"].append(
                {
                    "what": f"Interest: {topic}",
                    "source": category,
                    "when": datetime.now().isoformat(),
                }
            )

    def add_relationship(self, name: str, platform: str = "", frequency_days: int = 7):
        """Register a person ARIA should track."""
        self._data["relationships"][name] = {
            "platform": platform,
            "last_contact": None,
            "expected_frequency_days": frequency_days,
            "importance": "normal",
        }
        self.save()

    def record_contact(self, name: str):
        """Record that user contacted someone."""
        if name in self._data["relationships"]:
            self._data["relationships"][name]["last_contact"] = (
                datetime.now().isoformat()
            )

    # ─── Identity Seeding ────────────────────────────────────

    def _load_identity(self) -> dict:
        """Load static identity from identity.yaml."""
        try:
            import yaml

            with open(IDENTITY_PATH) as f:
                return yaml.safe_load(f) or {}
        except Exception:
            return {}

    def seed_from_identity(self):
        """Seed the model with static identity data from identity.yaml."""
        if not self._identity:
            return

        ident = self._data["identity"]
        ident["name"] = self._identity.get("name", ident.get("name", ""))
        ident["alias"] = self._identity.get("alias", ident.get("alias", ""))
        ident["age"] = self._identity.get("age", ident.get("age", 0))
        ident["location"] = self._identity.get("location", ident.get("location", ""))
        ident["languages"] = self._identity.get("languages", ident.get("languages", []))
        ident["bio"] = self._identity.get("bio", ident.get("bio", ""))

        # Seed interests from identity
        interest_topics = self._identity.get("interests", {}).get("tech", [])
        existing = set(self._data["interests"].get("topics", []))
        for t in interest_topics:
            if t not in existing:
                self._data["interests"]["topics"].append(t)

        # Seed communication style
        style = self._identity.get("content", {}).get("style", "")
        if style:
            self._data["communication"]["style"] = style

        log.info(f"[UserModel] Seeded identity: {ident['name']} ({ident['alias']})")
        self.save()

    # ─── Persistence ─────────────────────────────────────────

    def _load(self) -> dict:
        try:
            with open(MODEL_PATH) as f:
                data = json.load(f)
                # Ensure all required keys exist
                default = self._default_model()
                for key in default:
                    if key not in data:
                        data[key] = default[key]
                return data
        except (FileNotFoundError, json.JSONDecodeError):
            return self._default_model()

    def save(self):
        MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(MODEL_PATH) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._data, f, indent=2, default=str)
        os.replace(tmp, str(MODEL_PATH))

    def _flush_buffer(self):
        """Flush activity buffer to disk."""
        if not self._activity_buffer:
            return
        try:
            existing = []
            if ACTIVITY_LOG_PATH.exists():
                with open(ACTIVITY_LOG_PATH) as f:
                    existing = json.load(f)
            existing.extend(self._activity_buffer)
            # Keep last 2000 entries
            if len(existing) > 2000:
                existing = existing[-2000:]
            with open(ACTIVITY_LOG_PATH, "w") as f:
                json.dump(existing, f)
            self._activity_buffer.clear()
        except Exception as e:
            log.debug(f"Activity log flush error: {e}")

    def get_profile_summary(self) -> str:
        """Human-readable profile summary."""
        i = self._data["identity"]
        m = self._data["mood"]
        p = self._data["patterns"]
        h = self._data["habits"]
        interests = self._data["interests"].get("topics", [])

        lines = [
            f"👤 {i.get('name', '?')} ({i.get('alias', '?')}), {i.get('age', '?')}",
            f"📍 {i.get('location', '?')}",
            f"🧠 Mood: {m.get('current', '?')} ({m.get('confidence', 0):.0%} confident)",
            f"💡 Interests: {', '.join(interests[:8]) if interests else 'learning...'}",
        ]
        if p.get("peak_coding_hours"):
            lines.append(f"⏰ Peak coding: {p['peak_coding_hours']}")
        if h.get("consecutive_coding_minutes", 0) > 5:
            lines.append(
                f"⌨️ Coding: {h['consecutive_coding_minutes']:.0f} min this session"
            )

        rels = self._data.get("relationships", {})
        if rels:
            lines.append(f"👥 Tracking {len(rels)} relationships")

        learn_count = len(self._data.get("learning_log", []))
        lines.append(f"📚 Things learned about you: {learn_count}")

        return "\n".join(lines)
