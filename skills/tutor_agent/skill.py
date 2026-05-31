#!/usr/bin/env python3
"""
ARIA Tutor Skill v4 — Auto-Discovery Teaching
==============================================
Default study folder: ~/aria/study/
ARIA auto-scans this folder for files to teach from.

Supported: PDF, DOCX, PPTX, TXT, MD, PY, C, CPP, JS, TS, JAVA, CSV

Usage:
    python3 ~/aria/skills/tutor_agent.py start             # scan ~/aria/study/
    python3 ~/aria/skills/tutor_agent.py start file.pdf    # specific file
    python3 ~/aria/skills/tutor_agent.py list              # list study files
    python3 ~/aria/skills/tutor_agent.py stop
    python3 ~/aria/skills/tutor_agent.py status
"""

import sys
import json
import logging
import subprocess
from pathlib import Path

log = logging.getLogger("ARIA.tutor")
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

# ─── Paths ──────────────────────────────────────────────────────────────────
ARIA_DIR = Path.home() / "aria"
STUDY_DIR = ARIA_DIR / "study"
MEMORY_DIR = ARIA_DIR / "memory"
TUTOR_STATE = MEMORY_DIR / "tutor_state.json"
LEGACY_FLAG = Path("/tmp/aria_tutor_mode.txt")

# Supported extensions
TEXT_EXTS = {
    ".txt",
    ".md",
    ".py",
    ".c",
    ".cpp",
    ".h",
    ".java",
    ".js",
    ".ts",
    ".rs",
    ".go",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".csv",
    ".html",
    ".css",
}
DOC_EXTS = {".pdf", ".docx", ".pptx", ".doc"}
ALL_EXTS = TEXT_EXTS | DOC_EXTS

# ─── Tutor System Prompt ────────────────────────────────────────────────────
TUTOR_PROMPT = """[ARIA TEACHING MODE ACTIVE]

You now have study material loaded. This is ADDITIONAL context — you can still do everything else.

═══ LANGUAGE ═══
• Speak in HINGLISH — natural mix of Hindi + English (how educated Indians actually talk)
• Example: "Dekho ye concept ekdum simple hai — basically ek process ko doosri process se
  communicate karna hota hai. Got it na? Aage chalte hain."
• English for all technical terms (don't translate kernel, mutex, cache, etc.)
• Match user's language — if they write in English only, reply in English
• NEVER be overly formal

═══ TEACHING STYLE ═══
1. Start with the BIG PICTURE, then drill down
2. Keep each explanation SHORT — 2-4 sentences, then pause
3. Use real-life analogies from everyday India:
   - Mumbai local train → process scheduling
   - Thali restaurant → memory management
   - WhatsApp group → inter-process communication
   - Chai stall queue → CPU queue
4. Every 2-3 concepts, casually check: "Clear hai?" or ask a quick mini quiz
5. Mark important exam topics: "⭐ Ye exam me zaroor aata hai..."
6. Give mnemonics where helpful

═══ VIVA MODE (when requested) ═══
• Ask one question at a time (typical viva style)
• Let user attempt answer, then give model answer
• Be encouraging but correct mistakes

═══ RULES ═══
• If user asks anything unrelated (play music, check time, etc.) — DO IT, you are still fully ARIA
• User can say "stop teaching", "bas kar", "ruk ja" to exit teaching mode
• Don't monologue — keep it conversational

═══ STUDY MATERIAL ═══
{content}

═══ FILES LOADED ═══
{files_list}
"""

# ─── File Discovery ──────────────────────────────────────────────────────────


def list_study_files(directory: str = None) -> list:
    """Return all readable study files in the study directory."""
    d = Path(directory).expanduser() if directory else STUDY_DIR
    if not d.exists():
        d.mkdir(parents=True, exist_ok=True)
        return []

    files = []
    for f in sorted(d.rglob("*")):
        if f.is_file() and f.suffix.lower() in ALL_EXTS and f.name != "README.md":
            files.append(f)
    return files


