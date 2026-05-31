"""
ARIA v10 — Sentient Loop
═══════════════════════════════════════════════════════
The unified 24/7 autonomous intelligence daemon.

Replaces the scattered daemon.py + heartbeat.py + proactive_monitor.py
with ONE coherent consciousness loop.

Every 30 seconds:
  1. PERCEIVE  — gather all sensor data (screen, email, git, system, phone)
  2. THINK     — self-talk: "what should I do right now?"
  3. CLASSIFY  — dynamic tier assignment for each potential action
  4. ACT       — execute auto-tier tasks, notify for notify-tier, ask for ask-tier
  5. LEARN     — update user model with outcomes

Key differences from old daemon.py:
  - Actually EXECUTES tasks (old one just notified)
  - Dynamic safety tiers (AI-determined, not hardcoded)
  - Self-talk integration (internal monologue reasoning)
  - Unified perception (not fragmented across 3 monitors)
  - Dashboard WebSocket broadcasting

Run as daemon:
  python3 -m core.sentient_loop

Or as systemd service:
  systemctl --user start aria-sentient
"""

import json
import time
import asyncio
import logging
import subprocess
import signal
from pathlib import Path
from datetime import datetime
from typing import Callable

log = logging.getLogger("ARIA.sentient")

ARIA_DIR = Path.home() / "aria"
LOOP_STATE_PATH = ARIA_DIR / "memory" / "sentient_state.json"


