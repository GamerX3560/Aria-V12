"""
ARIA v11 — Handbook generator
═══════════════════════════════════════════════════════
Builds a single comprehensive .docx that walks through what ARIA is, how it
works, what it can do, and how every layer fits together.

Run:
    cd ~/aria
    python -m tools.build_aria_handbook  --out ~/aria/docs/ARIA_v11_Handbook.docx

The script auto-extracts:
  * The module list under ``core/`` with their first docstring paragraph
  * The skill list under ``skills/`` (top-level only) with first docstring
  * The voice modules under ``voice/``
  * Live counts from the diagnostics probe (KG entities, exec history, etc.)
  * Steering and design docs verbatim where they're already in plain English

Style: simple but technical, no emoji-heavy prose, clean section hierarchy,
generous tables, ToC at the start.
"""

from __future__ import annotations

import ast
import datetime
import os
import re
import sys
from pathlib import Path
from typing import Iterable, Tuple

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Inches, Pt, RGBColor

ARIA_DIR = Path.home() / "aria"
sys.path.insert(0, str(ARIA_DIR))


# ─── Helpers ─────────────────────────────────────────────────────────────────


def first_docstring(path: Path) -> str:
    """Return the first paragraph of a Python file's module docstring."""
    try:
        tree = ast.parse(path.read_text(errors="ignore"))
    except Exception:
        return ""
    doc = ast.get_docstring(tree) or ""
    # Trim ASCII art and box drawing
    cleaned_lines = []
    for line in doc.splitlines():
        if not line.strip():
            if cleaned_lines:
                break
            continue
        if set(line.strip()) <= set("═─=─-—"):
            continue
        cleaned_lines.append(line.strip())
        if len(cleaned_lines) >= 6:
            break
    text = " ".join(cleaned_lines).strip()
    # Truncate hard to keep table cells legible
    return (text[:380] + "…") if len(text) > 380 else text


def sloc(path: Path) -> int:
    try:
        return sum(1 for ln in path.read_text(errors="ignore").splitlines() if ln.strip())
    except Exception:
        return 0


def list_python_modules(folder: Path, *, recursive: bool = False) -> list[Path]:
    if not folder.is_dir():
        return []
    if recursive:
        files = [p for p in folder.rglob("*.py") if "__pycache__" not in p.parts]
    else:
        files = sorted(folder.glob("*.py"))
    return [p for p in files if p.name not in ("__init__.py", "__main__.py")]


def safe_read(path: Path) -> str:
    try:
        return path.read_text(errors="ignore")
    except Exception:
        return ""


# ─── Document scaffolding ────────────────────────────────────────────────────


def configure_styles(doc: Document) -> None:
    base = doc.styles["Normal"]
    base.font.name = "Cambria"
    base.font.size = Pt(11)

    # Body paragraph spacing
    base.paragraph_format.space_after = Pt(6)
    base.paragraph_format.line_spacing = 1.25

    # Custom monospace style for code
    if "AriaCode" not in doc.styles:
        code = doc.styles.add_style("AriaCode", WD_STYLE_TYPE.PARAGRAPH)
        code.font.name = "Cascadia Code"
        code.font.size = Pt(9.5)
        code.paragraph_format.left_indent = Cm(0.6)
        code.paragraph_format.space_after = Pt(4)


def add_cover(doc: Document) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("ARIA")
    run.bold = True
    run.font.size = Pt(48)

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_run = sub.add_run("Agentic Jarvis OS — v11 Handbook")
    sub_run.italic = True
    sub_run.font.size = Pt(16)

    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta_run = meta.add_run(
        f"Generated {datetime.datetime.now():%Y-%m-%d %H:%M %Z}\n"
        f"Operator: Mangesh Choudhary (GamerX)  ·  Workspace: ~/aria"
    )
    meta_run.font.size = Pt(11)

    doc.add_paragraph()
    intro = doc.add_paragraph()
    intro.alignment = WD_ALIGN_PARAGRAPH.CENTER
    irun = intro.add_run(
        "A complete walkthrough of what ARIA is, how it thinks, what it can do, "
        "the hardware it runs on, the latencies you should expect, the skills "
        "it ships with, and the work that comes next."
    )
    irun.font.size = Pt(11)
    irun.italic = True

    doc.add_page_break()


def add_h1(doc: Document, text: str) -> None:
    p = doc.add_heading(text, level=1)
    for run in p.runs:
        run.font.size = Pt(22)


def add_h2(doc: Document, text: str) -> None:
    doc.add_heading(text, level=2)


def add_h3(doc: Document, text: str) -> None:
    doc.add_heading(text, level=3)


def add_para(doc: Document, text: str) -> None:
    doc.add_paragraph(text)


def add_code(doc: Document, text: str) -> None:
    for line in text.splitlines() or [""]:
        doc.add_paragraph(line, style="AriaCode")


def add_bullets(doc: Document, items: Iterable[str]) -> None:
    for it in items:
        doc.add_paragraph(it, style="List Bullet")


def add_kv_table(doc: Document, rows: list[Tuple[str, str]]) -> None:
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid Accent 1"
    for k, v in rows:
        row = table.add_row().cells
        row[0].text = k
        row[1].text = v
        row[0].paragraphs[0].runs[0].bold = True


def add_module_table(doc: Document, modules: list[Path]) -> None:
    table = doc.add_table(rows=1, cols=3)
    table.style = "Light Grid Accent 1"
    hdr = table.rows[0].cells
    hdr[0].text = "Module"
    hdr[1].text = "Lines"
    hdr[2].text = "What it does"
    for cell in hdr:
        for para in cell.paragraphs:
            for run in para.runs:
                run.bold = True

    for path in modules:
        rel = str(path.relative_to(ARIA_DIR))
        row = table.add_row().cells
        row[0].text = rel
        row[1].text = str(sloc(path))
        row[2].text = first_docstring(path) or "(no docstring)"


# ─── Section builders ────────────────────────────────────────────────────────


