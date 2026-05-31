"""
ARIA v10 — Self-Talk Engine
═══════════════════════════════════════════════════════
ARIA's internal monologue — it observes the world and thinks independently.

Every 5 minutes, ARIA:
  1. Gathers ALL context (screen, git, emails, time, user activity, system state)
  2. Sends it to Gemma 4: "Based on everything you observe, what should you do?"
  3. Parses response: actionable tasks with AI-determined tiers
  4. Queues tasks into the SentientLoop

Example thoughts:
  - "User has 3 uncommitted files for 2 hours → auto-commit" [notify_auto]
  - "New email from professor about deadline → alert" [notify_auto]
  - "User has no LinkedIn but studies CS → suggest creating one" [ask]
  - "CPU at 95% for 5 min → investigate" [auto]
  - "User coding for 3 hours → suggest break" [notify_auto]

NOTHING is hardcoded. The LLM decides what matters based on raw context.
"""

import json
import time
import logging
import subprocess
from pathlib import Path
from datetime import datetime
from typing import List

log = logging.getLogger("ARIA.self_talk")

ARIA_DIR = Path.home() / "aria"
THOUGHT_LOG_PATH = ARIA_DIR / "memory" / "self_talk_log.json"
MAX_THOUGHT_HISTORY = 200  # Keep last N thoughts


# ─── Context Gatherers ───────────────────────────────────────────────────────


def _gather_system_context() -> dict:
    """Gather current system state."""
    ctx = {}
    try:
        import psutil

        ctx["cpu_percent"] = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        ctx["ram_percent"] = mem.percent
        ctx["ram_available_gb"] = round(mem.available / (1024**3), 1)
        ctx["disk_percent"] = psutil.disk_usage("/").percent

        # Top processes by CPU
        procs = []
        for p in psutil.process_iter(["name", "cpu_percent", "memory_percent"]):
            try:
                info = p.info
                if info["cpu_percent"] and info["cpu_percent"] > 5:
                    procs.append(f"{info['name']}({info['cpu_percent']:.0f}%)")
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        ctx["heavy_processes"] = procs[:5]
    except ImportError:
        pass
    return ctx


def _gather_time_context() -> dict:
    """Gather time-related context."""
    now = datetime.now()
    hour = now.hour
    tod = (
        "early_morning"
        if 5 <= hour < 9
        else "morning"
        if 9 <= hour < 12
        else "afternoon"
        if 12 <= hour < 17
        else "evening"
        if 17 <= hour < 21
        else "night"
        if 21 <= hour < 24
        else "late_night"
    )

    return {
        "time": now.strftime("%I:%M %p"),
        "date": now.strftime("%A, %B %d %Y"),
        "day_of_week": now.strftime("%A"),
        "time_of_day": tod,
        "is_weekend": now.weekday() >= 5,
        "hour": hour,
    }


