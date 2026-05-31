---
inclusion: always
---

# Runbook & Verification Recipes

Quick commands for verifying ARIA's runtime state. Use these instead of guessing.

## The `aria` CLI (one entry point)

Drop `~/aria/bin` on `$PATH`. Then everything below collapses to one binary.

```bash
aria help                  # subcommand list
aria health                # Ollama + Qdrant + stuck-rg reaper
aria diagnostics           # full state report (scheduler, KG, prompts, history)
aria reap                  # kill stuck Kiro ripgrep workers
aria rollback <name>       # revert last prompt promotion
aria tune <name>           # nightly DSPy tuning pass (BATCH priority)
aria gepa <name>           # one GEPA cycle (dry-run)
aria gepa --apply <name>   # GEPA cycle that actually promotes
aria mcp                   # start the MCP server (stdio)
aria discover              # walk reference_repos for skill candidates
aria handbook              # rebuild docs/ARIA_v11_Handbook.docx
aria test                  # 55-test offline unittest suite
```

The CLI uses `~/aria/.venv/bin/python` if present, falling back to system python3.

## Python environment

```bash
# Repo uses .venv at the project root
source /home/gamerx/aria/.venv/bin/activate

# Sanity check
python -c "import sys; print(sys.executable, sys.version)"
```

## Ollama daemon

```bash
# Is it up?
systemctl --user is-active ollama || systemctl is-active ollama
curl -s http://localhost:11434/api/tags | python -m json.tool | head -20

# Force keep-alive verification
curl -s http://localhost:11434/api/ps
```

If down, the start script is `/home/gamerx/aria/start-ollama.sh`. Required env: `HSA_OVERRIDE_GFX_VERSION=10.3.0`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KEEP_ALIVE=-1`.

## Qdrant (mem0 vector store)

```bash
curl -s http://localhost:6333/collections | python -m json.tool
```

## Smoke tests

```bash
# Unit + light integration
pytest /home/gamerx/aria/test_aria.py -x -q

# Full suite (heavy, requires Ollama + Qdrant)
pytest /home/gamerx/aria/test_suite.py -x -q

# Playwright sanity
python /home/gamerx/aria/test_playwright.py
python /home/gamerx/aria/test_playwright_cdp.py
```

## Live brain probe

```bash
# Drives the brain through one turn from the CLI
python -c "import asyncio; from core.aria_brain import ARIABrain; \
  b = ARIABrain.get(); print(asyncio.run(b.process('what time is it?', source='cli')))"
```

## Verification engine probe

```bash
python -c "from core.verification import VerificationEngine as V; \
  e = V(); print(e.verify_process('ollama'))"
```

## Knowledge graph probe

```bash
python -c "from core.knowledge_graph import KnowledgeGraph; \
  kg = KnowledgeGraph(); print(kg.query_relevant('user preferences', limit=5))"
```

## Scheduler health

```bash
python -c "from core.scheduler import RequestScheduler; \
  s = RequestScheduler(); print(s.metrics().summary(), 'depth=', s.queue_depth())"
```

## Linting / typing

```bash
# Project doesn't pin a strict toolchain yet, but these are the conventions
ruff check core/ skills/ voice/ router.py
ruff format core/ skills/ voice/ router.py --check
pyright core/ || true   # optional, advisory
```

## Git workflow

- Default branch: `v8.1-release`
- Push remote: `origin2`
- Never push to `main` unless explicitly asked. Open PRs from feature branches.

```bash
git -C /home/gamerx/aria status
git -C /home/gamerx/aria log --oneline -10
```