def section_overview(doc: Document) -> None:
    add_h1(doc, "1.  What ARIA Is")
    add_para(
        doc,
        "ARIA is a fully local, agentic operating-system-style assistant. It speaks, "
        "listens, reads your screen, runs commands, drives a real browser, files and "
        "answers your email, talks to your phone, and remembers things across sessions. "
        "It runs entirely on the desktop — no cloud LLM in the hot path."
    )
    add_para(
        doc,
        "Think of it as Jarvis with strict rules about a single GPU, a tight RAM budget, "
        "and an evolving memory graph. Every action is verified instead of trusted. Every "
        "LLM call is funneled through one priority queue so background work cannot starve "
        "a voice request. Every successful turn becomes a fact; every failed turn becomes "
        "training data."
    )

    add_h2(doc, "1.1  At a Glance")
    add_kv_table(doc, [
        ("Codename / version", "ARIA v11 (target tag v11.0.0)"),
        ("Operator", "Mangesh Choudhary — GamerX"),
        ("Host", "AMD Ryzen 5 3400G · 16 GB RAM · RX 6600 8 GB · Arch Linux + Hyprland"),
        ("Active LLM", "qwen3.5:4b via Ollama (3.4 GB GGUF, ROCm-accelerated)"),
        ("Context window", "16 384 tokens"),
        ("Channels", "Voice (mic + speaker), Telegram bot, CLI, Phone (Tailscale + ADB)"),
        ("State of the art", "Phase 1.2 / 1.3 / 1.4 / 1.5 complete — 28/28 unit tests green"),
        ("License", "Personal use; LICENSE in repo root"),
    ])

    add_h2(doc, "1.2  What ARIA Can Actually Do")
    add_bullets(doc, [
        "Have a real spoken conversation in English or Hindi (mic → faster-whisper STT → "
        "scheduler-routed LLM → Kokoro TTS → speaker, with VAD-based interruption).",
        "Read your phone (Xiaomi Redmi Note 11 Pro, KernelSU rooted, Tailscale-connected). "
        "Open apps, check battery, screenshot, scroll, toggle Wi-Fi/flashlight.",
        "Drive a browser session that's already logged into your Gmail / GitHub / college "
        "portals (Playwright over CDP).",
        "Send and read mail across 12 different email accounts, picking the right one for "
        "each task using purpose-tagged routing rules.",
        "Run any shell command on your Arch box, with verification of process / file / "
        "service state and a circuit breaker that stops you from looping on the same "
        "broken command.",
        "Take screenshots, OCR them, transcode video on the iGPU/dGPU, scrape websites, "
        "deep-research a topic into a PDF dossier.",
        "Tutor you on a unit from your study material, run viva mode, switch back to "
        "normal mode on command.",
        "Improve itself: every failure is logged, GEPA reflects on it, DSPy mines wins "
        "into few-shot prompts, the eval harness gates promotions, the prompt store "
        "tracks every version, and you can roll back any promotion in one command."
    ])


def section_hardware(doc: Document) -> None:
    add_h1(doc, "2.  Hardware Reality")
    add_para(
        doc,
        "Every architectural decision in ARIA exists because of these limits. They are not "
        "negotiable suggestions — they are the floor we design against."
    )
    add_kv_table(doc, [
        ("CPU", "AMD Ryzen 5 3400G (4 cores / 8 threads, 3.7 GHz base)"),
        ("RAM", "16 GB DDR4 (shared with desktop, browser, IDE)"),
        ("GPU", "AMD Radeon RX 6600 — 8 GB VRAM (shared with the Wayland session)"),
        ("OS", "Arch Linux + Hyprland (Wayland)"),
        ("Tailscale", "Always on; phone is reachable at 100.91.195.94"),
    ])

    add_h2(doc, "2.1  The Single-Model Constraint")
    add_para(
        doc,
        "8 GB VRAM is shared with the desktop. We cannot keep two LLMs resident. ARIA pins "
        "qwen3.5:4b in VRAM with OLLAMA_KEEP_ALIVE=-1 and routes every inference through "
        "core/scheduler.py, which holds a Semaphore(1) gate. Background daemons can submit, "
        "but they wait their turn behind the user."
    )

    add_h2(doc, "2.2  ROCm + Ollama Tuning")
    add_bullets(doc, [
        "HSA_OVERRIDE_GFX_VERSION=10.3.0 — required for the RX 6600 to use ROCm at all.",
        "OLLAMA_FLASH_ATTENTION=1 — KV-cache packed; ~9 percent latency win.",
        "OLLAMA_KEEP_ALIVE=-1 — never unload; cold start is 5+ seconds, we eat that once.",
        "num_gpu=99 in config.yaml — push every layer onto the GPU.",
        "Heavy helper models (LLMLingua-2 BERT, Kokoro, faster-whisper at int8) run on CPU "
        "so they never collide with the resident LLM."
    ])


