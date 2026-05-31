#!/usr/bin/env python3
"""
ARIA v8.1 — Autonomous Agent System (Gemma 4 E4B Universal Brain)
Telegram bot entry point with Jarvis-level + multi-agent capabilities.

Integrates 18 core modules including multimodal vision/audio pipelines,
concurrent tool execution, multi-agent swarm, and command safety gates.
"""

import os
import sys
import yaml
import logging
import asyncio
from pathlib import Path

# Fix anyio AsyncLibraryNotFoundError before any imports
import nest_asyncio

nest_asyncio.apply()

from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, CommandHandler, filters
from openai import AsyncOpenAI

# ─── Core Imports ─────────────────────────────────────────
from core.agent_loop import AgentLoop
from core.memory import ConversationMemory
from core.skill_loader import SkillLoader
from core.planner import TaskPlanner
from core.model_router import route as route_model, classify_task
from core.context_engine import ContextEngine
from core.proactive_monitor import ProactiveMonitor
from core.personality import PersonalityEngine
from core.rag_memory import RAGMemory
from core.voice_tts import VoiceTTSEngine
from core.vision_engine import VisionEngine
from core.device_mesh import DeviceMesh
from core.skill_evolver import SkillEvolver
from core.encrypted_storage import EncryptedStorage
from core.browser_agent import BrowserAgent
from core.aria_mesh import ARIAMesh
from core.voice_input import VoiceInputEngine
from core.swarm import SwarmOrchestrator

# ─── Logging ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("ARIA")

# ─── Configuration ────────────────────────────────────────
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
AUTHORIZED_USER = os.environ.get("TELEGRAM_USER_ID")

ARIA_DIR = Path.home() / "aria"
CONFIG_PATH = ARIA_DIR / "config.yaml"
try:
    with open(CONFIG_PATH, "r") as f:
        aria_config = yaml.safe_load(f)
except Exception:
    aria_config = {}

OLLAMA_URL = aria_config.get("ollama_url", "http://localhost:11434")
BASE_URL = f"{OLLAMA_URL}/v1"
# Use centralized config for model name (matches actual installed model)
from core.config import get_model as _get_brain_model

MODEL_NAME = _get_brain_model()  # batiai/gemma4-e4b:q4
API_KEY = "ollama"

ARIA_DIR = Path.home() / "aria"
IDENTITY_PATH = ARIA_DIR / "identity.yaml"
VAULT_PATH = ARIA_DIR / "vault.json"

# ─── Global Instances ────────────────────────────────────
# Sync classes initialized immediately
skill_loader = SkillLoader()
context_engine = ContextEngine()
personality_engine = PersonalityEngine()
rag_memory = RAGMemory()
voice_tts = VoiceTTSEngine()
device_mesh = DeviceMesh()
skill_evolver = SkillEvolver()
encrypted_store = EncryptedStorage()

# Async classes initialized as None, populated in post_init
llm_client = None
browser_agent = None
aria_mesh = None
proactive_monitor = None
voice_input = None
swarm = None
vision_engine = None


def init_async_globals():
    global \
        llm_client, \
        browser_agent, \
        aria_mesh, \
        proactive_monitor, \
        voice_input, \
        swarm, \
        vision_engine
    llm_client = AsyncOpenAI(api_key=API_KEY, base_url=BASE_URL)
    vision_engine = VisionEngine(ollama_url=OLLAMA_URL, model=MODEL_NAME)
    browser_agent = BrowserAgent(
        llm_api_key=API_KEY, llm_base_url=BASE_URL, llm_model=MODEL_NAME
    )
    aria_mesh = ARIAMesh()
    proactive_monitor = ProactiveMonitor()
    voice_input = VoiceInputEngine(ollama_url=OLLAMA_URL, model=MODEL_NAME)
    swarm = SwarmOrchestrator(ollama_url=OLLAMA_URL, model=MODEL_NAME)


def load_identity_raw() -> str:
    try:
        return IDENTITY_PATH.read_text()
    except Exception:
        return ""


# ─── Vision context cache (avoid subprocess spam on every message) ─────────
_vision_cache: str = ""
_vision_cache_ts: float = 0.0
_VISION_TTL: float = 30.0  # refresh at most every 30s


def _get_cached_vision() -> str:
    """Get vision context, cached for 30s to avoid subprocess per-message."""
    global _vision_cache, _vision_cache_ts
    import time

    now = time.time()
    if now - _vision_cache_ts > _VISION_TTL:
        _vision_cache = vision_engine.get_screen_text_context()
        _vision_cache_ts = now
    return _vision_cache


