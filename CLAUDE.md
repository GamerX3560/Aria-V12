# ARIA — Agentic Jarvis OS — CLAUDE.md

## Project Identity
ARIA is a massive, production-grade Agentic OS — an autonomous, always-on AI operating system (think Jarvis). This is NOT a simple script or demo project. Treat every decision as if it will run on a live production system.

## Core Rules (NEVER VIOLATE)
- Be CONCISE. No filler words, no rephrasing my prompt back to me, no "Great question!". Output code or action, not commentary.
- NEVER ask for permission to read files. Just read them.
- NEVER stop mid-task to check in unless you hit a true blocker (e.g., missing credentials, ambiguous destructive action).
- Chain tool calls relentlessly until the task is fully complete.
- When modifying code: always read the file first, understand the full context, THEN edit.
- After editing, run linters/tests if available. Never leave broken code.

## Architecture Overview
```
aria/
├── core/           # Orchestration brain (jarvis.py, semantic_memory.py, screen_perception.py)
├── voice/          # Voice I/O pipeline (listener.py)
├── skills/         # Plugin-based skill engine (fabric_engine.py)
├── router.py       # Central task routing + agent dispatcher
```

## Key Patterns
- **Task Router**: `router.py` is the entry point. All agent dispatching goes through here.
- **Skill Engine**: `fabric_engine.py` handles dynamic skill loading. Skills are modular and hot-reloadable.
- **Memory**: `semantic_memory.py` uses vector embeddings for long-term context recall.
- **Voice**: `listener.py` uses async pipelines — be careful with event loop conflicts (known bug: `AsyncLibraryNotFoundError`).

## Token Optimization Rules
- Do NOT read the entire codebase at session start. Use `router.py` as your map.
- Reference specific files by path. Do not glob-read entire directories.
- Use `/compact` proactively every ~20 tool calls in long sessions.
- Pre-indexed maps live in `docs/` — check there before exploring source files.

## Sub-Agent Orchestration
When breaking down large tasks:
1. Decompose into independent subtasks (no shared state where possible).
2. Assign each subtask to a focused sub-agent with a scoped context.
3. Sub-agents report results in structured JSON. Lead agent aggregates.
4. Never let two agents write to the same file simultaneously.

## Known Issues / Gotchas
- Telegram bot: uses `python-telegram-bot` with `nest_asyncio` — do NOT restructure the event loop.
- Voice listener: HTTP client must be initialized AFTER the event loop starts.
- Skill engine: hot-reload uses `importlib` — always call `invalidate_caches()` before reloading.

## Preferred Tech Stack
- Python 3.12+, async-first
- FastAPI for any HTTP APIs
- Pydantic v2 for all data models
- SQLite + vector DB (ChromaDB/FAISS) for memory
- Docker for isolation of dangerous skills