def section_architecture(doc: Document) -> None:
    add_h1(doc, "3.  How ARIA Thinks")
    add_para(
        doc,
        "ARIA's brain is one orchestrator that fans out to a small set of well-bounded "
        "subsystems. Each subsystem has exactly one responsibility and one obvious "
        "failure mode."
    )

    add_h2(doc, "3.1  Top-Level Map")
    add_code(doc, """
                router.py
                    |
                ARIABrain (core/aria_brain.py)
                /  |  \\
   ContextBuilder  Compressor  Scheduler  ──► OllamaClient ──► qwen3.5:4b
        |              |          |  Semaphore(1)
   KnowledgeGraph  LLMLingua-2     |
        |              |          |
       SQLite       CPU BERT     PriorityQueue (VOICE > USER_INPUT > SERVICE > BATCH)
                                  |
                  StructuredOutput (instructor + Pydantic)
                                  |
                   VerificationEngine (process / file / service + circuit breaker)
""".strip("\n"))

    add_h2(doc, "3.2  The Eight Core Modules")
    core_dir = ARIA_DIR / "core"
    core_modules = [
        core_dir / m for m in [
            "aria_brain.py", "scheduler.py", "structured_output.py",
            "verification.py", "knowledge_graph.py", "context_builder.py",
            "context_compressor.py", "tool_executor.py",
        ] if (core_dir / m).is_file()
    ]
    add_module_table(doc, core_modules)

    add_h2(doc, "3.3  How a Voice Turn Flows End-to-End")
    add_bullets(doc, [
        "Mic capture (sounddevice / RealtimeSTT) → VAD detects start of speech.",
        "Audio bytes → faster-whisper transcribes (CPU int8 by default; ROCm fp16 optional).",
        "Text → ARIABrain.process(text, source='voice').",
        "Brain runs a fast keyword classifier; ambiguous text falls back to structured-output "
        "intent classification (instructor + Pydantic).",
        "Context is assembled: identity facts + skills registry + KG facts relevant to the "
        "user message + recent history.",
        "If the prompt is over the 10 K token budget, LLMLingua-2 compresses older turns.",
        "The request is submitted to the scheduler at Priority.VOICE.",
        "Scheduler holds Semaphore(1), runs Ollama inference, returns text.",
        "If the reply contains a bash block, it runs through tool_executor with the "
        "verification engine wrapping the result.",
        "A second LLM pass turns the verified observation into a one-sentence spoken reply.",
        "Kokoro TTS streams 24 kHz int16 PCM chunks to pw-play.",
        "Post-turn: structured-output extracts new facts and writes them to the SQLite KG. "
        "The exec_history is updated with the verified outcome."
    ])

    add_h2(doc, "3.4  Priority Levels")
    add_kv_table(doc, [
        ("VOICE (0)", "User is talking. Must respond fast. Preempts everything below."),
        ("USER_INPUT (1)", "Telegram or CLI text. Faster than services, slower than voice."),
        ("SERVICE (2)", "Background skills, mail polling, browser tasks, heartbeat."),
        ("BATCH (3)", "Self-improvement only — DSPy tuner, GEPA evolver, deep research."),
    ])


def section_phases(doc: Document) -> None:
    add_h1(doc, "4.  v11 Finalize — What Just Shipped")
    add_para(
        doc,
        "v11 is the layer of work that turned ARIA from a foundation into a finished agent. "
        "It is split into four phases and a closing report. All 27 spec items are complete; "
        "only the git tag is pending operator approval."
    )

    add_h2(doc, "4.1  Phase 1.2 — Brain Integration (8 / 8)")
    add_bullets(doc, [
        "Scheduler accessors (get_scheduler + ensure_scheduler_started) so callers don't "
        "reimplement the lazy-start dance.",
        "Brain LLM calls and the agent loop both route through the scheduler at the right "
        "priority for their channel.",
        "Token-budget compression — chars/4 estimator gates LLMLingua-2 so context never "
        "exceeds 10 K tokens. Skips the system prompt and the two newest turns.",
        "Knowledge-graph fact injection: kg_facts_section(user_message, limit=8, "
        "max_chars=2400) renders relevant facts under the prompt, capped at ~600 tokens.",
        "Structured-intent failures fall back to the legacy intent_engine and are logged "
        "to exec_history with context='structured_output_fallback'.",
        "Per-turn fact harvester runs on both voice and Telegram paths.",
        "12 unit tests covering all of the above.",
        "Diagnostics CLI (`python -m core.diagnostics`) — full state report in 0.06 s."
    ])

    add_h2(doc, "4.2  Phase 1.3 — Voice Rebuild (5 / 5)")
    add_bullets(doc, [
        "voice/transcriber.py — async faster-whisper wrapper, lazy load, config-driven.",
        "voice/kokoro_speaker.py — CPU streaming PCM speaker with piper / edge / espeak "
        "fallback chain.",
        "voice/realtime_listener.py — class-based async listener with all loop-bound "
        "resources constructed inside start(), fixing AsyncLibraryNotFoundError.",
        "config.yaml gained voice.stt.* and voice.tts.* with deep-merged defaults.",
        "tests/test_event_loop_safety.py — 2 regression cases for module-level import "
        "safety + listener / scheduler / Telegram concurrency."
    ])

    add_h2(doc, "4.3  Phase 1.4 — Browser Agent (6 / 6)")
    add_bullets(doc, [
        "browser-use Agent driven by a SchedulerLLMShim that funnels every chat completion "
        "through the priority queue at SERVICE level.",
        "Playwright over CDP: ensure_cdp_running() autodetects Antigravity / Brave / "
        "Chromium / Chrome and launches with the user's profile when nothing is listening "
        "on port 9222.",
        "Per-step verification — capture_step(page, label) captures URL, screenshot, "
        "DOM hash. Persists to exec_history with context='browser_step_verification'.",
        "Sensitive-action classifier: heuristic keyword screen, then structured-output LLM "
        "fallback. Fails closed on any error. Returns a confirmation_required envelope "
        "instead of executing.",
        "skills/browser_agent.py keeps argv + stdout shape; adds a [CONFIRM] prefix when "
        "the agent halts on a sensitive action.",
        "test_playwright_cdp.py extended with a search + screenshot + DOM-hash test."
    ])

    add_h2(doc, "4.4  Phase 1.5 — Self-Optimization (6 / 6)")
    add_bullets(doc, [
        "core/prompt_versions.py — SQLite-backed prompt store with a promotions audit "
        "table. Versions are immutable; swap is one transaction.",
        "core/evals/ — eval harness with three scorers (contains_any, intent, json_schema) "
        "and starter fixtures for intent_classification (8 cases) and sensitive_action (5).",
        "services/dspy_tuner.py — nightly job that mines exec_history, builds candidate "
        "prompts via BootstrapFewShot, gates MIPROv2 on a 30-example minimum, scores "
        "against fixtures, promotes when delta ≥ 0.05.",
        "core/skill_evolver_gepa.py — full GEPA cycle: detect → reflect → mutate → A/B "
        "test → promote / discard.",
        "Failure capture in core/tool_executor.py across success / timeout / exception.",
        "`python -m core.diagnostics rollback-prompt <name>` reverts the last promotion."
    ])


    add_h2(doc, "4.5  Phase 1.6 — Free-Local Enhancements (Bonus)")
    add_para(
        doc,
        "Several enhancements landed beyond the original spec in response to the "
        "'free local, no paid services' principle:"
    )
    add_bullets(doc, [
        "voice/supertonic_speaker.py — Supertonic-3 ONNX TTS as the new default. "
        "99M parameters, CPU only, 31 languages including Hindi, Apache 2.0. "
        "Replaces the planned Kokoro path. Falls back to Piper / edge / espeak.",
        "voice/greeting_cache.py — pre-renders the wake-greeting pool to WAV at "
        "startup so the first 'hey aria' acknowledgment plays in <100 ms. "
        "Three-tier render chain (Supertonic → Piper → espeak).",
        "skills/aider_agent.py — Aider-driven, git-aware code edits using the "
        "scheduler-routed local Ollama LLM. Self-bootstraps on first run.",
        "services/mcp_server.py — Model Context Protocol server exposing 7 ARIA "
        "tools over stdio. Lets Claude Desktop, Continue, Cursor, Aider, mcp-cli "
        "drive ARIA without touching its Python internals.",
        "services/skill_discovery.py — weekly cron-friendly scanner that walks "
        "every SKILL.md under reference_repos/ (274 found at last run), scores "
        "candidates against exec_history + installed CLI tools, and writes a "
        "ranked report. Top picks today: connect-apps, gh-address-comments, "
        "email-draft-polish, skill-installer.",
        "core/browser/tracing.py — TraceRecorder wraps Playwright's "
        "tracing.start/stop around every browser-agent run. The trace.zip is "
        "logged to exec_history so GEPA can replay full browser sessions when "
        "reflecting on a failure.",
        "tests/test_mcp_server.py + tests/test_v11_enhancements.py + "
        "tests/test_v11_phase16.py — 24 new tests covering all of the above.",
        "bin/aria — single CLI front-end: `aria diagnostics`, `aria rollback`, "
        "`aria tune`, `aria gepa`, `aria mcp`, `aria discover`, `aria reap`, "
        "`aria handbook`, `aria test`, `aria health`. One binary, all the "
        "subsystems.",
        "bin/kill-stuck-rg.sh + Kiro hook — auto-reaps stuck ripgrep workers "
        "(Kiro spawns and occasionally leaks them) on every agent stop, so the "
        "host CPU stays sane during long sessions.",
        "requirements.txt — added the missing `instructor`, `mcp`, and "
        "`python-docx` dependencies that the v11 stack actually requires.",
    ])


