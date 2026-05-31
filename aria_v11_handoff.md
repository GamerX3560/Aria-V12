# ARIA v11 Rebuild — Kiro & Claude 4.7 Handoff Document

Welcome, Claude 4.7 (Opus)! You are resuming work on **ARIA (Agentic Jarvis OS)**, a massive, production-grade autonomous operating system running locally on the user's desktop. 

The project has transitioned to **v11 (Ultimate Rebuild)**. The user wants to use your advanced reasoning, code comprehension, and planning capabilities within the Kiro IDE to finalize the remaining stages of the integration, fix outstanding bugs, and add self-improving prompt loops.

This handoff document is structured to give you a high-signal overview of what has been accomplished, the hard system constraints, and the direct path forward.

---

## 💻 Hardware Specs & Operating Constraints

You are running on a local personal machine with the following hardware specs. The system architecture **must respect these limits**:

| Component | Specification | Constraints / Notes |
|---|---|---|
| **CPU** | AMD Ryzen 5 3400G (4C/8T, 3.7GHz) | Host for background processes and lightweight NLP tasks |
| **RAM** | 16 GB DDR4 | Memory budget is tight; must prevent leaks and heavy background bloat |
| **GPU** | AMD Radeon RX 6600 (**8 GB VRAM**) | Enforces the **Single-Model Constraint**. We cannot run multiple LLMs concurrently |
| **OS** | Arch Linux | All tool-calling, path mapping, and desktop automation is Linux-centric |

### ⚠️ The Single-Model Constraint
With only 8 GB of VRAM shared with the desktop environment, you **cannot** run two LLMs at the same time without heavy VRAM thrashing and latency degradation. 
- **Model Selected:** `qwen3.5:4b` (3.4 GB GGUF running locally via Ollama).
- **Context Window:** Extended from `8192` to `16384` to accommodate tool invocation history and agent memory.
- **VRAM residency:** The model must remain resident in GPU memory to eliminate the cold-start loading latency of 5+ seconds.

---

## 🚀 GPU & Inference Optimization (Phase 0.5.0)

We applied system-level optimizations to Ollama to maximize performance on the AMD RX 6600:
1. **ROCm Offloading Override:** `HSA_OVERRIDE_GFX_VERSION=10.3.0` ensures the RX 6600 utilizes hardware ROCm acceleration properly.
2. **Flash Attention:** `OLLAMA_FLASH_ATTENTION=1` enables efficient key-value caching and reduces inference latency by ~9%.
3. **Infinite VRAM Keep-Alive:** `OLLAMA_KEEP_ALIVE=-1` forces Ollama to hold the model in VRAM indefinitely.

---

## 🛠️ What Has Been Implemented (Stage 0 & Stage 0.5 Completed)

We rebuilt the foundation of the OS to shift from fragile heuristics to a type-safe, validated, self-correcting agent loop.

