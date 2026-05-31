#!/usr/bin/env python3
"""
ARIA Smart Heartbeat v2
=======================
Proactive intelligence engine that monitors and delivers:
  - Morning briefing (11am daily)
  - Email digest (every 2 hours, if new important mail)
  - Reminders (checks every 60s, fires ≤5 min before due)
  - Interesting content (AI/Linux news, once/day)
  - System health (CPU/RAM/Disk alerts, when critical)

Output philosophy:
  - SHORT: 1-3 sentences max per update
  - SMART: only fires if content is actually worth interrupting for
  - NATURAL: ends with a random conversational closing line
"""

import json
import time
import threading
import logging
import subprocess
import os
import sys
import random
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("ARIA.heartbeat")

ARIA_DIR = Path.home() / "aria"
MEMORY_DIR = ARIA_DIR / "memory"
MEMORY_DIR.mkdir(parents=True, exist_ok=True)

REMINDERS_FILE = MEMORY_DIR / "reminders.json"
HB_STATE_FILE = MEMORY_DIR / "heartbeat_state.json"

# ─── Closing statements (Iron Man JARVIS style) ───────────────
CLOSINGS = [
    "Anything else you need?",
    "Would you like to know more?",
    "Let me know if you need anything.",
    "I'll keep monitoring in the background.",
    "Just say the word if you need me.",
    "That's all for now. I'm standing by.",
    "Is there anything else I can help with?",
    "I'll alert you if anything else comes up.",
    "All caught up. What would you like to do?",
]


def _speak(text: str):
    """Speak via the running voice listener TTS."""
    try:
        # Import the speak function from the running listener module
        sys.path.insert(0, str(ARIA_DIR))
        from voice.listener import speak

        speak(text)
    except Exception:
        # Fallback: direct piper call
        try:
            piper = "/opt/piper-tts/piper"
            models_dir = ARIA_DIR / "voice" / "models"
            model = next(
                (
                    str(models_dir / m)
                    for m in ["en_US-amy-medium.onnx", "en_US-lessac-medium.onnx"]
                    if (models_dir / m).exists()
                ),
                None,
            )
            if model:
                import tempfile

                wav = tempfile.mktemp(suffix=".wav")
                subprocess.run(
                    [piper, "--model", model, "--output_file", wav, "-q"],
                    input=text.encode(),
                    capture_output=True,
                    timeout=15,
                )
                subprocess.run(["paplay", wav], capture_output=True, timeout=30)
                os.unlink(wav)
        except Exception as e:
            log.error(f"Speak failed: {e}")


def _load_state() -> dict:
    if HB_STATE_FILE.exists():
        try:
            return json.loads(HB_STATE_FILE.read_text())
        except Exception:
            pass
    return {}


def _save_state(state: dict):
    HB_STATE_FILE.write_text(json.dumps(state, indent=2))


# ─── Reminders ────────────────────────────────────────────────


def load_reminders() -> list:
    if REMINDERS_FILE.exists():
        try:
            return json.loads(REMINDERS_FILE.read_text())
        except Exception:
            pass
    return []


def save_reminders(reminders: list):
    REMINDERS_FILE.write_text(json.dumps(reminders, indent=2))


def add_reminder(text: str, when: datetime) -> bool:
    """Add a reminder. Called by voice command parser."""
    reminders = load_reminders()
    reminders.append(
        {
            "text": text,
            "time": when.isoformat(),
            "done": False,
        }
    )
    save_reminders(reminders)
    return True


def check_reminders() -> list[str]:
    """Return reminders due within the next 5 minutes."""
    reminders = load_reminders()
    now = datetime.now()
    due = []
    changed = False
    for r in reminders:
        if r.get("done"):
            continue
        try:
            t = datetime.fromisoformat(r["time"])
            diff = (t - now).total_seconds()
            if -60 <= diff <= 300:  # between 1 min ago and 5 min from now
                due.append(r["text"])
                r["done"] = True
                changed = True
        except Exception:
            pass
    if changed:
        save_reminders(reminders)
    return due


# ─── Email digest ─────────────────────────────────────────────