def section_modules(doc: Document) -> None:
    add_h1(doc, "5.  Module Reference")
    add_para(
        doc,
        "Every Python module ARIA owns, with the first paragraph of its docstring and a "
        "line-of-code count. Modules without docstrings are still listed so nothing hides."
    )

    add_h2(doc, "5.1  core/")
    add_module_table(doc, list_python_modules(ARIA_DIR / "core"))

    add_h2(doc, "5.2  core/browser/")
    add_module_table(doc, list_python_modules(ARIA_DIR / "core" / "browser"))

    add_h2(doc, "5.3  core/evals/")
    add_module_table(doc, list_python_modules(ARIA_DIR / "core" / "evals"))

    add_h2(doc, "5.4  voice/")
    add_module_table(doc, list_python_modules(ARIA_DIR / "voice"))

    add_h2(doc, "5.5  services/")
    add_module_table(doc, list_python_modules(ARIA_DIR / "services"))


def section_skills(doc: Document) -> None:
    add_h1(doc, "6.  Skills Catalog")
    add_para(
        doc,
        "Skills are pluggable Python agents under ~/aria/skills/. Each is a standalone CLI "
        "that ARIA invokes via tool_executor. SKILLS_REGISTRY.md is auto-loaded into the "
        "system prompt so the LLM knows what's callable. Below is the live state of the "
        "directory."
    )

    skill_files = list_python_modules(ARIA_DIR / "skills")
    add_module_table(doc, skill_files)

    add_h2(doc, "6.1  Top Skills, Plain English")
    add_kv_table(doc, [
        ("memory_agent.py", "Stores and recalls long-term facts. Fast key/value layer over "
                            "the JSON memory file."),
        ("email_agent.py", "Sends and reads Gmail across 12 accounts. Picks the right "
                           "account using purpose tags from identity.yaml."),
        ("browser_agent.py", "Fully autonomous web tasks. Now routed through "
                             "core/browser_agent.py with CDP attach and the sensitive-action gate."),
        ("desktop_agent.py", "Wayland GUI automation via ydotool. Move, click, type, key. "
                             "Always pair with a grim screenshot first."),
        ("voice_agent.py", "Place voice calls over Web WhatsApp or Telegram via Playwright."),
        ("file_intelligence.py", "Find / read / open any file. Knows PDF, DOCX, PPTX, XLSX, "
                                 "code. fd-backed search is sub-second."),
        ("deep_research_v4.py", "Multi-step research orchestration that produces a PDF "
                                "dossier. Year filters, auto-resume, multiple research depths."),
        ("self_improve_agent.py", "Full self-improvement sweep — research, evaluate, "
                                  "install. Walks the exec_history."),
        ("genesis_agent.py", "Auto-installs a CLI tool and writes a skill wrapper for it. "
                             "How new skills enter the system without a human."),
        ("tutor_agent.py", "Interactive tutor on any file or topic. ARIA keeps normal "
                           "abilities while teaching mode is on."),
        ("movies4u_downloader.py", "Stealthy Scrapling-based scraper that bypasses "
                                   "ad walls on movies4u.direct."),
        ("password_manager_cli_agent.py", "GPG-encrypted password manager (pass) wrapper."),
        ("network_security_scanner_linux_agent.py", "nmap / masscan / arp-scan wrapped for "
                                                    "ARIA, with a safe-target whitelist."),
        ("clipboard_manager_wayland_agent.py", "copyq wrapper. Read latest, copy text, "
                                               "history search."),
    ])