def _gather_git_context() -> dict:
    """Check git status of the main ARIA repo and user's projects."""
    ctx = {"repos": []}

    # Check common project directories
    check_dirs = [
        ARIA_DIR,
        Path.home(),
    ]

    for base in check_dirs:
        if not base.exists():
            continue
        try:
            # Check if it's a git repo
            result = subprocess.run(
                ["git", "status", "--porcelain", "-b"],
                cwd=str(base),
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0 and result.stdout.strip():
                lines = result.stdout.strip().split("\n")
                branch = (
                    lines[0].replace("## ", "").split("...")[0] if lines else "unknown"
                )
                changed = [l for l in lines[1:] if l.strip()]

                if changed:
                    ctx["repos"].append(
                        {
                            "path": str(base),
                            "branch": branch,
                            "uncommitted_files": len(changed),
                            "files": [l[3:] for l in changed[:5]],
                        }
                    )
        except Exception:
            pass

    return ctx


def _gather_screen_context() -> dict:
    """Get current active window info via Hyprland IPC."""
    ctx = {}
    try:
        result = subprocess.run(
            ["hyprctl", "activewindow", "-j"], capture_output=True, text=True, timeout=3
        )
        if result.returncode == 0:
            window = json.loads(result.stdout)
            ctx["active_window"] = {
                "title": window.get("title", "")[:100],
                "class": window.get("class", ""),
                "fullscreen": window.get("fullscreen", False),
            }
    except Exception:
        pass
    return ctx


def _gather_phone_context() -> dict:
    """Check phone connectivity."""
    ctx = {"phone_connected": False}
    try:
        result = subprocess.run(
            ["adb", "get-state"], capture_output=True, text=True, timeout=3
        )
        ctx["phone_connected"] = "device" in result.stdout

        if ctx["phone_connected"]:
            bat = subprocess.run(
                ["adb", "shell", "dumpsys", "battery"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            for line in bat.stdout.split("\n"):
                if "level:" in line:
                    try:
                        ctx["phone_battery"] = int(line.split(":")[1].strip())
                    except ValueError:
                        pass
    except Exception:
        pass
    return ctx


def _gather_network_context() -> dict:
    """Quick network check."""
    ctx = {"online": False}
    try:
        result = subprocess.run(
            ["ping", "-c", "1", "-W", "1", "1.1.1.1"], capture_output=True, timeout=3
        )
        ctx["online"] = result.returncode == 0
    except Exception:
        pass
    return ctx


# ─── Self-Talk Engine ────────────────────────────────────────────────────────


class SelfTalkEngine:
    """
    ARIA's internal monologue system.

    Periodically gathers full context and asks the LLM:
    "What should I proactively do right now?"

    Returns structured task suggestions with auto-determined safety tiers.
    """

    def __init__(self):
        self._thought_history: List[dict] = self._load_history()
        self._thought_count = 0
        self._config = self._load_config()
        self._ollama_url = self._config.get("ollama_url", "http://localhost:11434")
        self._model = self._config.get("brain_model", "batiai/gemma4-e4b:q4")

    def _load_config(self) -> dict:
        try:
            import yaml

            with open(ARIA_DIR / "config.yaml") as f:
                return yaml.safe_load(f) or {}
        except Exception:
            return {}

    def think(self) -> List[dict]:
        """
        Perform one cycle of self-talk.

        Returns:
            List of task suggestions, each with:
            {
                "thought": "what ARIA is thinking",
                "action": "what to do",
                "tier": "auto|notify_auto|ask",
                "priority": 1-10,
                "trigger": "why this thought arose"
            }
        """
        self._thought_count += 1

        # 1. Gather ALL context
        context = self._gather_full_context()

        # 2. Ask the LLM to think
        tasks = self._generate_thoughts(context)

        # 3. Record thoughts
        for task in tasks:
            task["timestamp"] = time.time()
            task["thought_number"] = self._thought_count
            self._thought_history.append(task)

        # Trim history
        if len(self._thought_history) > MAX_THOUGHT_HISTORY:
            self._thought_history = self._thought_history[-MAX_THOUGHT_HISTORY:]

        self._save_history()

        return tasks

    def _gather_full_context(self) -> dict:
        """Gather ALL available context for the self-talk prompt."""
        context = {}

        context["time"] = _gather_time_context()
        context["system"] = _gather_system_context()
        context["screen"] = _gather_screen_context()
        context["git"] = _gather_git_context()
        context["phone"] = _gather_phone_context()
        context["network"] = _gather_network_context()

        # User model context (if available)
        try:
            from core.user_model import UserModel

            um = UserModel()
            mood, confidence = um.estimate_mood()
            context["user"] = {
                "mood": mood,
                "mood_confidence": confidence,
            }
        except Exception:
            context["user"] = {"mood": "unknown"}

        # Recent self-talk history (so ARIA doesn't repeat itself)
        recent_thoughts = [t.get("thought", "") for t in self._thought_history[-5:]]
        context["recent_thoughts"] = recent_thoughts

        return context

    def _generate_thoughts(self, context: dict) -> List[dict]:
        """Send context to Gemma 4 and get proactive task suggestions."""
        import urllib.request
        import urllib.error

        # Build a natural context summary (not raw JSON — LLM reasons better with text)
        ctx_text = self._context_to_text(context)

        prompt = f"""You are ARIA's autonomous self-thinking engine. You run in the background 24/7.

CURRENT CONTEXT:
{ctx_text}

RECENT THOUGHTS (avoid repeating):
{json.dumps(context.get("recent_thoughts", []))}

Based on this EXACT context, generate 0-3 proactive tasks you should execute right now.
Only suggest tasks that are:
1. SPECIFIC and actionable (not vague like "check things")
2. RELEVANT to the current context (not random)
3. HELPFUL to the user (saves them time or prevents problems)

If nothing specific is needed right now, return an empty array.

Return ONLY a valid JSON array:
[
  {{
    "thought": "what you're thinking (1 sentence)",
    "action": "specific action to take",
    "tier": "auto|notify_auto|ask",
    "priority": 5,
    "trigger": "what in the context triggered this"
  }}
]

Return [] if nothing needs attention."""

        try:
            payload = json.dumps(
                {
                    "model": self._model,
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are ARIA's autonomous thinking engine. Output ONLY valid JSON arrays. No markdown, no explanation.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "format": "json",
                    "options": {
                        "num_predict": 500,
                        "temperature": 0.4,
                        "num_ctx": 8192,
                    },
                }
            ).encode()

            req = urllib.request.Request(
                f"{self._ollama_url}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
            )

            with urllib.request.urlopen(req, timeout=45) as resp:
                result = json.loads(resp.read().decode())

            content = result.get("message", {}).get("content", "")
            if not content:
                return []

            # Parse response
            tasks = json.loads(content)

            # Handle both array and object responses
            if isinstance(tasks, dict):
                # Sometimes LLM wraps in {"tasks": [...]}
                if "tasks" in tasks:
                    tasks = tasks["tasks"]
                else:
                    tasks = [tasks]

            if not isinstance(tasks, list):
                return []

            # Validate and filter
            valid_tasks = []
            for task in tasks[:3]:  # Max 3 tasks per cycle
                if isinstance(task, dict) and task.get("action"):
                    task.setdefault("thought", "")
                    task.setdefault("tier", "notify_auto")
                    task.setdefault("priority", 5)
                    task.setdefault("trigger", "self_talk")
                    valid_tasks.append(task)
                    log.info(f"[SelfTalk] 💭 {task['thought'][:80]} → [{task['tier']}]")

            return valid_tasks

        except json.JSONDecodeError as e:
            log.warning(f"[SelfTalk] JSON parse error: {e}")
            return []
        except Exception as e:
            log.debug(f"[SelfTalk] Think failed (Ollama down?): {e}")
            return []

    def _context_to_text(self, ctx: dict) -> str:
        """Convert raw context dict to natural language for the LLM."""
        lines = []

        # Time
        t = ctx.get("time", {})
        lines.append(
            f"🕐 Time: {t.get('time', '?')} on {t.get('date', '?')} ({t.get('time_of_day', '?')})"
        )
        if t.get("is_weekend"):
            lines.append("   It's the weekend.")

        # System
        s = ctx.get("system", {})
        if s:
            lines.append(
                f"💻 System: CPU {s.get('cpu_percent', '?')}% | RAM {s.get('ram_percent', '?')}% | Disk {s.get('disk_percent', '?')}%"
            )
            if s.get("heavy_processes"):
                lines.append(f"   Heavy processes: {', '.join(s['heavy_processes'])}")

        # Screen
        sc = ctx.get("screen", {})
        if sc.get("active_window"):
            w = sc["active_window"]
            lines.append(
                f"🖥️ Active window: [{w.get('class', '?')}] {w.get('title', '?')}"
            )

        # Git
        g = ctx.get("git", {})
        if g.get("repos"):
            for repo in g["repos"]:
                lines.append(
                    f"🐙 Git: {repo['path']} ({repo['branch']}) — {repo['uncommitted_files']} uncommitted files"
                )
                if repo.get("files"):
                    lines.append(f"   Changed: {', '.join(repo['files'][:3])}")

        # Phone
        p = ctx.get("phone", {})
        lines.append(
            f"📱 Phone: {'connected' if p.get('phone_connected') else 'disconnected'}"
        )
        if p.get("phone_battery"):
            lines.append(f"   Battery: {p['phone_battery']}%")

        # Network
        n = ctx.get("network", {})
        lines.append(f"🌐 Network: {'online' if n.get('online') else 'OFFLINE'}")

        # User
        u = ctx.get("user", {})
        if u.get("mood") and u["mood"] != "unknown":
            lines.append(
                f"👤 User mood: {u['mood']} (confidence: {u.get('mood_confidence', '?')})"
            )

        return "\n".join(lines)

    def get_recent_thoughts(self, count: int = 10) -> List[dict]:
        """Get recent self-talk thoughts for the dashboard."""
        return self._thought_history[-count:]

    def get_stats(self) -> str:
        return (
            f"💭 Self-Talk Stats:\n"
            f"  Total thought cycles: {self._thought_count}\n"
            f"  Thoughts in memory: {len(self._thought_history)}\n"
            f"  Last thought: {self._thought_history[-1].get('thought', 'none') if self._thought_history else 'none'}"
        )

    def _load_history(self) -> List[dict]:
        try:
            if THOUGHT_LOG_PATH.exists():
                data = json.loads(THOUGHT_LOG_PATH.read_text())
                if isinstance(data, list):
                    return data[-MAX_THOUGHT_HISTORY:]
                return data.get("thoughts", [])[-MAX_THOUGHT_HISTORY:]
        except Exception:
            pass
        return []

    def _save_history(self):
        try:
            THOUGHT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            THOUGHT_LOG_PATH.write_text(
                json.dumps(
                    self._thought_history[-MAX_THOUGHT_HISTORY:], indent=2, default=str
                )
            )
        except Exception as e:
            log.error(f"[SelfTalk] Save failed: {e}")
