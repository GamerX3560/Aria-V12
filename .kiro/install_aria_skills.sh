#!/bin/bash
# Install curated skills for ARIA v11 Kiro session
set -e

SRC="$HOME/.agents/skills"
DST="$HOME/.kiro/skills"

# Curated skill list — directly relevant to ARIA v11's tech stack and remaining tasks
SKILLS=(
  # --- Meta / discipline (always-on guardrails) ---
  systematic-debugging
  verification-before-completion
  test-driven-development
  writing-plans
  executing-plans
  brainstorming
  using-superpowers
  context-agent
  skill-creator
  dispatching-parallel-agents
  concise-planning

  # --- Python / async / quality ---
  async-python-patterns
  python-testing-patterns
  fastapi-pro

  # --- Local LLMs, structured output, prompt tuning ---
  local-llm-expert
  llm-structured-output
  llm-prompt-optimizer
  llm-evaluation
  llm-app-patterns
  llm-application-dev-prompt-optimize

  # --- Agent design, memory, orchestration ---
  agent-orchestrator
  agent-memory-systems
  agent-tool-builder
  ai-agent-development
  ai-agents-architectg workers (332% and 259%). Hook should have caught these but they spawned
  autonomous-agent-patterns
  hierarchical-agent-memory
  embedding-strategies
  langgraph

  # --- Voice / browser / observability ---
  playwright-skill
  browser-automation
  observability-engineer
  error-debugging-error-trace
  debugging-toolkit-smart-debug

  # --- Browser, web research, scraping (added for ARIA browser+research surface) ---
  computer-use-agents
  webapp-testing
  web-scraper
  firecrawl-scraper
  exa-search
  tavily-web
  search-specialist
  deep-research
)

linked=0
skipped=0
missing=()

for skill in "${SKILLS[@]}"; do
  if [ -d "$SRC/$skill" ]; then
    if [ -e "$DST/$skill" ]; then
      skipped=$((skipped+1))
    else
      ln -s "$SRC/$skill" "$DST/$skill"
      linked=$((linked+1))
    fi
  else
    missing+=("$skill")
  fi
done

echo "Linked: $linked"
echo "Skipped (already present): $skipped"
echo "Missing: ${#missing[@]}"
if [ ${#missing[@]} -gt 0 ]; then
  printf '  - %s\n' "${missing[@]}"
fi
echo "---"
echo "Installed in $DST:"
ls "$DST" | sort
