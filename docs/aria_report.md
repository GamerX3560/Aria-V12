# ARIA v4: The Hybrid Agent Architecture — Deep Dive

<div class="callout">
<p><strong>MISSION:</strong> Build an AI that isn't just a chatbot, but a fully integrated, zero-latency system controller and complex task executor constrained gracefully within 8GB VRAM, natively merged with Arch Linux and the Hyprland Wayland compositor.</p>
</div>

---

## 1. Executive Summary

ARIA (Advanced Routing Intelligence Agent) represents a paradigm shift in local personal AI assistants. Most current AI systems attempt to force a single massive Large Language Model (LLM) to handle everything from writing code to turning up the volume. This monolithic approach inevitably fails on constrained consumer hardware (e.g., 8GB VRAM), leading to out-of-memory crashes, severe hallucination of system states, and unacceptable 30-45 second latency delays.

ARIA solves this through a **Hybrid Routing Architecture**. By utilizing a highly quantized, tiny local model (Qwen 3.5 4B) purely as an **Intent Parser** and **Traffic Controller**, ARIA achieves sub-2-second reaction times. Once intent is parsed, ARIA routes the execution to specialized, deterministic local scripts for system tasks, local databases for memory retrieval, or powerful cloud-based multimodal engines (Antigravity/Gemini) for complex cognitive heavy-lifting.

---

## 2. The Evolution of ARIA (v1 to v4)

To understand ARIA v4, we must understand why previous iterations failed constraints:

### 2.1. Version 1: Keyword Router
- **Approach:** Hardcoded regex and keyword matching (e.g., `if "browser" in text`).
- **Failure Point:** Highly brittle. If a user said "Launch Firefox" instead of "Open browser", the system failed. It lacked natural language understanding.

### 2.2. Version 2: ReAct Engine (7B)
- **Approach:** Using a 7B parameter reasoning model in a loop (Thought -> Action -> Observation).
- **Failure Point:** High hallucination. The model would frequently state "I have opened the browser" without actually executing the underlying bash command. It struggled to map its reasoning to deterministic physical desktop actions.

### 2.3. Version 3: Open Interpreter + Heavy LLMs
- **Approach:** Utilizing Open Interpreter with a powerful 9B parameter model.
- **Failure Point:** **Hardware Constraint Hit.** Qwen 3.5 9B requires roughly 8.5GB of VRAM to run smoothly with context. On an 8GB RX 6600 GPU, this caused spillover to system RAM, drastically reducing tokens-per-second and increasing wait times to over 45 seconds for a simple command.

### 2.4. Version 4: The Hybrid Traffic Controller
- **Approach:** A 4B parameter model running natively on GPU (only 3.4GB VRAM used). It does not "think" to solve complex problems; it merely *classifies* intent and delegates. 
- **Success:** Millisecond latency for local tasks, zero cost for basic commands, and boundless capability for complex tasks via cloud offloading.

---

## 3. The 4-Tier Routing Architecture

The core of ARIA is `router.py`. Every input (voice or text) hits this router first. The Qwen 3.5 4B LLM categorizes the prompt into one of four distinct tiers based on a heavily structured system prompt.

### Tier 1: Simple Conversation
- **Intent:** Greetings, basic questions, small talk.
- **Execution:** The local Qwen 4B model generates the response directly.
- **Latency:** ~2-4 seconds.
- **Cost:** Zero. Full privacy.

### Tier 2: System Action
- **Intent:** Manipulating the local Arch Linux OS (opening apps, changing volume, taking screenshots).
- **Execution:** ARIA translates the intent into an exact, predefined `bash` command block. The router extracts this block and executes it via `subprocess.run` with Wayland environmental variables injected. 
- **Latency:** `< 1` second (instant).
- **Constraint Handled:** Avoids LLMs hallucinating bad bash syntax. GUI apps are explicitly backgrounded (`&`).

### Tier 3: Complex Cognitive Tasks
- **Intent:** Code generation, deep market research, sending emails, web scraping, multi-step agentic planning.
- **Execution:** The router detects the need for high intelligence and outputs the exact token `[COMPLEX]`. ARIA then bundles the user's prompt alongside local environmental structures (`SOUL.md` and `identity.yaml`) and offloads the entire package to the cloud-based **Antigravity engine**.
- **Latency:** 10-60 seconds (dependent on task complexity).
- **Advantage:** Gives the user Claude/Gemini-level reasoning power while making the cloud model "aware" of the local machine state.

### Tier 4: Memory & Identity Management
- **Intent:** Storing facts ("Remember my pin is 1234") or recalling them ("What is my pin?").
- **Execution:** Bypasses LLM generation entirely via Regex. It writes to or reads from a local `memory.json` database. 
- **Latency:** `< 0.1` seconds.

---

## 4. Voice I/O System (The "Always-On" Interface)

ARIA v4 transitions from a purely text-based Telegram bot to a physical smart-assistant.