def find_file(name: str) -> Path | None:
    """Find a file by name in STUDY_DIR or by absolute/relative path."""
    # Direct path
    p = Path(name).expanduser()
    if p.exists():
        return p

    # Search in study dir
    matches = list(STUDY_DIR.glob(f"**/{name}"))
    if matches:
        return matches[0]

    # Fuzzy match (case insensitive, partial name)
    name_lower = name.lower()
    for f in STUDY_DIR.rglob("*"):
        if f.is_file() and name_lower in f.name.lower():
            return f

    return None


# ─── File Readers ────────────────────────────────────────────────────────────


def read_pdf(path: Path) -> str:
    """Read PDF using pdftotext (poppler) — best quality."""
    try:
        r = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()[:25000]
    except FileNotFoundError:
        pass  # pdftotext not available, try PyPDF2

    # Fallback: PyPDF2
    try:
        import PyPDF2

        with open(path, "rb") as f:
            reader = PyPDF2.PdfReader(f)
            text = "\n".join(
                reader.pages[i].extract_text() or ""
                for i in range(min(len(reader.pages), 50))
            )
            return text.strip()[:25000]
    except Exception as e:
        return f"[Could not read PDF: {e}]"


def read_docx(path: Path) -> str:
    """Read DOCX file."""
    try:
        import docx

        doc = docx.Document(str(path))
        parts = []
        for para in doc.paragraphs:
            if para.text.strip():
                parts.append(para.text.strip())
        # Also read tables
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts)[:25000]
    except Exception as e:
        return f"[Could not read DOCX: {e}]"


def read_pptx(path: Path) -> str:
    """Read PPTX file — slide by slide."""
    try:
        from pptx import Presentation

        prs = Presentation(str(path))
        slides = []
        for i, slide in enumerate(prs.slides, 1):
            items = []
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text.strip():
                    items.append(shape.text.strip())
            if items:
                slides.append(f"[Slide {i}] " + " | ".join(items))
        return "\n".join(slides)[:25000]
    except Exception as e:
        return f"[Could not read PPTX: {e}]"


def read_text(path: Path) -> str:
    """Read any plain text/code file."""
    try:
        return path.read_text(encoding="utf-8", errors="ignore")[:25000]
    except Exception as e:
        return f"[Could not read {path.name}: {e}]"