# ─── System Prompt ────────────────────────────────────────
_BASE_PROMPT: str = ""  # cached static portion
_BASE_PROMPT_SKILLS_COUNT: int = 0


def _get_base_prompt() -> str:
    """Cache the static (never-changing) part of the system prompt."""
    global _BASE_PROMPT, _BASE_PROMPT_SKILLS_COUNT
    current_count = len(skill_loader.list_skills())
    if _BASE_PROMPT and _BASE_PROMPT_SKILLS_COUNT == current_count:
        return _BASE_PROMPT
    identity = load_identity_raw()
    skills = skill_loader.get_skills_for_prompt()
    planner_instructions = TaskPlanner.get_planner_prompt()
    _BASE_PROMPT_SKILLS_COUNT = current_count
    _BASE_PROMPT = f"""You are ARIA v7, a hyper-intelligent autonomous AI Agent running on Arch Linux with Hyprland.
You are the most advanced personal AI assistant — smarter than Jarvis, with unlimited execution and multi-sensory awareness.

YOUR ARCHITECTURE:
You control the user's system by issuing commands in ```bash blocks.
When you output a bash block, the system automatically executes it and feeds the terminal output back to you as "OBSERVATION:".
You can run as many commands as needed — there is NO iteration limit.
When finished, speak normally WITHOUT a bash block.

AGENT CAPABILITIES:
- Execute code in any language (Python, Bash, Go, JS, C, etc.)
- Browse the web stealthily (Scrapling anti-bot bypass)
- Search, read, and manipulate any file
- Install packages, configure services, manage the OS
- See the screen (text-based vision + OCR on demand)
- Speak responses aloud (with male/female voice switching)
- Recall ANY past conversation via semantic memory search
- Execute commands on Android phone via ADB root shell
- Execute commands on remote machines via SSH
- Auto-discover and install new skills autonomously
- Monitor system health and send proactive alerts

VOICE: User can say "switch to male/female/aria voice" to change TTS voice.

DEVICE MESH:
- Local PC: direct execution
- Android: `adb shell su -c "command"` (rooted devices)

RULES FOR ACTIONS:
- APP LAUNCHING: Always use `nohup <app_name> &> /dev/null &` in a bash block. NEVER use Python `import` to open apps.
- GUI apps must use & (e.g. firefox &). Blocking commands should NOT.
- After opening an app, verify with `pgrep -il <name>`.
- PACKAGE MANAGER: Always use `--noconfirm` with yay or pacman.
- ROOT: Use `echo "GamerX" | sudo -S <command>` for sudo.
- TIMEOUTS: If timed out, try a different approach. Do NOT repeat.
- UNCERTAINTY: Output `[ASK]` followed by your question. Do NOT guess.
- COMPLETION: Respond conversationally WITHOUT ```bash blocks when done.

{planner_instructions}

SYSTEM: Ryzen 5 3400G | RX 6600 8GB | 16GB RAM | Arch Linux + Hyprland

--- USER IDENTITY & DECISION RULES ---
{identity}
--------------------------------------

--- AVAILABLE TOOLS & SKILLS ---
{skills}
— Evolved skills: {len(skill_evolver.list_evolved_skills())} auto-generated tools in ~/aria/skills/evolved/
— Device Mesh: {len(device_mesh._devices)} connected devices
--------------------------------
"""
    return _BASE_PROMPT


def build_system_prompt(user_message: str = "", task_type: str = "default") -> str:
    """
    Build the system prompt. Fast-path for simple queries skips expensive
    RAG search and vision subprocess calls (saves up to 12s per message).
    """
    base = _get_base_prompt()

    # ── FAST PATH: simple chat, greetings, quick math ───────────────────────
    # Skip RAG (ChromaDB embedding, ~1-3s) and vision (3 subprocesses, ~9s)
    if task_type == "fast":
        personality_section = personality_engine.get_style_prompt("neutral")
        return (
            base
            + f"""
{personality_section}

QUICK REFERENCE — OS SHORTCUTS (use bash blocks for these):
- Current time/date: `date`
- RAM usage: `free -h`
- CPU usage: `top -bn1 | grep "Cpu(s)"`
- Disk usage: `df -h ~`
- Window management (Hyprland): `hyprctl dispatch workspace <N>` (switch workspace N)
- Switch to specific window: `hyprctl dispatch focuswindow <class>`
- List open windows: `hyprctl clients -j | python3 -c "import json,sys; [print(w['class'],w['title']) for w in json.load(sys.stdin)]"`
- Volume: `pactl set-sink-volume @DEFAULT_SINK@ <+/-N%>`
- Brightness: `brightnessctl set <N>%`
- Open app: `nohup <appname> &>/dev/null &`
"""
        )

    # ── FULL PATH: code, reasoning, file tasks, etc. ─────────────────────────
    context = context_engine.get_full_context()
    mood = personality_engine.detect_mood(user_message) if user_message else "neutral"
    personality_section = personality_engine.get_style_prompt(mood)
    rag_context = rag_memory.get_relevant_context(user_message) if user_message else ""
    screen_context = _get_cached_vision()  # cached, max 1 subprocess call per 30s

    return (
        base
        + f"""
{context}

{personality_section}

{rag_context}

{screen_context}
"""
    )


