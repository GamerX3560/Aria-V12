"""
ARIA v9 — The Living Brain (Daemon)

The 24/7 autonomous intelligence loop. This is ARIA's heartbeat.
It runs as a systemd service, never stops, and continuously:

  1. OBSERVES  — what the user is doing, system state, time, context
  2. THINKS    — what does the user need? what can I do proactively?
  3. ACTS      — executes autonomous tasks without being asked
  4. LEARNS    — updates the user model with new observations

This is NOT a chat bot. This is a mind that lives alongside the user.

Architecture:
  ┌─────────────────────────────────────────┐
  │           ARIA LIVING BRAIN             │
  │                                         │
  │  ┌──────────┐  ┌────────────────────┐   │
  │  │ Heartbeat│→ │ Situation Engine    │   │
  │  │ (30s)    │  │ (what's happening) │   │
  │  └──────────┘  └────────────────────┘   │
  │       ↓                ↓                │
  │  ┌──────────┐  ┌────────────────────┐   │
  │  │ User     │← │ Prediction Engine  │   │
  │  │ Model    │  │ (what to do next)  │   │
  │  └──────────┘  └────────────────────┘   │
  │       ↓                ↓                │
  │  ┌──────────┐  ┌────────────────────┐   │
  │  │ Task     │→ │ Autonomous Actions │   │
  │  │ Queue    │  │ (execute silently) │   │
  │  └──────────┘  └────────────────────┘   │
  └─────────────────────────────────────────┘

Run as daemon:
  python3 -m core.daemon

Or as systemd service:
  systemctl --user start aria-brain
"""

import json
import time
import asyncio
import logging
import subprocess
import signal
from pathlib import Path
from datetime import datetime, timedelta
from typing import List, Optional, Callable
from dataclasses import dataclass

log = logging.getLogger("ARIA.brain")

ARIA_DIR = Path.home() / "aria"
BRAIN_STATE_PATH = ARIA_DIR / "memory" / "brain_state.json"
TASK_QUEUE_PATH = ARIA_DIR / "memory" / "task_queue.json"


@dataclass
class AutonomousTask:
    """A task ARIA decides to do on its own."""

    id: str
    description: str
    priority: int = 5  # 1 = urgent, 10 = low
    source: str = "brain"  # brain / user / schedule / prediction
    created: str = ""
    status: str = "pending"  # pending / running / done / failed
    result: str = ""
    trigger: str = ""  # What triggered this task

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "description": self.description,
            "priority": self.priority,
            "source": self.source,
            "created": self.created or datetime.now().isoformat(),
            "status": self.status,
            "result": self.result,
            "trigger": self.trigger,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AutonomousTask":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class SituationEngine:
    """
    Real-time understanding of what's happening RIGHT NOW.

    Combines:
    - Time awareness (date, hour, day of week)
    - System state (active apps, resource usage)
    - User state (mood, activity, habits from UserModel)
    - Device state (phone connected? battery?)
    - Network state (online? speed?)
    - Calendar/schedule awareness
    """

    def assess(self, user_model=None) -> dict:
        """Build a complete situation assessment."""
        now = datetime.now()
        hour = now.hour

        situation = {
            "timestamp": now.isoformat(),
            "time_of_day": self._time_of_day(hour),
            "day": now.strftime("%A"),
            "hour": hour,
            "is_weekend": now.weekday() >= 5,
            "is_late_night": hour >= 23 or hour <= 5,
            "is_work_hours": 9 <= hour <= 18,
        }

        # System state
        try:
            import psutil

            situation["cpu_percent"] = psutil.cpu_percent(interval=0.1)
            mem = psutil.virtual_memory()
            situation["ram_percent"] = mem.percent
            situation["ram_available_gb"] = round(mem.available / (1024**3), 1)
        except (ImportError, Exception):
            pass

        # Phone state
        situation["phone_connected"] = self._check_phone()

        # Network
        situation["online"] = self._check_network()

        # User state from model
        if user_model:
            mood, confidence = user_model.estimate_mood()
            situation["user_mood"] = mood
            situation["user_mood_confidence"] = confidence
            situation["user_activity"] = user_model._data.get("habits", {}).get(
                "consecutive_coding_minutes", 0
            )

        return situation

    @staticmethod
    def _time_of_day(hour: int) -> str:
        if 5 <= hour < 9:
            return "early_morning"
        if 9 <= hour < 12:
            return "morning"
        if 12 <= hour < 14:
            return "afternoon"
        if 14 <= hour < 17:
            return "late_afternoon"
        if 17 <= hour < 20:
            return "evening"
        if 20 <= hour < 23:
            return "night"
        return "late_night"

    @staticmethod
    def _check_phone() -> bool:
        try:
            result = subprocess.run(
                ["adb", "get-state"], capture_output=True, text=True, timeout=3
            )
            return "device" in result.stdout
        except Exception:
            return False

    @staticmethod
    def _check_network() -> bool:
        try:
            result = subprocess.run(
                ["ping", "-c", "1", "-W", "1", "1.1.1.1"],
                capture_output=True,
                timeout=3,
            )
            return result.returncode == 0
        except Exception:
            return False


