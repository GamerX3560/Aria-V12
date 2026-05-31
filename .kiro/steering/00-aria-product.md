---
inclusion: always
---

# ARIA Product Context

ARIA (Agentic Jarvis OS) is a production-grade autonomous AI operating system running locally on the user's desktop. This is **not** a script or demo; treat every change as if it goes live.

## Identity & ground truth

- Project root: `/home/gamerx/aria`
- Branch: `v8.1-release` (current active dev target for v11 rebuild)
- Remote: `origin2` → `https://github.com/GamerX3560/Aria-V11.git`
- Identity / personality config: `identity.yaml`, `SOUL.md`, `CLAUDE.md`
- Entry points:
  - **Telegram bot / orchestrator:** `router.py` (use this as the project map)
  - **Brain v11:** `core/aria_brain.py`
  - **Voice pipeline:** `voice/listener.py`, `voice/speaker.py`, `voice/omni_voice.py`
  - **Skill registry:** `SKILLS_REGISTRY.md`
  - **Skills (Python agents):** `skills/*.py`

## Current phase

The project is at **v11 Ultimate Rebuild**. Stages 0 and 0.5 (foundation: verification engine, priority scheduler, structured output, tiered memory, context compressor, brain v11 routing) are complete. The remaining work is tracked in `.kiro/specs/aria-v11-finalize/`.

## Project rules (non-negotiable)

- Be concise. No filler, no rephrasing the prompt back, no "Great question!". Output code or action.
- Never ask permission to read files; just read them.
- Never stop mid-task to check in unless there is a true blocker.
- Read the file before editing; understand context first.
- After edits, run linters/tests if available. Do not leave broken code.
- Token-frugal exploration: use `router.py` as the map; reference specific files; don't glob the whole tree.
