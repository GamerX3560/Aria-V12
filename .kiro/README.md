# Kiro Workspace Configuration — ARIA v11

This directory configures the Kiro IDE session for the ARIA v11 project. It exists so Kiro shows up to every session pre-loaded with the right context, skills, discipline, and acceptance plan.

> **Resuming from a previous session?** Read [`HANDOFF.md`](HANDOFF.md) first. It captures everything we did, what's broken vs working, and the exact next step.

## What's here

```
.kiro/
├── README.md                              ← you are here
├── install_aria_skills.sh                 ← idempotent installer for curated skills
├── steering/                              ← always-loaded context (workspace-scoped)
│   ├── 00-aria-product.md                 product identity, entry points, project rules
│   ├── 01-hardware-constraints.md         single-model rule, VRAM, ROCm tuning
│   ├── 02-architecture-map.md             module map (use as the index, not glob)
│   ├── 03-engineering-principles.md       verification-first, schemas, single queue
│   ├── 04-runbook.md                      verification commands & smoke tests
│   ├── 05-skill-discovery.md              when to load which of the 34 curated skills
│   └── 06-known-gotchas.md                async, Mem0, Wayland, ROCm landmines
└── specs/
    ├── aria-v11-finalize/
    │   ├── requirements.md                EARS-style requirements with acceptance criteria
    │   ├── design.md                      target architecture + risks + tests
    │   └── tasks.md                       27-task checklist mapped to requirements
    └── aria-v12-vision/
        ├── vision.md                      4 pillars (Understanding, Action, Improvement, Presence)
        ├── roadmap.md                     18 ordered phases (A–R) — pick the next one off the top
        └── backlog.md                     long tail — promote items into the roadmap when they fit
```

## Curated skills (user-level: `~/.kiro/skills/`)

42 skills installed via symlink from `~/.agents/skills/`. Run `bash .kiro/install_aria_skills.sh` to (re)install. They cluster as:

- **Discipline** — systematic-debugging, verification-before-completion, test-driven-development, writing/executing-plans, brainstorming, concise-planning, using-superpowers, context-agent, dispatching-parallel-agents, skill-creator
- **Python runtime** — async-python-patterns, python-testing-patterns, fastapi-pro
- **LLM layer** — local-llm-expert, llm-structured-output, llm-prompt-optimizer, llm-evaluation, llm-app-patterns, llm-application-dev-prompt-optimize
- **Agents & memory** — agent-orchestrator, agent-memory-systems, agent-tool-builder, ai-agent-development, ai-agents-architect, autonomous-agent-patterns, hierarchical-agent-memory, embedding-strategies, langgraph
- **Voice / browser / observability** — playwright-skill, browser-automation, computer-use-agents, webapp-testing, observability-engineer, error-debugging-error-trace, debugging-toolkit-smart-debug
- **Web research / scraping** — deep-research, search-specialist, exa-search, tavily-web, firecrawl-scraper, web-scraper

## Hooks (user-level)

- `aria-shell-guard` (preToolUse, shell): **only** blocks OS-killers (`rm -rf /`, `rm -rf $HOME`, raw `dd` to a disk, `mkfs` on real partitions, forkbombs). Sudo, package installs, `--force`, force-push, scoped destructive ops are all allowed.
- `aria-ruff-on-save` (fileEdited, `core/**.py` etc.): auto-runs `ruff check --fix` and `ruff format` on save.
- `aria-smoke-after-task` (postTaskExecution): runs `pytest test_aria.py -x -q` after a v11 finalize task is marked complete.

## Auto-run shell commands

`~/.config/Kiro/User/settings.json` lists ~150 trusted command prefixes (sudo, pacman, yay, git, python, pytest, ruff, ollama, ydotool, ffmpeg, systemctl, etc.). Kiro auto-runs any matching command without per-call approval. The OS-killer hook still applies on top.

## Sudo access

Password lives at `.kiro/secrets/sudo_password` (mode 600, gitignored). Use the helper:

```bash
/home/gamerx/aria/.kiro/bin/aria-sudo <command>
```

See `steering/07-system-access.md` for the rules.

## Working with the spec

The v11 finalize work is decomposed into 27 tasks across 4 phases (Brain integration, Voice rebuild, Browser agent, Self-optimization). Open `.kiro/specs/aria-v11-finalize/tasks.md`, mark tasks `in_progress` / `complete`, and the smoke-test hook fires automatically after each completion.

## Pointers

- Don't read the whole codebase at session start. `02-architecture-map.md` and `router.py` are the index.
- All the project's existing rules in `CLAUDE.md` and `SOUL.md` are layered on top of this Kiro config — neither replaces the other.