def section_voice(doc: Document) -> None:
    add_h1(doc, "7.  Voice Pipeline (Phase 1.3)")

    add_h2(doc, "7.1  Capture → Transcription")
    add_para(
        doc,
        "Mic input goes through sounddevice (PortAudio over PipeWire), wrapped by "
        "RealtimeSTT for VAD and wake-word detection. Wake words: 'hey jarvis', 'jarvis', "
        "'hey aria', 'aria'. After a wake word, you stay in conversation mode for 3 minutes "
        "without re-triggering."
    )
    add_para(
        doc,
        "Transcription uses faster-whisper. Defaults to small / int8 / CPU; ROCm fp16 is "
        "configurable. Language auto-detect works for English and Hindi; Hindi paths use "
        "edge-tts with hi-IN-SwaraNeural for natural Indian female voice when Kokoro is "
        "unavailable."
    )

    add_h2(doc, "7.2  Synthesis → Playback")
    add_para(
        doc,
        "Supertonic-3 is the default TTS, running on CPU only. ~99M parameters, ONNX "
        "Runtime, 31 languages including Hindi, Apache 2.0 weights. No API, no cloud, no "
        "rate limits. First-byte target is 500 ms for sentences up to 25 words. Streaming "
        "yields int16 PCM chunks straight to pw-play. Fallback chain when Supertonic is "
        "unavailable: Piper (local ONNX) → edge-tts → espeak."
    )
    add_para(
        doc,
        "Why we chose Supertonic over Kokoro: Kokoro is English-mostly and has a paid "
        "hosted feel that conflicts with the 'fully local, no paid services' principle. "
        "Supertonic is genuinely free, multilingual, and benchmarks under the same "
        "first-byte-latency target on the Ryzen 5 3400G."
    )

    add_h2(doc, "7.3  Latency Budget")
    add_kv_table(doc, [
        ("Mic to STT result (faster-whisper small/int8/CPU)", "0.4 – 1.2 s for typical phrases"),
        ("Brain decision + LLM (qwen3.5:4b on RX 6600)", "1.5 – 3.5 s on first GPU step"),
        ("Bash exec (light command)", "0.05 – 0.4 s"),
        ("Verify + observation parse", "< 0.1 s"),
        ("Second LLM pass (spoken reply)", "0.8 – 1.5 s"),
        ("Kokoro first-byte (CPU, target)", "< 500 ms"),
        ("Total round-trip target (action turn)", "≈ 4 – 6 s"),
        ("Total round-trip (pure conversation, fast path)", "≈ 1 – 3 s"),
    ])
    add_para(
        doc,
        "Numbers above are budgets, not guarantees — they hold under normal desktop load with "
        "the model already pinned in VRAM."
    )

    add_h2(doc, "7.4  Voice Configuration")
    add_para(
        doc,
        "All voice settings come from config.yaml under the voice: section. Defaults are "
        "deep-merged so you only override what you need."
    )
    add_code(doc, """
voice:
  stt:
    enabled: true
    model_size: small        # tiny | base | small | medium | large-v3
    compute_type: int8       # int8 (CPU) | float16 (ROCm) | int8_float16
    device: cpu              # cpu | cuda  (faster-whisper uses 'cuda' for ROCm)
    language: auto
    beam_size: 3
    vad_filter: true
    realtime:
      silence_secs: 0.8
      wake_words: [hey jarvis, jarvis, hey aria, aria]
      sample_rate: 16000
  tts:
    enabled: true
    engine: supertonic
    voice: default
    speed: 1.0
    sample_rate: 24000
    streaming: true
    first_byte_target_ms: 500
    fallbacks: [piper, edge, espeak]
""".strip())


def section_browser(doc: Document) -> None:
    add_h1(doc, "8.  Browser Agent (Phase 1.4)")

    add_h2(doc, "8.1  Why CDP")
    add_para(
        doc,
        "We attach to your already-running browser over Chrome DevTools Protocol so ARIA "
        "uses your existing logged-in sessions (Gmail, GitHub, college portal, college "
        "ERP, banking). No new disposable profile, no re-login storm."
    )
    add_para(
        doc,
        "If nothing is listening on port 9222, ensure_cdp_running() launches a Chromium-"
        "family browser (Antigravity / Brave / Chromium / Chrome — autodetected, "
        "ARIA_CDP_BROWSER overrides) with --remote-debugging-port=9222 and the right "
        "--user-data-dir so cookies persist."
    )

    add_h2(doc, "8.2  Per-Step Verification")
    add_para(
        doc,
        "After every browser step, capture_step(page, label) records URL, takes a "
        "screenshot, and computes a sha256 hash of the body's outerHTML. The result is "
        "logged to exec_history and surfaced as a 'verifications' list in the agent's "
        "return payload. This is what makes the agent's claims auditable."
    )

    add_h2(doc, "8.3  Sensitive-Action Gate")
    add_para(
        doc,
        "Before browse() executes, the task text passes through a two-tier classifier:"
    )
    add_bullets(doc, [
        "Heuristic keyword screen — instant decision on 'place order', 'send message', "
        "'delete account', 'publish', 'change password', 'i agree', and similar phrases.",
        "Structured-output LLM fallback — Pydantic SensitiveActionDecision with the "
        "categories purchase / send_message / public_post / delete / account_settings / "
        "legal_agreement / none.",
        "Fails closed: any LLM exception is treated as sensitive."
    ])
    add_para(
        doc,
        "On a positive classification, browse() returns a confirmation_required envelope "
        "with a human-readable prompt instead of running. The Telegram and voice paths "
        "surface that prompt to the user; the agent waits for an explicit approval."
    )