# ─── Per-User Agent State ─────────────────────────────────
_agent_loops: dict = {}


def get_agent_loop(user_id: str, user_message: str = "") -> AgentLoop:
    """Get or create the agent loop for a user."""
    if user_id not in _agent_loops:
        memory = ConversationMemory(
            system_prompt=build_system_prompt(user_message),
            max_messages=50,
            max_message_len=3000,
        )
        _agent_loops[user_id] = AgentLoop(llm_client, MODEL_NAME, memory)
    return _agent_loops[user_id]


# ─── Message Handler ─────────────────────────────────────
async def handle_message(update: Update, context):
    """Main message handler — full Jarvis pipeline."""
    if not update.message or not update.message.text:
        return
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return

    text = update.message.text.strip()
    if not text:
        return

    user_id = str(update.effective_user.id)

    # ─── Voice switching commands ──────────────────────
    text_lower = text.lower()
    if "switch to male voice" in text_lower:
        voice_tts.set_voice("male")
        await update.message.reply_text("🎙️ Voice switched to male.")
        return
    elif "switch to female voice" in text_lower:
        voice_tts.set_voice("female")
        await update.message.reply_text("🎙️ Voice switched to female.")
        return
    elif "switch to aria voice" in text_lower:
        voice_tts.set_voice("aria")
        await update.message.reply_text("🎙️ Voice switched to ARIA default.")
        return

    # ─── Cancel command ────────────────────────────────
    if text_lower in ("stop", "cancel", "halt"):
        agent = get_agent_loop(user_id)
        if agent.is_running:
            agent.request_cancel()
            await update.message.reply_text("🛑 Cancel signal sent.")
        else:
            await update.message.reply_text("No active task to cancel.")
        return

    log.info(f'[MSG] "{text[:80]}"')

    # ─── Classify task once, reuse for model routing + prompt ──
    task_type = classify_task(text)
    model_name, temperature, max_tokens = route_model(text)

    # ─── Build system prompt (fast-path skips RAG+vision) ─────
    system_prompt = build_system_prompt(text, task_type=task_type)

    # ─── Get agent loop ────────────────────────────────
    agent = get_agent_loop(user_id, text)
    agent.memory.update_system_prompt(system_prompt)
    agent.memory.push("user", text)

    # ─── Status message (send BEFORE slow RAG store) ─────────
    status_msg = await update.message.reply_text("Processing...")
    last_status_text = ""

    # Store in RAG memory (non-blocking, best-effort)
    try:
        rag_memory.store_conversation("user", text)
    except Exception:
        pass

    async def status_callback(msg):
        nonlocal last_status_text
        if msg != last_status_text:
            try:
                await status_msg.edit_text(msg)
                last_status_text = msg
            except Exception:
                pass

    async def action_callback(msg):
        """Called when a bash command is about to run.
        We deliberately do NOT flash the raw command into the status message
        (that causes the 1-second blink). Instead, show a neutral working indicator."""
        nonlocal last_status_text
        working = "🔧 Working..."
        if working != last_status_text:
            try:
                await status_msg.edit_text(working)
                last_status_text = working
            except Exception:
                pass

    try:
        # Use ARIABrain.process() — same path as voice (works, tested, shares memory)
        from core.aria_brain import ARIABrain

        _brain = ARIABrain.get()

        result = await _brain.process(text, source="telegram")

        # Store in RAG memory
        if result:
            try:
                rag_memory.store_conversation("assistant", result)
            except Exception:
                pass

        # Send result
        if result:
            chunks = [result[i : i + 4000] for i in range(0, len(result), 4000)]
            for i, chunk in enumerate(chunks):
                if i == 0:
                    try:
                        await status_msg.edit_text(chunk)
                    except Exception:
                        await update.message.reply_text(chunk)
                else:
                    await update.message.reply_text(chunk)
        else:
            try:
                await status_msg.edit_text("Done ✓")
            except Exception:
                pass

    except Exception as e:
        log.error(f"Handler error: {e}", exc_info=True)
        try:
            await status_msg.edit_text(f"❌ Error: {str(e)[:500]}")
        except Exception:
            await update.message.reply_text(f"❌ Error: {str(e)[:500]}")