def check_emails(max_count: int = 5) -> str | None:
    """Run email agent and return a brief digest, or None if nothing important."""
    email_agent = ARIA_DIR / "skills" / "email_agent.py"
    if not email_agent.exists():
        return None
    try:
        r = subprocess.run(
            [
                sys.executable,
                str(email_agent),
                "--list-recent",
                "--count",
                str(max_count),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        output = r.stdout.strip()
        if not output or "Error" in output:
            return None
        lines = [l.strip() for l in output.splitlines() if l.strip()]
        if not lines:
            return None
        # Return only the count and first subject
        return output[:400]
    except Exception as e:
        log.debug(f"Email check: {e}")
        return None


# ─── System health ────────────────────────────────────────────


def check_system() -> str | None:
    """Return a warning string if CPU/RAM/Disk is critical. None otherwise."""
    try:
        import psutil

        cpu = psutil.cpu_percent(interval=1)
        ram = psutil.virtual_memory().percent
        disk = psutil.disk_usage("/").percent
        warnings = []
        if cpu > 90:
            warnings.append(f"CPU at {cpu:.0f}%")
        if ram > 88:
            warnings.append(f"RAM at {ram:.0f}%")
        if disk > 92:
            warnings.append(f"Disk at {disk:.0f}%")
        return ", ".join(warnings) if warnings else None
    except Exception:
        return None


# ─── Morning briefing ─────────────────────────────────────────


def morning_briefing(state: dict) -> bool:
    """Deliver morning briefing around 11am. Returns True if delivered."""
    now = datetime.now()
    # Deliver between 11:00 and 11:15
    if not (11 <= now.hour < 12 and now.minute < 15):
        return False
    last = state.get("last_morning_briefing", "")
    if last == now.strftime("%Y-%m-%d"):
        return False  # Already done today

    briefing_parts = [f"Good morning Mangesh. It's {now.strftime('%-I:%M %p')}."]

    # Email count
    emails = check_emails(3)
    if emails:
        lines = [l for l in emails.splitlines() if l.strip()]
        briefing_parts.append(f"You have {len(lines)} recent emails.")

    # Pending reminders
    reminders = [r for r in load_reminders() if not r.get("done")]
    if reminders:
        briefing_parts.append(f"{len(reminders)} reminders pending.")

    # System health
    sys_warn = check_system()
    if sys_warn:
        briefing_parts.append(f"System alert: {sys_warn}.")

    briefing_parts.append(random.choice(CLOSINGS))
    _speak(" ".join(briefing_parts))

    state["last_morning_briefing"] = now.strftime("%Y-%m-%d")
    return True


# ─── Main heartbeat loop ──────────────────────────────────────


class SmartHeartbeat:
    def __init__(self):
        self._state = _load_state()
        self._running = True
        self._thread = None
        self._last_email_check = 0
        self._last_news_check = 0

    def start(self):
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="heartbeat"
        )
        self._thread.start()
        log.info("❤️  SmartHeartbeat v2 started")

    def stop(self):
        self._running = False

    def _loop(self):
        while self._running:
            try:
                self._tick()
            except Exception as e:
                log.warning(f"Heartbeat tick error: {e}")
            time.sleep(60)  # Check every 60 seconds

    def _tick(self):
        state = self._state
        now_ts = time.time()

        # 1. Reminders (every tick = every 60s)
        due = check_reminders()
        for reminder_text in due:
            _speak(f"Reminder: {reminder_text}. {random.choice(CLOSINGS)}")
            log.info(f"[HEARTBEAT] Reminder fired: {reminder_text}")
            time.sleep(2)

        # 2. Morning briefing (once per day at 11am)
        if morning_briefing(state):
            log.info("[HEARTBEAT] Morning briefing delivered")
            _save_state(state)
            return

        # 3. Email digest (every 2 hours)
        if now_ts - self._last_email_check > 7200:
            self._last_email_check = now_ts
            last_seen = state.get("last_email_ids", [])
            emails = check_emails(5)
            if emails and emails != state.get("last_email_digest"):
                state["last_email_digest"] = emails
                lines = [l for l in emails.splitlines() if l.strip()]
                count = len(lines)
                if count > 0:
                    msg = f"You have {count} new emails. "
                    # Pick the most recent subject if available
                    if lines:
                        msg += f"Latest: {lines[0][:60]}. "
                    msg += random.choice(CLOSINGS)
                    _speak(msg)
                    log.info(f"[HEARTBEAT] Email digest: {count} emails")

        # 4. System health (every tick, only speak if critical)
        sys_warn = check_system()
        if sys_warn:
            last_warn = state.get("last_sys_warn", 0)
            if now_ts - last_warn > 1800:  # Max once per 30 min
                _speak(f"Heads up. {sys_warn}. You may want to check that.")
                state["last_sys_warn"] = now_ts
                log.info(f"[HEARTBEAT] Sys alert: {sys_warn}")

        _save_state(state)


# ─── Reminder parser helper (called from brain) ───────────────


def parse_and_add_reminder(text: str) -> str:
    """
    Parse 'remind me to X at/in Y' and add it.
    Returns confirmation string.
    """
    import re

    text = text.lower().strip()

    # "in X minutes/hours"
    m = re.search(r"in (\d+)\s*(min|minute|hour|hr)", text)
    if m:
        val = int(m.group(1))
        unit = m.group(2)
        delta = timedelta(minutes=val) if "min" in unit else timedelta(hours=val)
        when = datetime.now() + delta
        # Extract the task
        task = re.sub(r"remind me( to)?", "", text).strip()
        task = re.sub(r"in \d+ (min|minute|hour|hr)s?", "", task).strip()
        add_reminder(task or text, when)
        return f"Reminder set for {when.strftime('%-I:%M %p')}."

    # "at HH:MM" or "at X pm"
    m = re.search(r"at (\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        period = m.group(3)
        if period == "pm" and hour < 12:
            hour += 12
        elif period == "am" and hour == 12:
            hour = 0
        now = datetime.now()
        when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if when < now:
            when += timedelta(days=1)
        task = re.sub(r"remind me( to)?", "", text).strip()
        task = re.sub(r"at \d{1,2}(:\d{2})?\s*(am|pm)?", "", task).strip()
        add_reminder(task or text, when)
        return f"Reminder set for {when.strftime('%-I:%M %p')}."

    return (
        "I couldn't parse the time. Try: 'remind me to X in 30 minutes' or 'at 5 pm'."
    )


# ─── Singleton ────────────────────────────────────────────────

_heartbeat: SmartHeartbeat | None = None


def get_heartbeat() -> SmartHeartbeat:
    global _heartbeat
    if _heartbeat is None:
        _heartbeat = SmartHeartbeat()
    return _heartbeat


if __name__ == "__main__":
    # Run standalone for testing
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    hb = SmartHeartbeat()
    hb.start()
    print("SmartHeartbeat running. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        hb.stop()