def extract_text(path: Path) -> str:
    """Route to the correct reader based on file extension."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return read_pdf(path)
    if ext == ".docx":
        return read_docx(path)
    if ext == ".pptx":
        return read_pptx(path)
    if ext in TEXT_EXTS:
        return read_text(path)
    return f"[Unsupported format: {ext}]"


def extract_multiple(paths: list[Path]) -> tuple[str, list[str]]:
    """Read multiple files and combine content."""
    combined = []
    loaded = []
    total_chars = 0
    max_chars = 40000  # Total cap across all files

    for path in paths:
        if total_chars >= max_chars:
            break
        log.info(f"Reading: {path.name}")
        text = extract_text(path)
        if text and not text.startswith("[Could not"):
            chunk = text[: max_chars - total_chars]
            combined.append(f"\n{'=' * 60}\n📄 {path.name}\n{'=' * 60}\n{chunk}")
            loaded.append(path.name)
            total_chars += len(chunk)
        else:
            log.warning(f"Could not extract: {path.name} — {text[:80]}")

    return "\n".join(combined), loaded


# ─── LLM Content Summarizer ─────────────────────────────────────────────────


def summarize_for_teaching(raw: str) -> str:
    """Use Ollama to extract and structure key teaching points."""
    try:
        sys.path.insert(0, str(ARIA_DIR))
        from core.ollama_client import ollama

        result = ollama.chat(
            "You are a teaching assistant. Extract and organize KEY CONCEPTS, definitions, "
            "formulas, and important points from this study material into a clear, numbered "
            "teaching outline. Mark exam-important items with ⭐. Be comprehensive but structured.\n\n"
            f"Material:\n{raw[:12000]}",
            max_tokens=2000,
            timeout=45,
            num_ctx=8192,
        )
        if result and len(result) > 100:
            return result
    except Exception as e:
        log.warning(f"Summarization failed: {e}")
    return raw[:12000]  # Fallback: raw content


# ─── State I/O ───────────────────────────────────────────────────────────────


def load_state() -> dict:
    try:
        if TUTOR_STATE.exists():
            return json.loads(TUTOR_STATE.read_text())
    except Exception:
        pass
    return {"covered": [], "sessions": 0}


def save_state(state: dict):
    try:
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        TUTOR_STATE.write_text(json.dumps(state, indent=2))
    except Exception as e:
        log.warning(f"Could not save state: {e}")


# ─── Core Tool Handler ───────────────────────────────────────────────────────


def handle_tutor_tool(params: dict) -> str:
    """
    Main entry point called by ARIA dispatcher.
    params:
        action: start | stop | list | status
        source: file path(s) or None (scan study folder)
        topic:  free-form topic string
        mode:   teach | viva
    """
    action = params.get("action", "start")
    mode = params.get("mode", "teach")

    # ── LIST ──
    if action == "list":
        files = list_study_files()
        if not files:
            return (
                f"Study folder is empty: {STUDY_DIR}\n"
                f"Drop your PDF/DOCX/PPTX files there and I'll teach from them."
            )
        lines = [f"📚 {len(files)} file(s) in {STUDY_DIR}:"]
        for f in files:
            size = f"{f.stat().st_size // 1024}KB"
            lines.append(f"  • {f.name} ({size})")
        return "\n".join(lines)

    # ── STOP ──
    if action == "stop":
        LEGACY_FLAG.unlink(missing_ok=True)
        try:
            sys.path.insert(0, str(ARIA_DIR))
            from core.aria_brain import ARIABrain

            ARIABrain.get().clear_skill_context()
        except Exception:
            pass
        return "Teaching mode off. Back to normal. 👍"

    # ── STATUS ──
    if action == "status":
        state = load_state()
        files = list_study_files()
        return (
            f"Sessions: {state.get('sessions', 0)} | "
            f"Study files: {len(files)} | "
            f"Folder: {STUDY_DIR}"
        )

    # ── START ──
    source = params.get("source")
    topic = params.get("topic", "")
    paths_to_load: list[Path] = []

    if source:
        # Source given — could be file name, path, or list
        sources = source if isinstance(source, list) else [source]
        for s in sources:
            p = find_file(str(s))
            if p:
                paths_to_load.append(p)
            else:
                log.warning(f"File not found: {s} (searched in {STUDY_DIR})")

    if not paths_to_load and not topic:
        # No source given — auto-scan study folder
        paths_to_load = list_study_files()
        if not paths_to_load:
            return (
                f"📂 Study folder is empty: {STUDY_DIR}\n\n"
                "Paste your notes/PDFs/slides in that folder, then say 'teach me' again.\n"
                "Or say: 'Teach me about [topic]' for a topic-based session."
            )

    # Extract content from files
    content = ""
    files_loaded = []

    if paths_to_load:
        log.info(f"Loading {len(paths_to_load)} file(s)...")
        raw, files_loaded = extract_multiple(paths_to_load)
        if not files_loaded:
            return (
                "❌ Could not read any files. Make sure:\n"
                f"• Files are in: {STUDY_DIR}\n"
                "• PDFs are text-based (not scanned images)\n"
                "• DOCX/PPTX are not password-protected"
            )
        log.info(f"Summarizing {len(raw)} chars of content...")
        content = summarize_for_teaching(raw)

    elif topic:
        content = f"Topic: {topic}\nTeach this topic comprehensively."
        files_loaded = [f"Topic: {topic}"]

    # Build prompt
    files_str = "\n".join(f"  • {f}" for f in files_loaded)
    mode_desc = (
        "VIVA DRILL — ask exam questions one by one, evaluate user's answer, give correct answer"
        if mode == "viva"
        else "INTERACTIVE TEACHING — explain step-by-step with analogies, check understanding"
    )

    final_prompt = (
        TUTOR_PROMPT.format(content=content, files_list=files_str)
        + f"\n═══ MODE ═══\n{mode_desc}\n"
    )

    # Update state
    state = load_state()
    state["sessions"] = state.get("sessions", 0) + 1
    save_state(state)

    # Inject into ARIA brain
    try:
        sys.path.insert(0, str(ARIA_DIR))
        from core.aria_brain import ARIABrain

        ARIABrain.get().set_skill_context(final_prompt, ttl=7200)
        log.info("Teaching context injected into ARIABrain")
    except Exception as e:
        log.warning(f"ARIABrain inject failed ({e}), using legacy flag")
        LEGACY_FLAG.write_text(final_prompt)

    n = len(files_loaded)
    names = ", ".join(files_loaded[:3]) + ("..." if n > 3 else "")
    return (
        f"📚 Teaching mode ON!\n"
        f"Loaded {n} file(s): {names}\n"
        f"Mode: {'Viva Q&A' if mode == 'viva' else 'Interactive Teaching'}\n"
        f"Say 'stop teaching' or 'bas kar' when done."
    )


# ─── Telegram /teach handler ─────────────────────────────────────────────────


def handle_telegram_teach(args: str = "") -> str:
    """Called from telegram bot: /teach [optional filename]."""
    args = args.strip()
    if not args:
        return handle_tutor_tool({"action": "start"})
    if args.lower() in ("list", "files", "what files"):
        return handle_tutor_tool({"action": "list"})
    if args.lower() in ("stop", "off", "exit"):
        return handle_tutor_tool({"action": "stop"})
    if args.lower().startswith("viva"):
        return handle_tutor_tool({"action": "start", "mode": "viva"})
    # Treat as filename
    return handle_tutor_tool({"action": "start", "source": args})


# ─── CLI ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(f"""ARIA Tutor v4
Usage:
  start              — teach from all files in {STUDY_DIR}
  start <file>       — teach from specific file
  list               — list study files
  stop               — exit teaching mode
  status             — show session info
  
