"""
ARIA — Agent Tool Dispatcher
═══════════════════════════════════════════════════════
High-level tool dispatch for autonomous agent decisions.
Routes LLM-decided actions to the right skill/module.

This wraps tool_executor.py (low-level shell runner) with higher-level
skill routing: browser, memory, vision, research, email, etc.

Usage:
    from core.dispatcher import dispatch

    result = dispatch("shell", {"command": "ls -la ~/aria"})
    result = dispatch("vision", {"prompt": "What is on screen?"})
    result = dispatch("memory", {"action": "recall", "query": "user preferences"})
    result = dispatch("notify", {"title": "Done", "message": "Task complete"})
"""

import asyncio
import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict

log = logging.getLogger("ARIA.dispatcher")

ARIA_DIR = Path.home() / "aria"
SKILLS_DIR = ARIA_DIR / "skills"

# Which tools auto-run vs notify vs ask permission
TOOL_DEFAULT_TIERS = {
    "notify": "AUTO",
    "tts": "AUTO",
    "memory": "AUTO",
    "vision": "AUTO",
    "system": "AUTO",
    "shell": "NOTIFY_AUTO",
    "git": "NOTIFY_AUTO",
    "file": "NOTIFY_AUTO",
    "research": "NOTIFY_AUTO",
    "email": "ASK",
    "browser": "ASK",
}


def dispatch(tool: str, params: Dict[str, Any], timeout: int = 60) -> str:
    """
    Dispatch a tool call and return the string result.

    Args:
        tool: Tool name (shell, vision, memory, browser, notify, tts, system, file, git, email)
        params: Tool parameters dict
        timeout: Max execution time in seconds

    Returns:
        String result of the tool execution.
    """
    tool = tool.lower().strip()
    t0 = time.time()

    handlers = {
        "shell": _shell,
        "vision": _vision,
        "memory": _memory,
        "notify": _notify,
        "tts": _tts,
        "system": _system,
        "file": _file,
        "git": _git,
        "email": _email,
        "research": _research,
        "browser": _browser_sync,
        "tutor": _tutor,
    }

    handler = handlers.get(tool)
    if not handler:
        return f"❌ Unknown tool: '{tool}'. Available: {', '.join(handlers.keys())}"

    try:
        result = handler(params, timeout)
        elapsed = round(time.time() - t0, 2)
        _log_episode(tool, result, elapsed)
        log.info(f"[{tool}] ✅ ({elapsed}s): {str(result)[:80]}")
        return result
    except subprocess.TimeoutExpired:
        return f"❌ [{tool}] Timed out after {timeout}s"
    except Exception as e:
        log.error(f"[{tool}] Failed: {e}")
        return f"❌ [{tool}] Error: {e}"


# ─── Tool Implementations ────────────────────────────────────────────────────


def _shell(p: Dict, timeout: int) -> str:
    from core.tool_executor import execute

    return execute(p.get("command", ""), timeout=timeout)


def _vision(p: Dict, timeout: int) -> str:
    from core.vision_engine import VisionEngine

    ve = VisionEngine()
    if p.get("quick"):
        return ve.get_screen_text_context()
    return ve.see_screen_multimodal(
        detail=p.get("detail", False),
        prompt=p.get("prompt", "Describe what you see on screen concisely."),
    )


def _memory(p: Dict, timeout: int) -> str:
    from core.semantic_memory import semantic_mem

    action = p.get("action", "recall")
    if action == "store":
        mid = semantic_mem.remember(
            p.get("content", ""), category=p.get("category", "general")
        )
        return f"Stored [{mid}]"
    elif action == "recall":
        results = semantic_mem.recall(p.get("query", ""), top_k=p.get("top_k", 5))
        if not results:
            return "No memories found."
        return "\n".join(
            f"• [{r['category']}] {r['content'][:120]} (score={r['score']})"
            for r in results
        )
    elif action == "context":
        return semantic_mem.get_context_for_prompt(p.get("query", ""), top_k=4)
    elif action == "stats":
        return str(semantic_mem.stats())
    return "Unknown memory action."