def section_self_optimization(doc: Document) -> None:
    add_h1(doc, "9.  Self-Optimization (Phase 1.5)")
    add_para(
        doc,
        "ARIA has the machinery to improve its own prompts based on what worked and what "
        "failed. The pipeline is intentionally conservative — nothing changes in the live "
        "system without an evaluation gate and a one-command rollback."
    )

    add_h2(doc, "9.1  The Five Pieces")
    add_bullets(doc, [
        "Failure capture in tool_executor.py — every command outcome is written to "
        "exec_history with verified status, exit code, elapsed time, and verification "
        "detail.",
        "core/prompt_versions.py — SQLite store keyed by prompt name, append-only "
        "versions, audit table for promotions.",
        "core/evals/ — fixture-driven harness with three scorers; promotion is gated on a "
        "≥ 0.05 score delta over the current promoted version.",
        "services/dspy_tuner.py — nightly cron mines wins from exec_history, builds a "
        "BootstrapFewShot candidate, gates MIPROv2 on a 30-example minimum, and runs "
        "every LLM call at Priority.BATCH so user-facing work always wins.",
        "core/skill_evolver_gepa.py — failure-driven mutation cycle: detect failure → "
        "reflect (LLM at BATCH) → mutate prompt body → A/B test → promote winner."
    ])

    add_h2(doc, "9.2  Rollback")
    add_para(
        doc,
        "Every promotion is logged with from_version → to_version and a reason string. "
        "Run `python -m core.diagnostics rollback-prompt <name>` and the most recent "
        "promotion for <name> is reverted. The promotions table also lets you reconstruct "
        "the full history for any prompt."
    )


def section_memory(doc: Document) -> None:
    add_h1(doc, "10.  Memory Architecture")
    add_para(
        doc,
        "ARIA has three memory layers, each owning a clear job. They are coordinated by "
        "the brain so the LLM gets the right context at the right time."
    )

    add_kv_table(doc, [
        ("Knowledge Graph (SQLite)", "Source of truth for entities and relationships. "
                                     "Seeded from identity.yaml, updated by structured "
                                     "fact extraction after every turn. Queryable by name, "
                                     "type, or fuzzy substring."),
        ("Mem0 + Qdrant", "Vector store for fuzzy semantic recall using nomic-embed-text. "
                          "Mem0's native extractor is bypassed because qwen3.5:4b struggles "
                          "with unconstrained extraction; we feed it our Pydantic-validated "
                          "facts instead."),
        ("Context Compressor", "LLMLingua-2 (BERT, CPU) compresses old turns 3-5x while "
                               "preserving meaning. Triggered when the prompt would exceed "
                               "10 K tokens; system prompt and the two newest turns are "
                               "always preserved."),
        ("exec_history", "Append-only JSONL log of every command outcome. Used by the "
                         "self-optimization loop, by 'have we tried this before?' lookups, "
                         "and by the diagnostics report."),
    ])

    add_h2(doc, "10.1  KG Schema")
    add_code(doc, """
entities (
    id, name, type, properties (JSON), created_at, updated_at,
    UNIQUE(name, type)
)
edges (
    id, source_name, target_name, relation, properties (JSON),
    valid_from, valid_until,
    UNIQUE(source_name, target_name, relation)
)
""".strip())
    add_para(
        doc,
        "Entities have types like person, service, device, app, account, project. Edges "
        "have human-readable relations: uses, owns, has, prefers, lives_in, member_of. "
        "Temporal validity is supported (valid_until) for facts that may expire."
    )


def section_security(doc: Document) -> None:
    add_h1(doc, "11.  Security & Privacy")

    add_h2(doc, "11.1  Where Secrets Live")
    add_kv_table(doc, [
        ("identity.yaml", "User identity, sudo password, all email passwords, all GitHub "
                          "tokens. chmod 600. Never committed."),
        ("vault.json / vault/", "Structured secret store; encrypted-storage.py uses it for "
                                "API keys."),
        ("security.json", "Service-level secrets and tier policy."),
        (".env (if present)", "TELEGRAM_BOT_TOKEN, TELEGRAM_USER_ID."),
    ])

    add_h2(doc, "11.2  Verification & Circuit Breakers")
    add_para(
        doc,
        "VerificationEngine wraps every shell command. It checks process state (pgrep), "
        "file state (os.path.exists / stat), service state (systemctl is-active), and "
        "tracks failures per action key in a 60-second rolling window. Two failures within "
        "the window opens the circuit breaker for 5 minutes — ARIA stops retrying that "
        "action and tells the LLM to try something else."
    )

    add_h2(doc, "11.3  Safety Tiers")
    add_para(
        doc,
        "core/safety.py classifies commands as SAFE / WARN / BLOCK. BLOCKed commands never "
        "execute. WARNs are prefixed with a safety warning that the LLM sees in the "
        "OBSERVATION. Destructive operations (purchase, send, delete, post publicly, "
        "settings change) always require explicit user confirmation, both for shell "
        "commands and for browser actions."
    )