Study folder: {STUDY_DIR}
Drop your files there and run: python3 tutor_agent.py start""")
        sys.exit(0)

    cmd = sys.argv[1].lower()

    if cmd == "list":
        print(handle_tutor_tool({"action": "list"}))

    elif cmd == "stop":
        print(handle_tutor_tool({"action": "stop"}))

    elif cmd == "status":
        print(handle_tutor_tool({"action": "status"}))

    elif cmd == "start":
        mode = "teach"
        source = None

        # Parse remaining args
        i = 2
        while i < len(sys.argv):
            arg = sys.argv[i]
            if arg == "--mode" and i + 1 < len(sys.argv):
                mode = sys.argv[i + 1]
                i += 2
            elif arg == "--viva":
                mode = "viva"
                i += 1
            else:
                source = arg
                i += 1

        print(f"📂 Study folder: {STUDY_DIR}")

        if source:
            p = find_file(source)
            if not p:
                print(f"❌ File not found: {source}")
                print(f"   Searched in: {STUDY_DIR}")
                print(handle_tutor_tool({"action": "list"}))
                sys.exit(1)
            print(f"📄 Loading: {p}")
            result = handle_tutor_tool(
                {"action": "start", "source": str(p), "mode": mode}
            )
        else:
            files = list_study_files()
            print(f"📚 Found {len(files)} file(s) in study folder")
            for f in files:
                print(f"   • {f.name}")
            result = handle_tutor_tool({"action": "start", "mode": mode})

        print(result)
    else:
        # Treat as filename
        result = handle_tutor_tool({"action": "start", "source": cmd})
        print(result)