def _notify(p: Dict, timeout: int) -> str:
    title = p.get("title", "ARIA")
    msg = p.get("message", "")
    urgency = p.get("urgency", "normal")
    subprocess.Popen(
        ["notify-send", "-u", urgency, title, msg],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return f"📢 Notified: {title} — {msg[:60]}"


def _tts(p: Dict, timeout: int) -> str:
    text = p.get("text", "")
    if not text:
        return "No text."
    piper = ARIA_DIR / "bin" / "piper"
    model = ARIA_DIR / "voice" / "en_US-amy-medium.onnx"
    if piper.exists() and model.exists():
        subprocess.Popen(
            f'echo "{text}" | {piper} --model {model} --output_raw | '
            f"aplay -r 22050 -f S16_LE -c 1 -q",
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return f"🔊 Speaking (piper): {text[:60]}"
    subprocess.Popen(
        ["espeak", "-s", "160", text],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return f"🔊 Speaking (espeak): {text[:60]}"


def _system(p: Dict, timeout: int) -> str:
    action = p.get("action", "status")
    try:
        import psutil

        if action == "status":
            cpu = psutil.cpu_percent(interval=0.5)
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            return (
                f"CPU:{cpu}% RAM:{mem.percent}% "
                f"({mem.used // 1024**3}/{mem.total // 1024**3}GB) "
                f"Disk:{disk.percent}%"
            )
    except ImportError:
        pass
    r = subprocess.run(
        "uptime && free -h | head -2",
        shell=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    return r.stdout.strip()


def _file(p: Dict, timeout: int) -> str:
    action = p.get("action", "read")
    path = p.get("path", "")
    if action == "read" and path:
        fp = Path(path).expanduser()
        if not fp.exists():
            return f"Not found: {path}"
        return fp.read_text(errors="replace")[:3000]
    elif action == "find":
        r = subprocess.run(
            f"fd '{p.get('query', '')}' {path or Path.home()} --max-results 20",
            shell=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return r.stdout.strip() or "No files found."
    elif action == "list":
        r = subprocess.run(
            f"ls -la {path or '.'}",
            shell=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.stdout.strip()
    return "Unknown file action."


def _git(p: Dict, timeout: int) -> str:
    action = p.get("action", "status")
    repo = p.get("repo", str(ARIA_DIR))
    cmds = {
        "status": "git status --short",
        "pull": "git pull",
        "log": "git log --oneline -10",
        "diff": "git diff --stat HEAD~1",
    }
    cmd = cmds.get(action, f"git {action}")
    r = subprocess.run(
        cmd, shell=True, capture_output=True, text=True, timeout=30, cwd=repo
    )
    return r.stdout.strip() or r.stderr.strip() or "(no output)"


def _email(p: Dict, timeout: int) -> str:
    action = p.get("action", "read")
    cmd = f"python3 {SKILLS_DIR}/email_agent.py --{action}"
    if p.get("to"):
        cmd += f" --to '{p['to']}'"
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60)
    return r.stdout.strip()[:1500] or r.stderr.strip()


def _research(p: Dict, timeout: int) -> str:
    topic = p.get("topic", "")
    if not topic:
        return "No topic."
    r = subprocess.run(
        f"python3 {SKILLS_DIR}/deep_research_v4.py '{topic}' --level {p.get('level', 2)}",
        shell=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return r.stdout.strip()[:3000] or r.stderr.strip()


def _browser_sync(p: Dict, timeout: int) -> str:
    """Sync wrapper for async browser agent."""
    try:
        from skills.browser_agent import run_browser_task

        return asyncio.run(
            run_browser_task(p.get("task", ""), headless=p.get("headless", True))
        )
    except Exception as e:
        return f"❌ Browser error: {e}"


def _tutor(p: Dict, timeout: int) -> str:
    """Dynamic teaching tool — can load files and teach interactively."""
    from skills.tutor_agent import handle_tutor_tool

    return handle_tutor_tool(p)


def _log_episode(tool: str, result: str, elapsed: float):
    """Non-blocking episode logging."""

    def _log():
        try:
            from core.semantic_memory import semantic_mem

            outcome = "success" if not result.startswith("❌") else "failed"
            semantic_mem.log_episode(
                action=f"tool:{tool}",
                outcome=outcome,
                tool=tool,
                tier=TOOL_DEFAULT_TIERS.get(tool, "AUTO"),
            )
        except Exception:
            pass

    threading.Thread(target=_log, daemon=True).start()
