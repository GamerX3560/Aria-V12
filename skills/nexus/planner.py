"""
Nexus Strategic Planner — LLM audits ARIA's capabilities and creates research targets.

Instead of hardcoded category lists, the LLM:
  1. Reads ARIA's current skills registry
  2. Identifies gaps (what SHOULD ARIA do but can't?)
  3. Prioritizes by impact × feasibility
  4. Generates specific research targets
"""

import json
import logging
from pathlib import Path

log = logging.getLogger("Nexus.Planner")

from skills.nexus.aria_context import SYSTEM_SPECS, ARIA_VISION, RESEARCH_DIRECTIVE

PLANNING_PROMPT = """You are the strategic brain of ARIA.

{system}

{vision}

ARIA's CURRENT skills/capabilities:
{skills}

ARIA's CURRENT identity/goals:
{identity}

{directive}

YOUR TASK: Identify the TOP {count} capability gaps that would make ARIA 
dramatically more powerful — closer to the VISION above.

For EACH gap, generate a research target:
- Name: Short capability name  
- Description: What this capability enables
- Priority: 1-10 (10 = most impactful)
- Search_focus: Specific search terms to find tools/libs/techniques
- Why: Why this matters

CRITICAL RULES:
1. Don't suggest capabilities ARIA already has
2. Focus on capabilities that WORK ON THIS HARDWARE (no CUDA, no cloud-only)
3. Prioritize capabilities that make ARIA autonomous, human-like, self-improving
4. Think about: human-like reasoning, advanced browsing (any site without training),
   phone calling, life management, social media mastery, predictive behavior,
   continuous self-improvement, proactive intelligence, security
5. Include at least 2 targets for CORE LLM improvements (better models, 
   reasoning techniques, agent frameworks)

Return JSON array: [
  {{"name": "...", "description": "...", "priority": 9, "search_focus": "...", "why": "..."}}
]"""


ARIA_DIR = Path.home() / "aria"