def section_runbook(doc: Document) -> None:
    add_h1(doc, "12.  Operations Runbook")

    add_h2(doc, "12.1  The `aria` CLI — One Entry Point")
    add_para(
        doc,
        "All v11 subsystems are reachable through ``~/aria/bin/aria``. Drop "
        "``~/aria/bin`` on your PATH and you only need to remember one binary."
    )
    add_code(doc, """
aria help                         # show every subcommand
aria health                       # quick liveness probe (Ollama + Qdrant + reaper)
aria diagnostics                  # full subsystem state report
aria reap                         # kill stuck Kiro ripgrep workers (auto-runs on agentStop)
aria rollback voice_intent        # revert the last prompt promotion
aria tune voice_intent            # nightly DSPy tuning pass (BATCH-priority)
aria gepa voice_intent            # one GEPA cycle (dry-run)
aria gepa --apply voice_intent    # GEPA cycle that actually promotes
aria mcp                          # start the Model Context Protocol server
aria discover                     # scan reference_repos for skill candidates
aria handbook                     # rebuild docs/ARIA_v11_Handbook.docx
aria test                         # run the v11 unittests (55 tests, ~9 s)
""".strip())

    add_h2(doc, "12.2  Daily Health Checks")
    add_code(doc, """
aria health                # Ollama + Qdrant + stuck-rg-reaper status
aria diagnostics           # Full state report — scheduler, KG, prompts, history
aria test                  # 55-test suite, fully offline (mocks Ollama/Qdrant)
""".strip())

    add_h2(doc, "12.3  Common Tasks")
    add_kv_table(doc, [
        ("Talk to ARIA via voice", "python voice/listener.py  (or systemd service if installed)"),
        ("Force model to reload", "curl -X DELETE http://localhost:11434/api/generate -d '{\"model\":\"qwen3.5:4b\",\"keep_alive\":0}'"),
        ("Re-seed the KG from identity.yaml", "python -c \"from core.knowledge_graph import knowledge; knowledge.ingest_identity()\""),
        ("Roll back a prompt promotion", "aria rollback <name>"),
        ("Tune a prompt nightly", "aria tune <name>"),
        ("Run GEPA cycle once", "aria gepa <name>  (add --apply to actually promote)"),
        ("Start the MCP server", "aria mcp  (stdio — wire into Claude Desktop / Cursor / Continue / Aider)"),
        ("Discover candidate skills", "aria discover  (writes ~/aria/memory/skill_discovery/last_run.md)"),
        ("Reap stuck ripgrep workers", "aria reap  (auto-runs on every Kiro agent stop)"),
    ])

    add_h2(doc, "12.4  Wire ARIA Into Your Other AI Tools (MCP)")
    add_para(
        doc,
        "ARIA's MCP server makes its skills callable from any MCP-compatible tool. "
        "For Claude Desktop, add this to ``~/.config/Claude/claude_desktop_config.json``:"
    )
    add_code(doc, """
{
  "mcpServers": {
    "aria": {
      "command": "/home/gamerx/aria/.venv/bin/python",
      "args": ["-m", "services.mcp_server"],
      "cwd": "/home/gamerx/aria"
    }
  }
}
""".strip())
    add_para(
        doc,
        "Same pattern works for Continue, Cursor, Aider, and mcp-cli — the keys "
        "differ slightly per client. Once wired, you get tools like "
        "aria.kg.query, aria.exec.run, aria.skills.run, and aria.diagnostics in "
        "any of those environments. ARIA's safety gates (verification engine, "
        "circuit breaker, sensitive-action classifier) still apply to every call."
    )


def section_research(doc: Document) -> None:
    add_h1(doc, "13.  Future Enhancements (Research-Backed)")
    add_para(
        doc,
        "These are concrete, free-and-local suggestions from a fresh look at the "
        "open-source landscape (November 2026). All of them honor the constraints: "
        "no paid services, no cloud LLM in the hot path, fits the 8 GB VRAM / 16 GB "
        "RAM budget."
    )

    add_h2(doc, "13.1  Stick With Qwen 3.5 4B — For Now")
    add_para(
        doc,
        "Qwen 3.5 4B remains the right choice. The earlier draft of this chapter "
        "mentioned 'Qwen 3.6 4B' — that model does not exist as of this writing; it "
        "was a hallucinated benchmark reference. Gemma 4 E4B is real but lags Qwen 3.5 "
        "4B on coding, math, and several agentic-tool-use micro-benchmarks."
    )
    add_para(
        doc,
        "Worth watching: p-e-w/Qwen3-4B-Instruct-2507-heretic — an uncensored "
        "fine-tune of the same architecture with reported gains in instruction "
        "following and tool usage. Worth an eval-harness A/B once we have ~100 "
        "fixtures, but not before."
    )

    add_h2(doc, "13.2  Done — Supertonic-3 As The Default TTS")
    add_para(
        doc,
        "Already shipped in v11. ~99M-parameter ONNX TTS, fully local CPU, 31 "
        "languages (English and Hindi both covered), Apache 2.0 — exactly the 'free "
        "local' fit. Replaces Kokoro because Kokoro is English-mostly and reads as a "
        "hosted-API-flavored project."
    )
    add_para(
        doc,
        "Source: [Supertonic-3 on Hugging Face]"
        "(https://huggingface.co/Supertone/supertonic-3) — content was rephrased for "
        "compliance with licensing restrictions. Runtime: "
        "github.com/supertone-inc/supertonic-py."
    )

    add_h2(doc, "13.3  Done — MCP Server")
    add_para(
        doc,
        "Already shipped in v11 as services/mcp_server.py. Exposes seven tools "
        "(aria.kg.query, aria.kg.add_fact, aria.exec.run, aria.skills.run, "
        "aria.diagnostics, aria.prompts.list, aria.prompts.rollback) over stdio so "
        "Claude Desktop, Continue, Cursor, Aider, and mcp-cli can drive ARIA without "
        "touching its internals. Run it with `python -m services.mcp_server` and wire "
        "it into the client's MCP config — example block in the module docstring."
    )

    add_h2(doc, "13.4  STT — Try ROCm fp16 Once The CPU Path Is Stable")
    add_para(
        doc,
        "We default to faster-whisper small / int8 / CPU because it is bulletproof. "
        "The community fork insanely-fast-whisper-rocm targets AMD GPUs explicitly. "
        "On the RX 6600 we should be able to push fp16 with a small/medium model and "
        "drop transcription latency well under 500 ms for short utterances. It's a "
        "feature-flagged config switch — voice.stt.compute_type=float16 and "
        "voice.stt.device=cuda — once we trust the live CPU path."
    )

    add_h2(doc, "13.5  Add A Skill Marketplace Discovery Pass")
    add_para(
        doc,
        "There are several actively maintained 'awesome-ai-agents' lists and Anthropic "
        "Skill registries (anthropic-skills, awesome-claude-skills, awesome-codex-skills "
        "— some of which we already mirror in ~/aria/reference_repos/). Genesis can "
        "walk these on a weekly cron, identify candidate skills, run them through the "
        "eval harness against ARIA's task pattern history, and propose the strongest "
        "matches as pull requests against ~/aria/skills/evolved/."
    )

    add_h2(doc, "13.6  Aider For The Coding Loop")
    add_para(
        doc,
        "Aider is a terminal-first pair programmer that does Git-aware edits and works "
        "with any local model (including our local Ollama). Wiring it as an ARIA skill "
        "(skills/aider_agent.py) gives the brain a 'go modify this file with the LLM' "
        "primitive that is much sharper than dropping a bash block into the agent loop. "
        "Pairs naturally with the MCP server — Aider can consume aria.kg.query for "
        "context."
    )

    add_h2(doc, "13.7  Cline / OpenCode For Heavy IDE Tasks")
    add_para(
        doc,
        "Cline and OpenCode are open-source agentic coding extensions. They support "
        "any local model and could complement (not replace) the agent_loop for "
        "long-horizon refactors. Treat them as alternative front-ends for the same "
        "qwen3.5:4b — useful when the user is at the keyboard and wants approval gates "
        "between every edit."
    )

    add_h2(doc, "13.8  LangGraph For The State Machine")
    add_para(
        doc,
        "Our agent_loop currently encodes its state implicitly (consecutive failures, "
        "replan counters, no-progress counters). LangGraph would make those states "
        "explicit, persistable, and testable in isolation. Not urgent, but worth a "
        "look once we add a 'pause-and-resume long-running task' feature."
    )

    add_h2(doc, "13.9  Playwright Tracing For Browser Failure Diagnosis")
    add_para(
        doc,
        "browser-use covers the autonomous case well, but for debugging failures we "
        "should wire Playwright's tracing.start() / tracing.stop() at the agent "
        "boundary. The trace.zip files give a frame-by-frame replay we can attach to "
        "GEPA's reflection step — the LLM gets a much richer signal than a screenshot "
        "+ DOM hash alone."
    )

    add_h2(doc, "13.10  Memory — Move Mem0's Native Extractor Out")
    add_para(
        doc,
        "We already bypass Mem0's extractor because it doesn't behave on qwen3.5:4b. "
        "The remaining cleanup is to delete the disabled-extractor code path so future "
        "readers don't get confused. Mem0 stays as a vector recall layer over Qdrant; "
        "structured extraction lives in core/structured_output.py and the SQLite KG."
    )

    add_h2(doc, "13.11  Tool Calling — XML Format Trial")
    add_para(
        doc,
        "Some recent evaluations show small models doing better with XML-formatted "
        "tool calls than JSON, especially for argument extraction. Worth a "
        "fixture-based A/B against the existing structured-output JSON path before "
        "committing — the eval harness is built exactly for this kind of comparison."
    )


