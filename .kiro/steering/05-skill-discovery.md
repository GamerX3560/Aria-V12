---
inclusion: always
---

# Skill Discovery Map

The Kiro session for this workspace has **34 curated skills** installed at `~/.kiro/skills/`. Don't enumerate them blindly — match them to the task.

## Always-on discipline (use proactively, almost every task)

- `systematic-debugging` — when any bug, test failure, or unexpected behavior appears
- `verification-before-completion` — before claiming any task done
- `using-superpowers` — meta-discovery, when unsure which skill applies
- `concise-planning` — for small, scoped changes
- `writing-plans` / `executing-plans` — for multi-file or multi-step work

## When designing or refactoring agent surface area

- `agent-orchestrator` — multi-agent coordination patterns
- `ai-agents-architect` / `ai-agent-development` — architecture choices
- `autonomous-agent-patterns` — long-running autonomous loops
- `agent-tool-builder` — adding new tools to the agent
- `dispatching-parallel-agents` — when parallelizing subtasks

## When touching the LLM layer

- `local-llm-expert` — Ollama, GGUF, VRAM, quantization sanity checks
- `llm-structured-output` — schemas, validation, retries
- `llm-prompt-optimizer` / `llm-application-dev-prompt-optimize` — DSPy, MIPROv2 tuning (Phase 1.5)
- `llm-evaluation` — building evals before tuning
- `llm-app-patterns` — RAG, routing, agentic patterns

## When touching memory

- `agent-memory-systems` — taxonomy of memory layers
- `hierarchical-agent-memory` — short-term / long-term / episodic
- `embedding-strategies` — for Qdrant + nomic-embed-text decisions

## When touching the runtime

- `async-python-patterns` — event loop, cancellation, structured concurrency
- `python-testing-patterns` — pytest, asyncio fixtures
- `fastapi-pro` — if/when we expose ARIA over HTTP
- `observability-engineer` — logs, traces, metrics for the priority scheduler

## When touching browser / voice

- `playwright-skill` / `browser-automation` — Phase 1.4 (browser-use)
- `computer-use-agents` — patterns for click/type/screenshot agent loops
- `webapp-testing` — end-to-end test harnesses with Playwright
- (Voice skills aren't in our curated set; consult `local-llm-expert` for Whisper deployment and read upstream docs.)

## When doing web research / scraping

- `deep-research` — multi-step research orchestration
- `search-specialist` — query design, source triage
- `exa-search` — Exa neural search API
- `tavily-web` — Tavily research API
- `firecrawl-scraper` — clean-text extraction from arbitrary URLs
- `web-scraper` — DIY scraping patterns when APIs aren't enough

## When debugging

- `systematic-debugging` (root cause discipline)
- `debugging-toolkit-smart-debug`
- `error-debugging-error-trace`

## Meta

- `skill-creator` — when we need a custom skill
- `context-agent` — when context window pressure rises
- `brainstorming` — for design alternatives before code

## How to load a skill

In chat, prefix with `@`. Example: `@systematic-debugging` to pull it into context. Or wait until I auto-invoke it when the task matches its trigger.