### 4.1. Wake Word Engine (`openwakeword`)
- Runs a continuous loop on PyAudio.
- Listens explicitly for the phrase **"Hey Jarvis"**.
- CPU-optimized: Uses ONNX inference, consuming near-zero resources while idling.
- Stateful: Resets immediately after trigger to prevent phantom looping.

### 4.2. Local Speech-to-Text (`faster-whisper`)
- Upon wake word detection, ARIA records a 5-15 second audio buffer.
- The buffer is transcribed using the `tiny.en` Whisper model. 
- **Optimization:** Runs on CPU with `int8` compute types, freeing the GPU entirely for the Qwen router. 

### 4.3. Wayland Text-to-Speech (`piper-tts-bin`)
- Natural-sounding neural text-to-speech.
- Audio is piped directly into `pw-play`, interfacing locally with the custom PipeWire/WirePlumber audio stack of the host machine.
- **Sanitization:** Cleans all markdown, code blocks, URLs, and emojis before speaking to prevent ARIA from verbally reading out 50 lines of Python code.

---

## 5. Native Vision Pipeline

ARIA operates in a display-protocol-specific environment (Wayland). X11 tools like `xdotool` or `scrot` will fail. ARIA's vision module is specifically engineered for Hyprland.

### 5.1. Capture (`capture.py`)
- Uses `grim` for full-screen captures.
- Can use `slurp` for targeted regional screen captures.
- Saves sequentially to the user's `~/Pictures` directory.

### 5.2. Analysis (`analyze.py`)
- **Local OCR:** Utilizes `pytesseract` (Tesseract) and `Pillow`. Extracts text from the active screen in milliseconds without sending pixel data over the internet. Ideal for copying non-selectable text or reading error codes.
- **Cloud Multimodal:** For complex images (e.g., "explain this architecture diagram"), ARIA securely passes the Wayland screenshot buffer to the Antigravity Gemini 1.5 Pro multimodal API endpoint.

---

## 6. The Context Engines: SOUL and Identity

LLMs are inherently stateless and isolated. To make Antigravity act like a local agent, ARIA dynamically injects system state into every complex prompt.

### 6.1. System Overview & User Layout (`SOUL.md`)
A master blueprint of the physical computer:
- Exposes Hardware constraints (RX 6600, 16GB RAM).
- Exposes exact binary names (`brave`, `kitty`, `thunar`).
- Documents Hyprland IPC window management rules (using `hyprctl`, explicitly banning `xdotool`).
- Details exact paths to downloads, documents, and ARIA skill registries.

### 6.2. Personal Identity (`identity.yaml`)
A single, highly secured YAML file declaring *who* the user is, segmented by purpose.
- Holds 10+ email addresses, sorting them by `[freelance]`, `[content]`, `[primary]`.
- Maps multiple GitHub accounts to specific project types.
- Curates the user's tone of voice, hobbies, devices, and education.
- Contains a "Decision Rules" engine.
- *Outcome:* When asked "draft an email to a client," Antigravity automatically knows to use the client-specific Gmail address without the user clarifying.

---

## 7. Modular Skill Harvesting

Rather than coding everything from scratch, ARIA integrates with the `OpenClaw` ecosystem, porting external agentic workflows into native Python scripts.

- **`email_agent.py`:** Reads incoming IMAP and dispatches SMTP.
- **`social_agent.py`:** Formats and dispatches content to LinkedIn and X/Twitter APIs.
- **`research_agent.py`:** Initiates headless browser searches, synthesizes news API data, and generates consolidated market analysis JSONs.
- **`business_agent.py`:** Takes a niche and generates a highly structured 5-step competitive analysis and blueprint.

---

## 8. Deep Security & Hardening Features

As a system controller, ARIA has root-level visibility. Massive security protections were engineered into v4.

1. **Deterministic Execution:** The LLM does not get raw reverse-shell access. It can only output predefined string blocks which are parsed by `subprocess.run(["/bin/bash", ...])`.
2. **Bash Blocklisting:** Deep regex sweeps block highly destructive commands (`rm -rf /`, fork bombs `:(){:|:&};:`, filesystem formatting, and `curl|bash` pipelines) *before* they touch the shell.
3. **Atomic File Writes:** `memory.json` is protected against power-loss corruption. The system writes to a `.tmp` file and performs an `os.replace()` atomic swap, ensuring the JSON database is never left in a corrupted state if the daemon crashes mid-write.
4. **Daemon Graceful Exits:** Catching `SIGTERM` across the voice loop ensures microphone hardware buffers are properly released back to PipeWire.
5. **Unix File Permissions:** The `vault.json` (passwords/API keys) and `identity.yaml` files are strictly locked to `chmod 600`, preventing other users or background services from sniffing credentials.

---

## 9. Conclusion

ARIA v4 represents the pinnacle of hybrid local/cloud agent architecture. By moving the cognitive heavy lifting off-device, but keeping the intent-parsing, memory, voice, and bash execution strictly localized, the user gets the speed of a low-level C application with the intelligence of a trillion-parameter AI model, all from a seamless "Hey Jarvis" vocal trigger.