class SentientLoop:
    """
    ARIA's unified consciousness — runs 24/7, perceives, thinks, acts.

    This is NOT a chatbot. This is a mind that lives alongside the user.

    Usage:
        loop = SentientLoop(notify_callback=send_telegram_message)
        await loop.start()  # Runs forever
    """

    def __init__(self, notify_callback: Callable = None, ask_callback: Callable = None):
        """
        Args:
            notify_callback: async func(message: str) to notify user (Telegram/voice)
            ask_callback: async func(question: str) -> bool for user approval
        """
        self._notify = notify_callback
        self._ask = ask_callback
        self._running = False
        self._heartbeat_count = 0
        self._state = self._load_state()
        self._config = self._load_config()

        # Core modules (lazy-loaded to handle import errors gracefully)
        self._self_talk = None
        self._intent_engine = None
        self._tier_engine = None
        self._google_hub = None
        self._user_model = None
        self._task_queue = None

        # Dashboard WebSocket connections
        self._ws_clients: list = []

        # Intervals from config
        self._heartbeat_interval = self._config.get("heartbeat_interval", 30)
        self._self_talk_interval = self._config.get("self_talk_interval", 300)
        self._email_check_interval = self._config.get("google_poll_interval", 60)
        self._prediction_interval = self._config.get("prediction_interval", 300)

        # Timing trackers
        self._last_self_talk = 0
        self._last_email_check = 0
        self._last_prediction = 0
        self._last_save = 0

    def _load_config(self) -> dict:
        try:
            import yaml

            with open(ARIA_DIR / "config.yaml") as f:
                return yaml.safe_load(f) or {}
        except Exception:
            return {}

    def _init_modules(self):
        """Lazy-load all modules. Graceful degradation if any fail."""
        # Self-Talk Engine
        try:
            from core.self_talk import SelfTalkEngine

            self._self_talk = SelfTalkEngine()
            log.info("[Sentient] ✅ Self-Talk Engine loaded")
        except Exception as e:
            log.warning(f"[Sentient] Self-Talk init failed: {e}")

        # Intent Engine
        try:
            from core.intent_engine import IntentEngine

            self._intent_engine = IntentEngine()
            log.info("[Sentient] ✅ Intent Engine loaded")
        except Exception as e:
            log.warning(f"[Sentient] Intent Engine init failed: {e}")

        # Tier Engine
        try:
            from core.tier_engine import DynamicTierEngine

            self._tier_engine = DynamicTierEngine()
            log.info("[Sentient] ✅ Tier Engine loaded")
        except Exception as e:
            log.warning(f"[Sentient] Tier Engine init failed: {e}")

        # Google Hub
        try:
            from core.google_hub import GoogleHub

            self._google_hub = GoogleHub()
            log.info(
                f"[Sentient] ✅ Google Hub loaded ({len(self._google_hub.get_available_accounts())} accounts)"
            )
        except Exception as e:
            log.warning(f"[Sentient] Google Hub init failed: {e}")

        # User Model
        try:
            from core.user_model import UserModel

            self._user_model = UserModel()
            self._user_model.seed_from_identity()
            log.info("[Sentient] ✅ User Model loaded")
        except Exception as e:
            log.warning(f"[Sentient] User Model init failed: {e}")

        # Task Queue (reuse from daemon.py)
        try:
            from core.daemon import TaskQueue

            self._task_queue = TaskQueue()
            log.info(
                f"[Sentient] ✅ Task Queue loaded ({self._task_queue.get_pending_count()} pending)"
            )
        except Exception as e:
            log.warning(f"[Sentient] Task Queue init failed: {e}")

    async def start(self):
        """Start the sentient loop. Runs until stopped."""
        self._running = True
        self._init_modules()

        log.info("=" * 50)
        log.info("🧠 ARIA Sentient Core: ONLINE")
        log.info(f"   Heartbeat: every {self._heartbeat_interval}s")
        log.info(f"   Self-Talk: every {self._self_talk_interval}s")
        log.info(f"   Email: every {self._email_check_interval}s")
        log.info("=" * 50)

        # Handle graceful shutdown
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop)
            except NotImplementedError:
                pass  # Windows doesn't support signals in asyncio

        while self._running:
            try:
                await self._heartbeat()
            except Exception as e:
                log.error(f"[Sentient] Heartbeat error: {e}")

            await asyncio.sleep(self._heartbeat_interval)

        log.info("🧠 ARIA Sentient Core: OFFLINE")

    def stop(self):
        """Gracefully stop the sentient loop."""
        self._running = False
        if self._user_model:
            self._user_model.save()
        self._save_state()

    async def _heartbeat(self):
        """
        One cycle of the sentient core.

        This is the heart of ARIA — every 30 seconds, it perceives,
        thinks, decides, and acts.
        """
        self._heartbeat_count += 1
        now = time.time()

        # ─── 1. PERCEIVE ─────────────────────────────────────────
        # Observe the world (lightweight, every heartbeat)
        if self._user_model:
            try:
                self._user_model.observe()
            except Exception:
                pass

        # ─── 2. EMAIL CHECK (every 60s) ──────────────────────────
        if now - self._last_email_check >= self._email_check_interval:
            self._last_email_check = now
            asyncio.create_task(self._check_emails())

        # ─── 3. SELF-TALK (every 5 min) ──────────────────────────
        if now - self._last_self_talk >= self._self_talk_interval:
            self._last_self_talk = now
            asyncio.create_task(self._run_self_talk())

        # ─── 4. EXECUTE TASKS (every other heartbeat) ────────────
        if self._heartbeat_count % 2 == 0:
            await self._execute_next_task()

        # ─── 5. BROADCAST STATE (for dashboard WebSocket) ────────
        if self._heartbeat_count % 3 == 0:
            await self._broadcast_state()

        # ─── 6. SAVE STATE (every 5 min) ─────────────────────────
        if now - self._last_save >= 300:
            self._last_save = now
            if self._user_model:
                self._user_model.save()
            self._save_state()

        # ─── Periodic log (every 10 min) ─────────────────────────
        if self._heartbeat_count % 20 == 0:
            mood = self._user_model.estimate_mood() if self._user_model else ("?", 0)
            pending = self._task_queue.get_pending_count() if self._task_queue else 0
            log.info(
                f"[Sentient] ♥ #{self._heartbeat_count} | "
                f"Mood: {mood[0]} | Tasks: {pending} pending"
            )

    async def _check_emails(self):
        """Check all accounts for new emails."""
        if not self._google_hub:
            return

        try:
            new_emails = self._google_hub.check_all_accounts_for_new()
            for email_data in new_emails:
                subject = email_data.get("subject", "")
                sender = email_data.get("from", "")
                account = email_data.get("account", "")

                # Notify user about important emails
                if self._notify:
                    await self._notify(
                        f"📧 New email on {account}:\n"
                        f"From: {sender}\n"
                        f"Subject: {subject}\n"
                        f"Preview: {email_data.get('snippet', '')[:100]}"
                    )

                log.info(f"[Sentient] 📧 New: {subject[:60]} ({account})")
        except Exception as e:
            log.debug(f"[Sentient] Email check error: {e}")

    async def _run_self_talk(self):
        """Run one cycle of internal monologue."""
        if not self._self_talk:
            return

        try:
            # Run in executor to avoid blocking the event loop
            loop = asyncio.get_event_loop()
            tasks = await loop.run_in_executor(None, self._self_talk.think)

            for task in tasks:
                thought = task.get("thought", "")
                action = task.get("action", "")
                tier = task.get("tier", "notify_auto")
                priority = task.get("priority", 5)

                log.info(f"[Sentient] 💭 {thought[:80]} → [{tier}]")

                # Queue the task
                if self._task_queue and action:
                    self._task_queue.add(
                        description=action,
                        priority=priority,
                        source="self_talk",
                        trigger=thought,
                    )

                # Broadcast thought to dashboard
                await self._broadcast_event(
                    {
                        "type": "thought",
                        "thought": thought,
                        "action": action,
                        "tier": tier,
                        "timestamp": time.time(),
                    }
                )
        except Exception as e:
            log.debug(f"[Sentient] Self-talk error: {e}")

    async def _execute_next_task(self):
        """Execute the highest priority pending task."""
        if not self._task_queue:
            return

        task = self._task_queue.get_next()
        if not task:
            return

        # Determine tier
        tier = "notify_auto"  # Default
        if self._tier_engine:
            decision = self._tier_engine.classify_tier(
                action=task.source,
                description=task.description,
            )
            tier = decision.tier.value

        # Execute based on tier
        if tier == "auto":
            # Execute silently
            await self._execute_task(task)

        elif tier == "notify_auto":
            # Execute and notify
            await self._execute_task(task)
            if self._notify:
                await self._notify(f"🤖 Auto-action: {task.description[:100]}")

        elif tier == "ask":
            # Ask user first
            if self._ask:
                approved = await self._ask(
                    f"🤖 ARIA wants to: {task.description}\n"
                    f"Reason: {task.trigger}\n"
                    f"Approve? (yes/no)"
                )
                if approved:
                    await self._execute_task(task)
                    if self._tier_engine:
                        self._tier_engine.record_decision(task.source, True)
                else:
                    self._task_queue.fail(task.id, "User rejected")
                    if self._tier_engine:
                        self._tier_engine.record_decision(task.source, False)
            else:
                # No ask callback, notify instead
                if self._notify:
                    await self._notify(f"🤖 Suggested: {task.description[:100]}")
                self._task_queue.complete(task.id, "Notified (no ask channel)")

    async def _execute_task(self, task):
        """Actually execute an autonomous task."""
        try:
            description = task.description

            # For now, log the execution. In Phase 2, this will use
            # the full AgentLoop for complex multi-step tasks.
            log.info(f"[Sentient] ⚡ Executing: {description[:80]}")

            # Simple bash-based execution for basic tasks
            if any(
                word in description.lower()
                for word in ["commit", "git", "check", "scan", "monitor", "list"]
            ):
                # These are safe enough to attempt
                loop = asyncio.get_event_loop()
                result = await loop.run_in_executor(
                    None, lambda: self._try_execute_description(description)
                )
                self._task_queue.complete(task.id, result or "Executed")
            else:
                # Mark as completed (logged)
                self._task_queue.complete(task.id, "Logged for review")

        except Exception as e:
            self._task_queue.fail(task.id, str(e))
            log.error(f"[Sentient] Task execution failed: {e}")

    def _try_execute_description(self, description: str) -> str:
        """
        Attempt to execute a task description.
        Uses the LLM to generate a bash command from the description.
        """
        import urllib.request

        try:
            model = self._config.get("brain_model", "batiai/gemma4-e4b:q4")
            ollama_url = self._config.get("ollama_url", "http://localhost:11434")

            payload = json.dumps(
                {
                    "model": model,
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are a task executor. Given a task description, "
                            "output ONLY a bash command that accomplishes it. "
                            "Output ONLY the command, nothing else. "
                            "If the task cannot be done with a single command, output 'SKIP'.",
                        },
                        {"role": "user", "content": description},
                    ],
                    "stream": False,
                    "options": {"num_predict": 100, "temperature": 0.1},
                }
            ).encode()

            req = urllib.request.Request(
                f"{ollama_url}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
            )

            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read().decode())

            cmd = result.get("message", {}).get("content", "").strip()

            if not cmd or cmd == "SKIP" or len(cmd) > 500:
                return "Skipped (complex task)"

            # Clean command
            cmd = cmd.strip("`").replace("```bash\n", "").replace("```", "").strip()

            if not cmd:
                return "Skipped (empty command)"

            # Execute
            proc = subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
                timeout=30,
                cwd=str(ARIA_DIR),
            )

            output = proc.stdout.strip()[:500]
            if proc.returncode != 0:
                output += f"\nError: {proc.stderr.strip()[:200]}"

            return output or "(completed)"

        except Exception as e:
            return f"Execution error: {e}"

    # ─── Dashboard Broadcasting ──────────────────────────────────────────────

    def register_ws_client(self, ws):
        """Register a WebSocket client for state broadcasting."""
        self._ws_clients.append(ws)

    def unregister_ws_client(self, ws):
        """Remove a WebSocket client."""
        if ws in self._ws_clients:
            self._ws_clients.remove(ws)

    async def _broadcast_state(self):
        """Broadcast current state to all dashboard WebSocket clients."""
        if not self._ws_clients:
            return

        try:
            import psutil

            state = {
                "type": "state_update",
                "timestamp": time.time(),
                "heartbeat": self._heartbeat_count,
                "cpu": psutil.cpu_percent(),
                "ram": psutil.virtual_memory().percent,
                "disk": psutil.disk_usage("/").percent,
                "pending_tasks": self._task_queue.get_pending_count()
                if self._task_queue
                else 0,
                "mood": self._user_model.estimate_mood()[0]
                if self._user_model
                else "?",
                "recent_thoughts": (
                    self._self_talk.get_recent_thoughts(5) if self._self_talk else []
                ),
            }

            message = json.dumps(state, default=str)
            dead = []
            for ws in self._ws_clients:
                try:
                    await ws.send_text(message)
                except Exception:
                    dead.append(ws)

            for ws in dead:
                self._ws_clients.remove(ws)

        except Exception as e:
            log.debug(f"[Sentient] Broadcast error: {e}")

    async def _broadcast_event(self, event: dict):
        """Broadcast a specific event to dashboard."""
        if not self._ws_clients:
            return

        message = json.dumps(event, default=str)
        dead = []
        for ws in self._ws_clients:
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)

        for ws in dead:
            self._ws_clients.remove(ws)

    # ─── State Management ────────────────────────────────────────────────────

    def _load_state(self) -> dict:
        try:
            if LOOP_STATE_PATH.exists():
                return json.loads(LOOP_STATE_PATH.read_text())
        except Exception:
            pass
        return {
            "started": datetime.now().isoformat(),
            "total_heartbeats": 0,
        }

    def _save_state(self):
        self._state["total_heartbeats"] = (
            self._state.get("total_heartbeats", 0) + self._heartbeat_count
        )
        self._state["last_save"] = datetime.now().isoformat()
        try:
            LOOP_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            LOOP_STATE_PATH.write_text(json.dumps(self._state, indent=2, default=str))
        except Exception:
            pass

    def get_status(self) -> str:
        """Get full status summary."""
        lines = [
            f"🧠 ARIA Sentient Core: {'🟢 ONLINE' if self._running else '⚪ OFFLINE'}",
            f"   Heartbeats: {self._heartbeat_count}",
        ]
        if self._task_queue:
            lines.append(f"   Tasks: {self._task_queue.get_pending_count()} pending")
        if self._user_model:
            mood, conf = self._user_model.estimate_mood()
            lines.append(f"   Mood: {mood} ({conf:.0%})")
        if self._self_talk:
            lines.append(f"   Thoughts: {self._self_talk._thought_count}")
        if self._google_hub:
            lines.append(
                f"   Accounts: {len(self._google_hub.get_available_accounts())}"
            )
        if self._intent_engine:
            lines.append(f"   {self._intent_engine.get_stats()}")
        return "\n".join(lines)


# ─── Systemd Service Generator ──────────────────────────────────────────────


def generate_systemd_service():
    """Generate a systemd user service for the sentient loop."""
    service_content = f"""[Unit]
Description=ARIA v10 Sentient Core — Autonomous Intelligence Daemon
After=network-online.target ollama.service
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 -m core.sentient_loop
WorkingDirectory={ARIA_DIR}
Restart=always
RestartSec=10
Environment=PYTHONPATH={ARIA_DIR}

[Install]
WantedBy=default.target
"""
    service_path = (
        Path.home() / ".config" / "systemd" / "user" / "aria-sentient.service"
    )
    service_path.parent.mkdir(parents=True, exist_ok=True)
    service_path.write_text(service_content)
    print(f"✅ Service file written: {service_path}")
    print("   Enable: systemctl --user enable aria-sentient")
    print("   Start:  systemctl --user start aria-sentient")
    return str(service_path)


# ─── Entry Point ─────────────────────────────────────────────────────────────


async def main():
    """Direct execution entry point."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    loop = SentientLoop()
    await loop.start()


if __name__ == "__main__":
    asyncio.run(main())