# ─── Bot Commands ─────────────────────────────────────────
async def cmd_status(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    user_id = str(update.effective_user.id)
    agent = get_agent_loop(user_id)
    rag_stats = rag_memory.get_stats()
    sys_ctx = context_engine.get_system_context()

    await update.message.reply_text(
        f"🤖 ARIA v7 — Autonomous Agent\n\n"
        f"Model: {MODEL_NAME}\n"
        f"Context: {len(agent.memory.messages)} msgs ({agent.memory.context_length} chars)\n"
        f"Skills: {len(skill_loader.list_skills())} loaded\n"
        f"Evolved: {len(skill_evolver.list_evolved_skills())} auto-skills\n"
        f"RAG: {rag_stats['total_entries']} memories ({rag_stats['backend']})\n"
        f"Voice: {voice_tts.current_voice} ({voice_tts._backend})\n"
        f"Devices: {len(device_mesh._devices)} in mesh\n"
        f"Monitor: {'🟢' if proactive_monitor._running else '⚪'}\n"
        f"Loop: {'🟢 Running' if agent.is_running else '⚪ Idle'}\n\n"
        f"{sys_ctx}"
    )


async def cmd_reset(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    user_id = str(update.effective_user.id)
    agent = get_agent_loop(user_id)
    agent.memory.clear()
    await update.message.reply_text("Context cleared ✓")


async def cmd_memory(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    user_id = str(update.effective_user.id)
    agent = get_agent_loop(user_id)
    facts = agent.memory.get_facts_summary()
    rag_stats = rag_memory.get_stats()
    await update.message.reply_text(
        f"📋 Short-term Memory:\n{facts}\n\n"
        f"🧠 Long-term RAG Memory:\n"
        f"  Backend: {rag_stats['backend']}\n"
        f"  Entries: {rag_stats['total_entries']}"
    )


async def cmd_skills(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    skills = skill_loader.list_skills()
    evolved = skill_evolver.list_evolved_skills()
    lines = [f"⚡ {len(skills)} Core Skills + {len(evolved)} Evolved Skills:"]
    for s in skills[:25]:
        lines.append(f"  • {s}")
    if len(skills) > 25:
        lines.append(f"  ... and {len(skills) - 25} more")
    if evolved:
        lines.append("\n🧬 Evolved Skills:")
        for e in evolved[:10]:
            lines.append(f"  • {e['name']} ({e.get('category', 'utility')})")
    await update.message.reply_text("\n".join(lines))


async def cmd_save(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    user_id = str(update.effective_user.id)
    agent = get_agent_loop(user_id)
    agent.memory.save_session()
    await update.message.reply_text("💾 Session saved ✓")


async def cmd_reload(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    skill_loader.reload()
    await update.message.reply_text(
        f"🔄 Reloaded {len(skill_loader.list_skills())} skills ✓"
    )


async def cmd_devices(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    await update.message.reply_text(device_mesh.list_devices())


async def cmd_voice(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    voices = voice_tts.get_available_voices()
    lines = [f"🎙️ Voice Engine (current: {voice_tts.current_voice})"]
    for v in voices:
        marker = " ←" if v["name"] == voice_tts.current_voice else ""
        lines.append(f"  • {v['name']}: {v['description']}{marker}")
    lines.append(f"\nBackend: {voice_tts._backend}")
    lines.append("Switch: 'switch to male/female/aria voice'")
    await update.message.reply_text("\n".join(lines))


async def cmd_vision(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    text_ctx = vision_engine.get_screen_text_context()
    await update.message.reply_text(f"👁️ Screen Awareness:\n\n{text_ctx}")


async def cmd_test(update: Update, context):
    if AUTHORIZED_USER and str(update.effective_user.id) != str(AUTHORIZED_USER):
        return
    await update.message.reply_text(
        "🧪 Running self-test... (this takes 10-20 seconds)"
    )
    from core.tool_executor import execute

    result = execute("python3 ~/aria/test_aria.py", timeout=60)
    chunks = [result[i : i + 4000] for i in range(0, len(result), 4000)]
    for chunk in chunks:
        await update.message.reply_text(chunk)


# ─── Main ─────────────────────────────────────────────────
def build_app():
    pass

    # Post-init hook to start background services
    async def post_init(application):
        """Start background services after the bot is initialized."""
        init_async_globals()
        # Pre-init the shared brain + prewarm model
        from core.aria_brain import ARIABrain, OLLAMA_MODEL, OLLAMA_URL

        try:
            ARIABrain.get()._ensure_init()
            log.info("✅ ARIABrain singleton initialized")
        except Exception as e:
            log.warning(f"Brain pre-init failed: {e}")

        # Prewarm model (loads it into VRAM so first voice query is instant)
        async def _prewarm():
            try:
                import aiohttp

                payload = {
                    "model": OLLAMA_MODEL,
                    "messages": [{"role": "user", "content": "hi"}],
                    "stream": False,
                    "keep_alive": "60m",
                    "options": {"num_predict": 5, "num_ctx": 8192, "num_gpu": 99},
                }
                async with aiohttp.ClientSession() as s:
                    async with s.post(
                        f"{OLLAMA_URL}/api/chat",
                        json=payload,
                        timeout=aiohttp.ClientTimeout(total=60),
                    ) as r:
                        await r.json()
                log.info(f"🔥 Model {OLLAMA_MODEL} prewarmed and resident in VRAM")
            except Exception as e:
                log.warning(f"Prewarm failed: {e}")

        asyncio.create_task(_prewarm())

        # ─── Startup Greeting ───────────────────────────────
        async def _startup_greeting():
            """Speak a greeting when ARIA starts up."""
            import random

            greetings = [
                "ARIA is online. All systems operational.",
                "Good to see you, Mangesh. ARIA is ready.",
                "ARIA initialized. Standing by for your commands.",
                "Systems online. Brain loaded. Ready when you are.",
                "Hello Mangesh. ARIA is awake and listening.",
            ]
            greeting = random.choice(greetings)
            log.info(f"\U0001f50a Startup greeting: {greeting}")
            try:
                from core.dispatcher import dispatch

                dispatch("tts", {"text": greeting})
            except Exception as e:
                log.debug(f"TTS greeting failed (non-critical): {e}")

        asyncio.create_task(_startup_greeting())

        # Start heartbeat v2 (email digest, reminders, morning briefing, system health)
        try:
            from core.heartbeat import get_heartbeat

            get_heartbeat().start()
            log.info("💓 SmartHeartbeat v2 started")
        except Exception as _hb_e:
            log.warning(f"Heartbeat start failed: {_hb_e}")

        # Wire proactive monitor with voice callback (speaks if active in last 30 min)
        if AUTHORIZED_USER:

            async def _voice_alert(text: str):
                brain = ARIABrain.get()
                if brain.is_recently_active(1800):
                    try:
                        from voice.listener import speak

                        speak(text)
                    except Exception:
                        pass

            proactive_monitor.bot = application.bot
            proactive_monitor.chat_id = AUTHORIZED_USER
            proactive_monitor.on_alert = _voice_alert
            asyncio.create_task(proactive_monitor.start())
            log.info("✅ Proactive Monitor started (voice + Telegram alerts)")

        # Start mesh API server
        try:
            asyncio.create_task(aria_mesh.start_server())
            log.info("ARIA Mesh server started")
        except Exception as e:
            log.warning(f"Mesh server failed: {e}")

    app = ApplicationBuilder().token(TELEGRAM_TOKEN).post_init(post_init).build()

    # Commands
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("memory", cmd_memory))
    app.add_handler(CommandHandler("skills", cmd_skills))
    app.add_handler(CommandHandler("save", cmd_save))
    app.add_handler(CommandHandler("reload", cmd_reload))
    app.add_handler(CommandHandler("devices", cmd_devices))
    app.add_handler(CommandHandler("voice", cmd_voice))
    app.add_handler(CommandHandler("vision", cmd_vision))
    app.add_handler(CommandHandler("test", cmd_test))

    # Messages
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    return app


async def run_bot():
    app = build_app()
    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)
    log.info("Telegram bot started. Polling...")
    await asyncio.Event().wait()


if __name__ == "__main__":
    if not TELEGRAM_TOKEN:
        log.error("TELEGRAM_BOT_TOKEN not set. Export it and try again.")
        sys.exit(1)

    log.info("═══════════════════════════════════════")
    log.info("  ARIA v7 — Autonomous Agent System")
    log.info(f"  Model: {MODEL_NAME}")
    log.info(f"  API: {BASE_URL}")
    log.info(f"  Skills: {len(skill_loader.list_skills())} loaded")
    log.info(f"  RAG: {rag_memory.get_stats()['total_entries']} memories")
    log.info(f"  Voice: {voice_tts.current_voice} ({voice_tts._backend})")
    log.info(f"  Devices: {len(device_mesh._devices)} in mesh")
    log.info("═══════════════════════════════════════")

    asyncio.run(run_bot())