class TaskQueue:
    """Priority queue for autonomous tasks."""

    def __init__(self):
        self._tasks: List[AutonomousTask] = []
        self._load()

    def add(
        self,
        description: str,
        priority: int = 5,
        source: str = "brain",
        trigger: str = "",
    ) -> AutonomousTask:
        """Add a new autonomous task."""
        task = AutonomousTask(
            id=f"task_{int(time.time())}_{len(self._tasks)}",
            description=description,
            priority=priority,
            source=source,
            created=datetime.now().isoformat(),
            trigger=trigger,
        )
        self._tasks.append(task)
        self._save()
        log.info(f"[TaskQueue] Added: {description[:60]} (priority: {priority})")
        return task

    def get_next(self) -> Optional[AutonomousTask]:
        """Get the highest priority pending task."""
        pending = [t for t in self._tasks if t.status == "pending"]
        if not pending:
            return None
        pending.sort(key=lambda t: t.priority)
        return pending[0]

    def complete(self, task_id: str, result: str = ""):
        """Mark a task as completed."""
        for t in self._tasks:
            if t.id == task_id:
                t.status = "done"
                t.result = result
                self._save()
                return

    def fail(self, task_id: str, error: str = ""):
        for t in self._tasks:
            if t.id == task_id:
                t.status = "failed"
                t.result = error
                self._save()
                return

    def get_pending_count(self) -> int:
        return sum(1 for t in self._tasks if t.status == "pending")

    def get_summary(self) -> str:
        pending = [t for t in self._tasks if t.status == "pending"]
        done = [t for t in self._tasks if t.status == "done"]
        failed = [t for t in self._tasks if t.status == "failed"]

        lines = [
            f"📋 Task Queue: {len(pending)} pending, {len(done)} done, {len(failed)} failed"
        ]
        for t in pending[:5]:
            lines.append(f"  ⏳ [{t.priority}] {t.description[:60]}")
        return "\n".join(lines)

    def cleanup(self, keep_days: int = 7):
        """Remove old completed/failed tasks."""
        cutoff = datetime.now() - timedelta(days=keep_days)
        self._tasks = [
            t
            for t in self._tasks
            if t.status == "pending"
            or (t.created and datetime.fromisoformat(t.created) > cutoff)
        ]
        self._save()

    def _save(self):
        try:
            TASK_QUEUE_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(TASK_QUEUE_PATH, "w") as f:
                json.dump([t.to_dict() for t in self._tasks], f, indent=2)
        except Exception as e:
            log.error(f"TaskQueue save error: {e}")

    def _load(self):
        try:
            if TASK_QUEUE_PATH.exists():
                with open(TASK_QUEUE_PATH) as f:
                    data = json.load(f)
                self._tasks = [AutonomousTask.from_dict(d) for d in data]
        except Exception:
            self._tasks = []


