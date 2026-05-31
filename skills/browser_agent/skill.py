#!/usr/bin/env python3
"""
ARIA Browser Agent — Autonomous Web Navigation
══════════════════════════════════════════════════
Uses browser-use + local Ollama (batiai/gemma4-e4b:q4) to control a real browser.
Replaces the cloud-dependent Nvidia NIM version.

Usage:
    python3 browser_agent.py "search for latest AI news"
    python3 browser_agent.py "go to github.com/mangesh and star top repos"
    python3 browser_agent.py "check my gmail and summarize unread"

    # As a module:
    from skills.browser_agent import run_browser_task
    result = await run_browser_task("book a cab to airport")
"""

import asyncio
import sys
import logging

log = logging.getLogger("ARIA.browser_agent")

# ─── Local Ollama LLM for browser-use ───────────────────────────────────────


def _make_local_llm():
    """Create a LangChain ChatOpenAI pointed at local Ollama."""
    try:
        from langchain_openai import ChatOpenAI
        from core.config import get_ollama_url, get_model

        ollama_url = get_ollama_url()
        model = get_model()

        # browser-use needs provider + model attributes
        class LocalOllamaLLM(ChatOpenAI):
            @property
            def provider(self):
                return "openai"

            @property
            def model(self):
                return getattr(self, "model_name", model)

        llm = LocalOllamaLLM(
            base_url=f"{ollama_url}/v1",
            api_key="ollama",  # required but ignored by Ollama
            model=model,
            temperature=0.3,
            max_tokens=2048,
        )
        log.info(f"Browser LLM: {model} @ {ollama_url}")
        return llm
    except ImportError as e:
        log.error(f"langchain-openai not installed: {e}")
        raise


async def run_browser_task(task_description: str, headless: bool = True) -> str:
    """
    Run an autonomous browser task using the v11 BrowserAgent stack.

    v11 changes vs v10:
      * LLM calls go through ``core/scheduler.py`` at ``Priority.SERVICE``,
        not directly through a LangChain ChatOpenAI wrapper.
      * The sensitive-action classifier may halt with a
        ``confirmation_required`` envelope. We surface that as ``[CONFIRM] …``
        on stdout so existing skill consumers (SKILLS_REGISTRY.md callers,
        Telegram path, voice path) continue to parse a single string.
      * CDP attach is preferred so the user's authenticated browser session
        is reused.

    Argv & stdout shape are unchanged — the caller still gets a single string.
    """
    try:
        from core.browser_agent import BrowserAgent
    except ImportError as e:
        return f"❌ BrowserAgent unavailable: {e}"

    safety_preamble = (
        "SAFETY RULES:\n"
        "1. Never delete files, emails, or data without explicit confirmation.\n"
        "2. Never enter credit card or payment information.\n"
        "3. If you see a CAPTCHA or are stuck, say [STUCK: <what you see>] and stop.\n"
        "4. Do NOT click random links — only interact with what's needed.\n"
    )
    full_task = safety_preamble + f"\nTASK: {task_description}"

    agent = BrowserAgent()
    try:
        # When the user explicitly asks for headless, that's also the path
        # used by background skill calls; CDP attach is still fine — it
        # works with --headless=new.
        result = await agent.browse(
            full_task,
            timeout=300,
            use_cdp=True,
            confirm_sensitive=True,
        )
    finally:
        try:
            await agent.close()
        except Exception:
            pass

    status = result.get("status")
    if status == "confirmation_required":
        return "[CONFIRM] " + result.get(
            "prompt", "Browser agent halted on a sensitive action."
        )
    if status == "success":
        return str(result.get("result") or "✅ Browser task completed.")
    if status == "timeout":
        return f"❌ Browser task timed out: {result.get('error', '')}"
    return f"❌ Browser agent failed: {result.get('error', 'unknown error')}"


async def interactive_mode():
    """Interactive CLI for browser agent."""
    print("🌐 ARIA Browser Agent (local Gemma 4)")
    print("Type your task, or 'quit' to exit.\n")
    while True:
        try:
            task = input("Task> ").strip()
            if task.lower() in ("quit", "exit", "q"):
                break
            if not task:
                continue
            print(f"\n⏳ Running: {task}")
            result = await run_browser_task(task, headless=False)
            print(f"\n✅ Result:\n{result}\n")
        except KeyboardInterrupt:
            break


if __name__ == "__main__":
    if len(sys.argv) < 2:
        asyncio.run(interactive_mode())
    else:
        task = " ".join(sys.argv[1:])
        print(f"🌐 Running browser task: {task}")
        result = asyncio.run(run_browser_task(task, headless=True))
        print(f"\n📋 Result:\n{result}")