### 1. Verification Engine (Anti-Hallucination Stack)
- **Module:** [verification.py](file:///home/gamerx/aria/core/verification.py)
- **Problem Solved:** LLM stating "I have opened the browser" without executing the command, or pretending a failed command succeeded.
- **Mechanism:** Implements deterministic verification checks:
  - **Process Verifier:** Queries `pgrep` after an app-launch intent to verify the process is alive.
  - **File Verifier:** Uses `os.path.exists()` and stats to verify file creation/edits.
  - **Service Verifier:** Runs `systemctl is-active` to verify background system daemon states.
  - **Circuit Breaker:** Tracks failures in a rolling window. If the same action fails 2 times within 60 seconds, it triggers a 5-minute cooldown to prevent infinite retry loops.

### 2. Priority Request Scheduler
- **Module:** [scheduler.py](file:///home/gamerx/aria/core/scheduler.py)
- **Problem Solved:** Multiple background daemons (e.g., mail polling, heartbeats) calling the local LLM at the same time, causing context contamination or service lockouts.
- **Mechanism:** Implements an `asyncio.PriorityQueue` wrapped in a `Semaphore(1)`:
  - Priority levels: `VOICE` (0, highest) > `USER_INPUT` (1) > `SERVICE` (2) > `BATCH` (3, lowest).
  - **Request Aging:** Increments a request's priority if it sits in the queue for too long, avoiding starvation.
  - **Request Coalescing:** Deduplicates identical pending requests (e.g., duplicate heartbeat triggers).
  - **Cascading Timeouts:** Times out queued requests if they exceed predefined bounds, freeing up queue capacity.

### 3. Structured Output & Formatting Guardrails
- **Module:** [structured_output.py](file:///home/gamerx/aria/core/structured_output.py)
- **Problem Solved:** 4B LLMs frequently output invalid JSON schemas, causing string-parsing failures.
- **Mechanism:** Patched the local Ollama client with `instructor`.
  - Defines strict Pydantic schemas for `IntentClassification`, `ToolCallSpec`, `ConversationFact`, and `TaskDecomposition`.
  - Automatically handles parsing errors and issues up to 3 retries against the LLM.
  - Mitigates Qwen3.5's thinking-mode token loops by setting `max_tokens=800` and prepending a custom `/no_think` instruction.

### 4. Tiered & Unified Memory Architecture
- **Knowledge Graph (Core Fact Store):** [knowledge_graph.py](file:///home/gamerx/aria/core/knowledge_graph.py)
  - SQLite entity-relationship schema.
  - Seeded with 18 entities and 17 edges representing user preferences, identity attributes, and system resources from [identity.yaml](file:///home/gamerx/aria/identity.yaml).
  - Supports graph querying to find contextually relevant facts.
- **Mem0 Integration:** [mem0_memory.py](file:///home/gamerx/aria/core/mem0_memory.py)
  - Configured with Qdrant and `nomic-embed-text` embeddings.
  - **Critical Finding:** Mem0's built-in, unconstrained prompt-based fact extraction fails on Qwen 4B.
  - **Selected Pattern:** We bypass Mem0's native extraction. Instead, we use `structured_output.py` to extract `ConversationFact` schemas, then save them as edges in our SQLite Knowledge Graph.
- **Context Compressor:** [context_compressor.py](file:///home/gamerx/aria/core/context_compressor.py)
  - Uses `LLMLingua-2` with a small, CPU-based BERT model.
  - Compresses verbose conversation histories by 3-5x with minimal semantic loss, conserving the 16K context window.

---

## 🧠 Brain v11 Orchestration Integration

The orchestration logic is located in [aria_brain.py](file:///home/gamerx/aria/core/aria_brain.py). We successfully upgraded it from v4 to v11:
- **Intent Routing:** Swapped out fragile regex matching. It now utilizes `structured_output.py` to classify user inputs into typed intents (e.g., `browser_task`, `file_operation`, `conversation`). Includes a fallback to legacy keyword checks if the parser fails.
- **Execution Grounding:** Modified the command runner to wrap all actions in the `verification_engine`. The brain receives validated system feedback rather than raw shell stdout.
- **Fact Harvesting:** At the end of a voice conversation turn, the brain calls the structured fact extractor and commits new insights directly to the SQLite knowledge graph.

---

## 📂 Git & Codebase State

The codebase is clean and fully committed:
- **Branch:** `v8.1-release` (representing the current active development target).
- **Remote Repo:** `origin2` pointing to [GamerX3560/Aria-V11](https://github.com/GamerX3560/Aria-V11.git).
- **Status:** All modifications are pushed, local working directory is completely clean.

---

## 📋 Remaining Tasks Checklist (For Claude 4.7 in Kiro)

Please follow this checklist to complete the integration and testing phase:

### 1. Finalize Brain Integration (Phase 1.2)
- [ ] **Context Compression Integration:** Wire `context_compressor.py` into [aria_brain.py](file:///home/gamerx/aria/core/aria_brain.py) to compress histories when the active context approaches 10,000 tokens.
- [ ] **Scheduler Integration:** Queue all LLM calls inside [aria_brain.py](file:///home/gamerx/aria/core/aria_brain.py) through the Priority Request Scheduler to enforce the `Semaphore(1)` limit.
- [ ] **KG System Prompt Injection:** Wire `knowledge_graph.query_relevant()` into the prompt assembly in [context_builder.py](file:///home/gamerx/aria/core/context_builder.py) to supply the model with dynamic user facts.
- [ ] **End-to-End Tests:** Verify the full flow (Telegram interface, voice paths, CLI execution) against the live Ollama daemon.

### 2. Voice Pipeline Upgrades (Phase 1.3)
- [ ] **Kokoro TTS:** Replace the existing engine in [voice/speaker.py](file:///home/gamerx/aria/voice/speaker.py) with Kokoro TTS running on CPU for zero VRAM impact.
- [ ] **faster-whisper STT:** Replace the current transcriber with `faster-whisper` (ROCm-enabled) using the `small` or `medium` model.
- [ ] **RealtimeSTT Wrapper:** Wrap speech-to-text with `RealtimeSTT` to handle real-time Voice Activity Detection (VAD) and prevent event-loop lockups.

### 3. AI Browser Agent (Phase 1.4)
- [ ] **Browser-Use Integration:** Replace the legacy browser skill with the `browser-use` framework. Integrate it into [core/browser_agent.py](file:///home/gamerx/aria/core/browser_agent.py) with custom plugins to interact with user sessions via Playwright.

### 4. Self-Optimization & Skill Evolution
- [ ] **DSPy Prompt Tuning:** Set up automatic logging of tool call responses and implement a tuning pipeline using DSPy's `BootstrapFewShot` and `MIPROv2` to continuously optimize system instructions.
- [ ] **GEPA-Inspired Self-Evolution:** Complete the skill evolutionary loop in [core/skill_evolver.py](file:///home/gamerx/aria/core/skill_evolver.py) to parse tool failures, reflect in natural language on the root causes, mutate system prompt snippets, and test the mutated prompts for success.

---

## 🔍 Key Files Reference List

To begin, read and examine these modules in the project workspace:
- **Core Orchestrator:** [core/aria_brain.py](file:///home/gamerx/aria/core/aria_brain.py) — Handles execution loops.
- **Pydantic Schemas:** [core/structured_output.py](file:///home/gamerx/aria/core/structured_output.py) — Controls tool and intent validation.
- **Task Scheduler:** [core/scheduler.py](file:///home/gamerx/aria/core/scheduler.py) — Enforces GPU resource sharing.
- **Verification Logic:** [core/verification.py](file:///home/gamerx/aria/core/verification.py) — Checks process, file, and command state.
- **Memory Graph:** [core/knowledge_graph.py](file:///home/gamerx/aria/core/knowledge_graph.py) — SQLite entity store.
- **Compression Tool:** [core/context_compressor.py](file:///home/gamerx/aria/core/context_compressor.py) — Performs prompt size reduction.
- **Project Guidelines:** [CLAUDE.md](file:///home/gamerx/aria/CLAUDE.md) — Contains instructions for testing and rules.

Best of luck! This is a state-of-the-art agent design. Your advanced logical routing and code refactoring skills will easily bring ARIA v11 to life.