class LivingBrain:
    """
    The main autonomous intelligence daemon.

    This is ARIA's consciousness — it runs 24/7 and makes decisions
    about what to do without being told. It's the difference between
    a tool and a mind.

    Usage:
        brain = LivingBrain()
        await brain.start()  # Runs forever
    """

    def __init__(self, heartbeat_interval: int = 30, notify_callback: Callable = None):
        self.heartbeat_interval = heartbeat_interval
        self.notify = notify_callback  # async func(message) to notify user

        self.situation = SituationEngine()
        self.task_queue = TaskQueue()

        # Import user model
        try:
            from core.user_model import UserModel

            self.user_model = UserModel()
            self.user_model.seed_from_identity()
        except Exception as e:
            log.warning(f"UserModel init failed: {e}")
            self.user_model = None

        # Import proactive monitor
        try:
            from core.proactive_monitor import ProactiveMonitor

            self.system_monitor = ProactiveMonitor()
        except Exception as e:
            log.warning(f"ProactiveMonitor init failed: {e}")
            self.system_monitor = None

        self._running = False
        self._heartbeat_count = 0
        self._last_prediction_check = 0
        self._last_learning_session = 0
        self._state = self._load_state()

        # ─── Screen Perception ─────────────────────────────────
        try:
            from core.screen_perception import ScreenPerception

            self.screen_perception = ScreenPerception(
                interval_seconds=45,
                on_context_change=self._on_screen_change,
            )
        except Exception as e:
            log.warning(f"ScreenPerception init failed: {e}")
            self.screen_perception = None

        # ─── Voice Pipeline ────────────────────────────────────
        try:
            from core.voice_pipeline import VoicePipeline

            self.voice_pipeline = VoicePipeline(
                on_command=self._on_voice_command,
                on_raw_transcript=self._on_raw_transcript,
                model_size="base.en",
                wake_word_mode=True,
            )
        except Exception as e:
            log.warning(f"VoicePipeline init failed: {e}")
            self.voice_pipeline = None

        # ─── Semantic Memory ───────────────────────────────────
        try:
            from core.semantic_memory import semantic_mem

            self.semantic_mem = semantic_mem
            log.info(f"SemanticMemory: {semantic_mem.stats()}")
        except Exception as e:
            log.warning(f"SemanticMemory init failed: {e}")
            self.semantic_mem = None

    async def start(self):
        """Start the living brain loop. Runs until stopped."""
        self._running = True
        log.info("\U0001f9e0 ARIA Living Brain: ONLINE")
        print("\U0001f9e0 ARIA Living Brain: ONLINE")
        print(f"   Heartbeat: every {self.heartbeat_interval}s")
        print(
            f"   User: {self.user_model.get_profile_summary() if self.user_model else 'Not loaded'}"
        )
        print(f"   Tasks: {self.task_queue.get_summary()}")

        # Start perceptual systems
        if self.screen_perception:
            self.screen_perception.start()
            log.info("\U0001f441\ufe0f  Screen perception: ONLINE")
        if self.voice_pipeline:
            try:
                self.voice_pipeline.start()
                log.info("\U0001f3a4 Voice pipeline: ONLINE")
            except Exception as e:
                log.warning(f"Voice pipeline start failed: {e}")

        # Handle graceful shutdown
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self.stop)

        while self._running:
            try:
                await self._heartbeat()
            except Exception as e:
                log.error(f"[Brain] Heartbeat error: {e}")

            await asyncio.sleep(self.heartbeat_interval)

        log.info("\U0001f9e0 ARIA Living Brain: OFFLINE")

    def stop(self):
        """Gracefully stop the brain."""
        self._running = False
        if self.voice_pipeline:
            self.voice_pipeline.stop()
        if self.screen_perception:
            self.screen_perception.stop()
        if self.user_model:
            self.user_model.save()
        self._save_state()

    def _on_screen_change(self, context: dict):
        """Called when screen content changes significantly."""
        app = context.get("active_app", "")
        task = context.get("user_task", "")
        mood = context.get("mood_signal", "")
        log.debug(f"Screen: {app} | {task} | {mood}")

        # Feed into user model if available
        if self.user_model and app:
            try:
                self.user_model._activity_buffer.append(
                    {
                        "active_window": {"title": f"{app} — {task}"},
                        "timestamp": context.get("timestamp", 0),
                    }
                )
            except Exception:
                pass

    def _on_voice_command(self, command: str):
        """Called when wake word is detected and user speaks a command."""
        log.info(f"\U0001f3a4 Voice command: {command}")
        try:
            from core.ollama_client import ollama
            from core.dispatcher import dispatch

            # Route via LLM to decide which tool to use
            plan = ollama.chat_json(
                f"ARIA received voice command: '{command}'\n"
                f"Available tools: shell, vision, memory, notify, tts, system, file\n"
                f'Return JSON: {{"tool": "...", "params": {{...}}, "speak_back": "brief response text"}}',
                max_tokens=150,
                timeout=15,
            )
            if plan and isinstance(plan, dict):
                speak = plan.get("speak_back", "")
                if speak:
                    dispatch("tts", {"text": speak})
                tool = plan.get("tool")
                params = plan.get("params", {})
                if tool and tool != "tts":
                    dispatch(tool, params)
        except Exception as e:
            log.error(f"Voice command routing failed: {e}")

    def _on_raw_transcript(self, text: str):
        """Called with every raw transcript segment (for logging/HUD)."""
        # Write to self-talk log so dashboard can display it
        try:
            import json
            import time

            log_path = Path.home() / "aria" / "memory" / "voice_transcript.jsonl"
            with open(log_path, "a") as f:
                f.write(json.dumps({"text": text, "ts": time.time()}) + "\n")
        except Exception:
            pass

    async def _heartbeat(self):
        """
        One cycle of the living brain. Every 30 seconds:
        1. Observe the world
        2. Assess the situation
        3. Generate predictions
        4. Queue autonomous tasks
        5. Execute pending tasks
        """
        self._heartbeat_count += 1
        now = time.time()

        # ─── OBSERVE ─────────────────────────────────────
        observation = {}
        if self.user_model:
            observation = self.user_model.observe()

        # ─── ASSESS ──────────────────────────────────────
        situation = self.situation.assess(self.user_model)

        # ─── PREDICT & THINK (every 5 minutes / ~10 heartbeats) ──
        if now - self._last_prediction_check > 300:
            self._last_prediction_check = now
            await self._run_predictions(situation)

            # Fire off the heavy LLM reasoning in the background
            asyncio.create_task(self._think())

        # ─── PROACTIVE CHECKS (every 2 minutes) ─────────
        if self._heartbeat_count % 4 == 0 and self.system_monitor:
            try:
                await self.system_monitor.run_checks()
            except Exception:
                pass

        # ─── EXECUTE TASKS ───────────────────────────────
        if self._heartbeat_count % 2 == 0:  # Every other heartbeat
            await self._execute_next_task()

        # ─── SELF-LEARNING SESSION (every 6 hours) ──────
        if now - self._last_learning_session > 21600:
            self._last_learning_session = now
            await self._learning_session()

        # ─── PERIODIC SAVE (every 5 minutes) ────────────
        if self._heartbeat_count % 10 == 0:
            if self.user_model:
                self.user_model.save()
            self._save_state()

        # Log heartbeat (minimal)
        if self._heartbeat_count % 20 == 0:  # Every 10 minutes
            mood = self.user_model.estimate_mood() if self.user_model else ("?", 0)
            log.info(
                f"[Brain] ♥ #{self._heartbeat_count} | "
                f"Mood: {mood[0]} | "
                f"Tasks: {self.task_queue.get_pending_count()} | "
                f"Activity: {observation.get('activity', '?')}"
            )

    async def _run_predictions(self, situation: dict):
        """Generate proactive predictions and queue tasks."""
        if not self.user_model:
            return

        predictions = self.user_model.predict_need()

        for prediction in predictions:
            # Check if we already have a similar pending task
            existing = any(
                prediction[:30] in t.description
                for t in self.task_queue._tasks
                if t.status == "pending"
            )
            if not existing:
                self.task_queue.add(
                    description=prediction,
                    priority=5,
                    source="prediction",
                    trigger=f"situation: {situation.get('time_of_day', '?')}",
                )

        # Time-based proactive actions
        hour = situation.get("hour", 0)
        tod = situation.get("time_of_day", "")

        # Morning briefing (7-9 AM, once per day)
        if tod == "early_morning" and not self._state.get("morning_briefing_today"):
            self.task_queue.add(
                "Generate morning briefing: weather, emails, GitHub notifications, calendar",
                priority=2,
                source="schedule",
                trigger="morning routine",
            )
            self._state["morning_briefing_today"] = datetime.now().strftime("%Y-%m-%d")

        # Night summary (10-11 PM, once per day)
        if hour in (22, 23) and not self._state.get("night_summary_today"):
            self.task_queue.add(
                "Generate daily summary: what was accomplished, pending items, tomorrow's plan",
                priority=3,
                source="schedule",
                trigger="end of day",
            )
            self._state["night_summary_today"] = datetime.now().strftime("%Y-%m-%d")

        # Reset daily flags at midnight
        today = datetime.now().strftime("%Y-%m-%d")
        if (
            self._state.get("morning_briefing_today")
            and self._state["morning_briefing_today"] != today
        ):
            self._state["morning_briefing_today"] = None
            self._state["night_summary_today"] = None

    async def _execute_next_task(self):
        """Execute the highest priority pending task using the unified dispatcher."""
        task = self.task_queue.get_next()
        if not task:
            return

        log.info(f"[Brain] Executing task: {task.description[:80]}")
        task.status = "running"
        self.task_queue._save()

        # Use the LLM to decide how to execute the task
        from core.ollama_client import ollama
        from core.dispatcher import dispatch

        plan_prompt = (
            f"You are ARIA, an autonomous AI agent. Execute this task:\n"
            f"Task: {task.description}\n\n"
            f"Available tools: shell, vision, memory, notify, tts, system, file, git, email\n"
            f"Return ONLY JSON with ONE tool call to execute:\n"
            f'{{"tool": "<tool_name>", "params": {{...}}, "reason": "..."}}'
        )

        try:
            plan = ollama.chat_json(plan_prompt, max_tokens=200, timeout=20)
            if plan and isinstance(plan, dict):
                tool = plan.get("tool", "notify")
                params = plan.get("params", {})
                # Default: notify the user for safety unless it's a read-only tool
                safe_auto = tool in ("notify", "tts", "memory", "vision", "system")
                if safe_auto:
                    result = dispatch(tool, params)
                    self.task_queue.complete(task.id, result[:200])
                    # Log to semantic memory
                    try:
                        from core.semantic_memory import semantic_mem

                        semantic_mem.log_episode(task.description, result[:100], tool)
                    except Exception:
                        pass
                    return
        except Exception as e:
            log.debug(f"Task planning failed: {e}")

        # Fallback: notify user of the task
        if self.notify:
            try:
                await self.notify(f"🤖 ARIA: {task.description}")
                self.task_queue.complete(task.id, "Notified user")
            except Exception as e:
                self.task_queue.fail(task.id, str(e))
        else:
            log.info(f"[Brain] Queued (no channel): {task.description[:80]}")
            self.task_queue.complete(task.id, "logged")

    async def _think(self):
        """
        The core LLM reasoning loop with semantic memory context.
        Every ~15 minutes, asks: 'What should I proactively do for the user?'
        """
        if not self.user_model:
            return

        from core.ollama_client import ollama

        context = self.user_model.get_context_for_llm()
        sit = self.situation.assess(self.user_model)

        # Inject relevant memories into the Think prompt
        memory_context = ""
        try:
            from core.semantic_memory import semantic_mem

            recent_eps = semantic_mem.get_recent_episodes(5)
            if recent_eps:
                ep_lines = [
                    f"  - {e.get('action', '')} → {e.get('outcome', '')}"
                    for e in recent_eps
                ]
                memory_context = "Recent actions:\n" + "\n".join(ep_lines) + "\n"
        except Exception:
            pass

        active_window = "Unknown"
        if self.user_model._activity_buffer:
            active_window = (
                self.user_model._activity_buffer[-1]
                .get("active_window", {})
                .get("title", "Unknown")
            )

        prompt = (
            f"You are ARIA, a proactive AI daemon running silently in background.\n"
            f"{context}\n"
            f"{memory_context}"
            f"Current: {sit.get('time_of_day')} on {sit.get('day')}. "
            f"Active: {active_window}\n\n"
            f"Decide ONE highly specific proactive task you can do right now for the user. "
            f"Avoid repeating recent actions. If nothing is needed, return empty description.\n"
            f'Return ONLY JSON: {{"description": "...", "priority": 5, "trigger": "..."}}'
        )

        task_data = ollama.chat_json(prompt, max_tokens=150, timeout=25)
        if task_data and isinstance(task_data, dict):
            desc = task_data.get("description", "")
            if desc and len(desc) > 5 and desc.lower() not in ("none", "nothing", ""):
                self.task_queue.add(
                    description=desc,
                    priority=task_data.get("priority", 5),
                    source="llm_brain",
                    trigger=task_data.get("trigger", "autonomous_reasoning"),
                )

    async def _learning_session(self):
        """
        Periodic self-learning: update knowledge from internet sources
        based on user interests.
        """
        if not self.user_model:
            return

        interests = self.user_model._data.get("interests", {}).get("topics", [])
        if not interests:
            return

        log.info(f"[Brain] Starting learning session for {len(interests)} interests")

        # Queue learning tasks for top interests
        for topic in interests[:3]:
            self.task_queue.add(
                f"Research latest developments in: {topic}",
                priority=7,
                source="self_learning",
                trigger=f"interest: {topic}",
            )

    # ─── State Persistence ───────────────────────────────────

    def _load_state(self) -> dict:
        try:
            if BRAIN_STATE_PATH.exists():
                with open(BRAIN_STATE_PATH) as f:
                    return json.load(f)
        except Exception:
            pass
        return {
            "started": datetime.now().isoformat(),
            "total_heartbeats": 0,
            "morning_briefing_today": None,
            "night_summary_today": None,
        }

    def _save_state(self):
        self._state["total_heartbeats"] = (
            self._state.get("total_heartbeats", 0) + self._heartbeat_count
        )
        try:
            BRAIN_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(BRAIN_STATE_PATH, "w") as f:
                json.dump(self._state, f, indent=2, default=str)
        except Exception:
            pass

    def get_status(self) -> str:
        """Get brain status summary."""
        lines = [
            f"🧠 ARIA Brain: {'🟢 ONLINE' if self._running else '⚪ OFFLINE'}",
            f"   Heartbeats: {self._heartbeat_count}",
            f"   Tasks: {self.task_queue.get_pending_count()} pending",
        ]
        if self.user_model:
            mood, conf = self.user_model.estimate_mood()
            lines.append(f"   User mood: {mood} ({conf:.0%})")
        return "\n".join(lines)


# ─── Systemd Service Generator ──────────────────────────────


def generate_systemd_service():
    """Generate a systemd user service to run the brain 24/7."""
    service_content = f"""[Unit]
Description=ARIA Living Brain - Autonomous Intelligence Daemon
After=network-online.target ollama.service
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 -m core.daemon
WorkingDirectory={ARIA_DIR}
Restart=always
RestartSec=10
Environment=PYTHONPATH={ARIA_DIR}

[Install]
WantedBy=default.target
"""
    service_path = Path.home() / ".config" / "systemd" / "user" / "aria-brain.service"
    service_path.parent.mkdir(parents=True, exist_ok=True)
    service_path.write_text(service_content)
    print(f"✅ Service file written: {service_path}")
    print("   Enable: systemctl --user enable aria-brain")
    print("   Start:  systemctl --user start aria-brain")
    print("   Status: systemctl --user status aria-brain")
    print("   Logs:   journalctl --user -u aria-brain -f")
    return str(service_path)


# ─── Entry Point ─────────────────────────────────────────────


async def main():
    """Direct execution entry point."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    brain = LivingBrain(heartbeat_interval=30)
    await brain.start()


if __name__ == "__main__":
    asyncio.run(main())