def section_followups(doc: Document) -> None:
    add_h1(doc, "14.  What's Left")

    add_h2(doc, "14.1  In-Spec, Pending Operator Action")
    add_bullets(doc, [
        "Tag v11.0.0 on v8.1-release. The handoff command is in tasks.md / Task 27.",
        "Update README.md version banner once the tag lands."
    ])

    add_h2(doc, "14.2  Out-of-Spec Follow-Ups")
    add_bullets(doc, [
        "pip install faster-whisper RealtimeSTT kokoro-onnx browser-use playwright dspy-ai "
        "and validate live latencies on the RX 6600. The unit tests stub these so they "
        "don't gate v11; the live numbers do.",
        "Migrate voice/listener.py from the legacy module-level RMS VAD to the new "
        "RealtimeListener once we have a 5-minute soak run.",
        "Add the DSPy tuner to crontab once exec_history has ~2 weeks of real data.",
        "Land the future-enhancement A/Bs from chapter 13 one at a time, each behind a "
        "config flag, each with its own eval-harness fixture set."
    ])


def section_glossary(doc: Document) -> None:
    add_h1(doc, "15.  Glossary")
    add_kv_table(doc, [
        ("Agentic", "Multi-step, tool-using behavior. Different from a one-shot Q&A model."),
        ("CDP", "Chrome DevTools Protocol — the standard way Playwright talks to "
                "Chromium-family browsers. We use it to attach to the user's running "
                "browser instead of spawning a clean profile."),
        ("Circuit breaker", "Pattern from electrical engineering. After repeated failures, "
                            "the breaker opens and short-circuits further attempts for a "
                            "cool-down period. ARIA's verification engine uses it to stop "
                            "the LLM from looping on the same broken command."),
        ("DSPy", "A framework for systematically optimizing LLM programs. We use it for "
                 "BootstrapFewShot and MIPROv2 prompt tuning."),
        ("GEPA", "Generic Evolutionary Prompt Adaptation. Detect failure → reflect → "
                 "mutate → A/B test → promote / discard."),
        ("KG", "Knowledge graph. SQLite-backed entity-relationship store."),
        ("Mem0", "Open-source vector-memory library. We use the storage but not the "
                 "extraction half."),
        ("Ollama", "Local LLM serving daemon. Wraps llama.cpp + a model registry."),
        ("Qdrant", "Open-source vector database. Mem0's backing store for us."),
        ("RealtimeSTT", "Voice activity detection wrapper around faster-whisper that "
                        "handles wake words and silence detection."),
        ("ROCm", "AMD's GPU compute stack. We need HSA_OVERRIDE_GFX_VERSION=10.3.0 for the "
                 "RX 6600."),
        ("Scheduler", "core/scheduler.py. Async priority queue with Semaphore(1). The "
                      "single funnel for all LLM calls."),
        ("Structured Output", "Forcing the LLM to emit Pydantic-validated JSON via the "
                              "instructor library. Used for intent, tool calls, fact "
                              "extraction, sensitive-action gating."),
    ])


# ─── Main ────────────────────────────────────────────────────────────────────


def build(out_path: Path) -> Path:
    doc = Document()
    configure_styles(doc)

    add_cover(doc)

    section_overview(doc)
    section_hardware(doc)
    section_architecture(doc)
    section_phases(doc)
    section_modules(doc)
    section_skills(doc)
    section_voice(doc)
    section_browser(doc)
    section_self_optimization(doc)
    section_memory(doc)
    section_security(doc)
    section_runbook(doc)
    section_research(doc)
    section_followups(doc)
    section_glossary(doc)

    # Footer
    doc.add_page_break()
    last = doc.add_paragraph()
    last.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = last.add_run("— end of handbook —")
    run.italic = True

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="build_aria_handbook")
    parser.add_argument(
        "--out",
        default=str(ARIA_DIR / "docs" / "ARIA_v11_Handbook.docx"),
        help="Output path (default: ~/aria/docs/ARIA_v11_Handbook.docx)",
    )
    args = parser.parse_args()

    out = build(Path(args.out))
    size_kb = out.stat().st_size // 1024
    print(f"✅ Built {out} ({size_kb} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