class StrategicPlanner:
    """LLM-driven capability gap analysis and research targeting."""

    def __init__(self, llm):
        self.llm = llm

    async def create_research_plan(self, num_targets: int = 25) -> list[dict]:
        """Audit ARIA and generate prioritized research targets."""
        log.info("[Planner] Auditing ARIA's current capabilities...")

        skills_text = self._read_skills()
        identity_text = self._read_identity()

        prompt = PLANNING_PROMPT.format(
            system=SYSTEM_SPECS,
            vision=ARIA_VISION,
            directive=RESEARCH_DIRECTIVE,
            skills=skills_text[:3000],
            identity=identity_text[:1500],
            count=num_targets,
        )

        result = await self.llm.ask_json(prompt, max_tokens=2000)
        if isinstance(result, list):
            targets = []
            for item in result:
                if isinstance(item, dict) and "name" in item:
                    targets.append(
                        {
                            "name": item.get("name", ""),
                            "description": item.get("description", ""),
                            "priority": item.get("priority", 5),
                            "search_focus": item.get("search_focus", ""),
                            "why": item.get("why", ""),
                        }
                    )
            # Sort by priority
            targets.sort(key=lambda x: x["priority"], reverse=True)
            log.info(f"[Planner] Generated {len(targets)} research targets")
            for i, t in enumerate(targets[:5]):
                log.info(f"  #{i + 1} (P{t['priority']}): {t['name']}")
            return targets

        # Fallback: return default targets
        log.warning("[Planner] LLM planning failed, using defaults")
        return self._default_targets()

    async def refine_plan(
        self, completed: list[str], knowledge_graph_stats: dict
    ) -> list[dict]:
        """After some research, refine the plan based on what we've learned."""
        prompt = f"""ARIA's research engine has completed these capabilities: {completed}
Knowledge graph stats: {json.dumps(knowledge_graph_stats)}

What are the NEXT 10 most important capabilities to research?
Consider what we've already done and focus on GAPS and SYNERGIES.

Return JSON array: [{{"name": "...", "description": "...", "priority": 9, "search_focus": "..."}}]"""

        result = await self.llm.ask_json(prompt, max_tokens=1200)
        if isinstance(result, list):
            return [item for item in result if isinstance(item, dict)]
        return []

    def _read_skills(self) -> str:
        """Read ARIA's current skills registry."""
        registry = ARIA_DIR / "SKILLS_REGISTRY.md"
        if registry.exists():
            return registry.read_text()[:4000]

        # Fallback: list skill files
        skills_dir = ARIA_DIR / "skills"
        if skills_dir.exists():
            files = [
                f.name for f in skills_dir.glob("*.py") if not f.name.startswith("_")
            ]
            return "Current skill files:\n" + "\n".join(f"- {f}" for f in sorted(files))
        return "No skills registry found."

    def _read_identity(self) -> str:
        """Read ARIA's identity/goals."""
        identity = ARIA_DIR / "identity.yaml"
        if identity.exists():
            return identity.read_text()[:2000]
        soul = ARIA_DIR / "SOUL.md"
        if soul.exists():
            return soul.read_text()[:2000]
        return "ARIA is an advanced personal AI assistant."

    def _default_targets(self) -> list[dict]:
        """Fallback research targets if LLM planning fails.
        These are BIG capabilities — not small tools."""
        return [
            # ─── CORE BRAIN (Priority 10) ─────────────
            {
                "name": "Agentic AI Core Framework",
                "description": "Find the BEST open-source agentic AI framework that can be ARIA's brain. "
                "Not simple chatbots — true autonomous agents that reason, plan, execute multi-step "
                "tasks, self-correct, use tools. Like Antigravity/Claude Code but open-source and local. "
                "Must run on 8GB VRAM. Compare: AgentGPT, AutoGPT, CrewAI, LangGraph, smolagents, "
                "agenticSeek, OpenDevin, Aider, MiniMax-M1, OpenClaw, etc.",
                "priority": 10,
                "search_focus": "open source agentic AI framework autonomous agent local LLM tool-use "
                "multi-step reasoning self-correcting python 2024 2025 2026",
            },
            {
                "name": "Advanced Browser Intelligence",
                "description": "ARIA must control ANY website like a human — no site-specific code. "
                "Find browser automation that works with local LLM. Google MCP for browser, "
                "browser-use, Playwright agents, vision-based browser control. Must be free, "
                "local, unlimited — no cloud API rate limits.",
                "priority": 10,
                "search_focus": "MCP browser control LLM agent playwright browser-use vision-based "
                "web automation local model no API key python 2025 2026",
            },
            # ─── BIG CAPABILITIES (Priority 9) ────────
            {
                "name": "Open Source Coding Agent",
                "description": "An AI coding assistant like Antigravity/Cursor/Claude Code but fully "
                "open-source, running locally. Reads codebases, writes code, runs tests, "
                "debugs, refactors. Must work with local LLM on 8GB VRAM.",
                "priority": 9,
                "search_focus": "open source AI coding assistant agent local LLM code generation "
                "aider continue-dev tabby devika SWE-agent OpenDevin 2025 2026",
            },
            {
                "name": "Real-Time World Intelligence Dashboard",
                "description": "AI-powered dashboard showing real-time: world news, tech trends, "
                "stock/crypto, social media trending, weather, sports — all filtered "
                "by user interests. Auto-updating. Beautiful web UI. Local processing.",
                "priority": 9,
                "search_focus": "real-time news aggregator AI dashboard python RSS feed trending "
                "world events stock market web UI flask react auto-update 2025",
            },
            {
                "name": "ARIA Command Center Dashboard",
                "description": "A beautiful web dashboard to manage ARIA itself: see active tasks, "
                "skill status, memory contents, conversation history, system health, "
                "LLM stats, logs. Like a mission control for the AI. React/Next.js.",
                "priority": 9,
                "search_focus": "AI assistant management dashboard web UI system monitor "
                "task manager react python websocket real-time 2025",
            },
            {
                "name": "Phone Communication Bridge",
                "description": "ARIA can make/receive actual phone calls, send SMS, WhatsApp messages. "
                "Voice calls to inform user about important things. Natural conversation. "
                "Via Android ADB, Twilio alternative, SIP, or WebRTC.",
                "priority": 9,
                "search_focus": "phone call API python ADB android call SMS WhatsApp automation "
                "SIP VoIP local voice call bridge Twilio alternative free 2025",
            },
            # ─── INTELLIGENCE (Priority 8) ────────────
            {
                "name": "Social Media Mastery Engine",
                "description": "Full control of ALL social platforms: Instagram, Twitter/X, Reddit, "
                "LinkedIn, YouTube, Telegram. Post, read, analyze trends, manage accounts, "
                "understand social graph, auto-engage. Not just API wrappers — intelligent.",
                "priority": 8,
                "search_focus": "social media automation manager AI instagram twitter reddit "
                "linkedin youtube telegram bot python selenium playwright 2025",
            },
            {
                "name": "Predictive Life Manager",
                "description": "Understands user lifestyle, habits, schedule, goals. Makes predictions: "
                "'You have a meeting in 30 min', 'You usually code at this time', "
                "'Based on your patterns, you should sleep soon'. Health, productivity.",
                "priority": 8,
                "search_focus": "personal AI life manager habit tracker prediction user behavior "
                "modeling schedule optimization health productivity python 2025",
            },
            {
                "name": "Self-Writing Self-Evolving Code",
                "description": "ARIA writes its OWN new skills, fixes its own bugs, evolves autonomously. "
                "Not just calling LLM to generate code — a loop that tests, validates, "
                "deploys, and learns from failures. Meta-programming engine.",
                "priority": 8,
                "search_focus": "self-improving AI agent meta-programming autonomous code generation "
                "self-modifying program evolutionary python testing loop 2025",
            },
            {
                "name": "Email Calendar Proactive Intelligence",
                "description": "Monitors ALL emails/calendars, summarizes, alerts on important items. "
                "Auto-drafts responses, schedules meetings, detects opportunities "
                "(internships, events). Proactive — doesn't wait to be asked.",
                "priority": 8,
                "search_focus": "gmail API calendar monitoring auto-summary smart notification "
                "email agent proactive alerts opportunity detection python 2025",
            },
            # ─── SYSTEM MASTERY (Priority 7) ──────────
            {
                "name": "Advanced Desktop GUI Automation",
                "description": "Control ANY app on Wayland via vision + input. Click buttons, fill forms, "
                "read screens — without app-specific code. Works like a human using the desktop.",
                "priority": 7,
                "search_focus": "desktop automation wayland GUI agent vision OCR ydotool "
                "screen understanding click pixel python linux 2025",
            },
            {
                "name": "Security & Privacy Shield",
                "description": "Network monitoring, intrusion detection, privacy audit. Scans for threats, "
                "blocks suspicious connections, monitors ports, checks for data leaks.",
                "priority": 7,
                "search_focus": "network security monitor intrusion detection python linux "
                "firewall privacy audit threat detection scapy 2025",
            },
            {
                "name": "Advanced RAG Knowledge Engine",
                "description": "Next-gen memory: not just vector search but true knowledge graphs, "
                "temporal memory, semantic reasoning over everything ARIA has ever seen. "
                "Handles millions of documents efficiently on 16GB RAM.",
                "priority": 7,
                "search_focus": "RAG knowledge graph temporal memory semantic search local "
                "vector database chromadb qdrant embedding python 2025 efficient",
            },
            {
                "name": "Voice Personality & Natural Conversation",
                "description": "ARIA's voice should sound natural, have personality, emotion. Not robotic TTS. "
                "Real-time voice cloning, emotion detection in user's voice, natural pauses, "
                "interruption handling. Feels like talking to a real person.",
                "priority": 7,
                "search_focus": "natural TTS voice cloning emotion detection real-time STT "
                "conversational AI voice assistant personality local model 2025",
            },
            {
                "name": "System Optimization & Root Control",
                "description": "ARIA manages Arch Linux at root level: package updates, service management, "
                "disk cleanup, performance tuning, GPU optimization, dotfiles management. "
                "Full sysadmin capabilities.",
                "priority": 7,
                "search_focus": "linux system administration automation python arch package manager "
                "systemd service monitor disk cleanup performance tuning root 2025",
            },
        ]
