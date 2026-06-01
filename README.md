<div align="center">

# ARIA

### Your own private AI that runs entirely on your computer.

It speaks. It listens. It sees the screen. It reads your email. It schedules your day.
It remembers what you talked about three weeks ago. It gets better while you sleep.

**No cloud. No subscription. No data leaving your laptop.**

<br/>

<a href="#-quick-start"><img src="https://img.shields.io/badge/Get%20Started-→-blueviolet?style=for-the-badge"></a>
<a href="#-what-aria-can-do"><img src="https://img.shields.io/badge/Features-50%2B-1f6feb?style=for-the-badge"></a>
<a href="#-how-it-works"><img src="https://img.shields.io/badge/How%20it%20works-↓-2ea043?style=for-the-badge"></a>
<a href="#-faq"><img src="https://img.shields.io/badge/FAQ-?-orange?style=for-the-badge"></a>

<br/>
<br/>

![License](https://img.shields.io/badge/license-MIT-blue?style=flat-square)
![Tests](https://img.shields.io/badge/tests-passing-brightgreen?style=flat-square)
![Local-First](https://img.shields.io/badge/cloud%20required-no-success?style=flat-square)
![Languages](https://img.shields.io/badge/voice-English%20%2B%20Hindi-yellow?style=flat-square)
![Platform](https://img.shields.io/badge/platform-Linux%20(Wayland)-1793D1?style=flat-square&logo=linux)
![Hardware](https://img.shields.io/badge/runs%20on-8GB%20VRAM%20%2B%2016GB%20RAM-lightgrey?style=flat-square)

</div>

---


## What is ARIA?

ARIA is a personal AI assistant that lives on your own computer. Think of it
as having a private version of ChatGPT plus a smart secretary plus an automation
bot, all wrapped into one program that you fully own.

You talk to it. It talks back. You can ask it anything. It can also do things
for you — open apps, write emails, search your inbox, look at your screen,
remember conversations, schedule meetings, read PDFs, and a lot more.

The biggest difference from cloud assistants:

- Your conversations and data **never leave your machine**. Nothing is uploaded
  to OpenAI, Google, Anthropic, or anywhere else by default.
- You **own** the model files, the memory, the skills. If your internet goes
  out tomorrow, ARIA still works.
- It's **free** to run. No monthly subscription. No per-message cost. No rate
  limits.
- You can **teach it new things**. New skills are just folders. ARIA can even
  learn new skills on its own and try them out while you sleep.

It speaks both **English and Hindi** out of the box, so you can talk to it
however feels natural.

---

## Why people like ARIA

- **Privacy.** What you say to ARIA stays on your laptop. Period.
- **Always available.** No "service is busy" messages. No outages.
- **It actually does things.** Not just chat — it sends real emails, opens
  real apps, reads your real screen, downloads real files. With your
  permission, every time.
- **It remembers.** Tell it something on Monday, ask about it Friday — it'll
  know.
- **It speaks first when it has something useful to say.** Not a chatbot
  waiting for prompts. A real assistant that proactively flags what matters.
- **One time setup.** No accounts. No credit cards. Install once, use
  forever.

---


## What ARIA can do

A real, day-to-day list. Everything below is shipping today.

### Talk to it

- **Chat** in plain text from terminal, phone (over your home WiFi), or any
  app that supports MCP (Claude Desktop, Cursor, Aider, Continue, and more).
- **Voice in / voice out** in **English** or **Hindi**. Hold the mic button
  on the phone web app, speak naturally, hear it speak back. No cloud APIs.
- **Wake word** — say "Hey Aria" or "Hey Jarvis" and it starts listening.
- **Telegram bot** — chat with ARIA from anywhere over your existing Telegram
  account.

### Look at things

- **Send it a photo** — paperclip an image in the web app and ask "what
  is this?" or "is the lid on the kettle closed?"
- **Look at your screen** — "what app am I in?" / "is the upload finished?"
- **Find UI elements by description** — "where is the Save button?" — and
  optionally click them for you.

### Do real work

- **Email** — read across all your Gmail accounts, search by topic, draft
  replies, classify your inbox into work / personal / spam / school.
- **Calendar** — see today, this week, the next event, find a meeting by
  topic, schedule new events from natural language.
- **Web** — open tabs, close tabs, search, read what's on the active tab,
  fill in forms, take screenshots of any URL.
- **Files** — bulk-rename your photos by date, move all PDFs into a folder,
  find and remove duplicate downloads, hash-check large files.
- **Documents** — drop a PDF, DOCX, or TXT file in and ARIA reads it,
  summarizes it, and remembers the key facts.
- **GitHub** — show recent activity across your accounts, draft pull
  request messages, find old issues.
- **System** — turn things off, restart services, open apps, change
  brightness, anything you'd do in a terminal.

### Remember

- **Memory Tree** — a private journal that ARIA writes for itself. Notes
  about what you discussed, what you're working on, what's coming up.
  Stored as plain Markdown files on your disk so you can read them too.
- **Episodic recall** — remembers individual conversations and brings up
  relevant ones when you ask similar questions later.
- **Knowledge graph** — facts about you, people you know, projects you're
  on, all connected so ARIA can reason about them.

### Think for itself

- **Personalities** — switch between modes for different parts of life:
  Friend (default chat), Career, Finance, Business, Research, Content
  Creator, Health.
- **Goals** — tell it what you want to achieve. It tracks progress and
  brings things up when they're stuck.
- **Inner monologue** — ARIA quietly talks to itself in the background,
  notices things, suggests them when they actually matter (no spam).
- **Daily briefing** — a 60-second morning summary spoken aloud:
  weather, meetings, unread emails, top goals, recent code activity.

### Improve itself

- **Self-improvement daemon** — every day ARIA reviews where it failed,
  looks for patterns, and quietly fixes its own prompts. If a fix makes
  things worse, it rolls itself back automatically.
- **Skill discovery** — every night ARIA scans open-source repositories
  for new capabilities you might want and queues them for review.
- **Learns by example** — every action is logged. If you keep correcting
  ARIA the same way, it picks up the pattern.

### Stay in control

- **Trust ladder** — five levels from "always do it" to "always ask
  first." You set what each kind of action needs. ARIA learns over time.
- **Verifier** — ARIA never claims it did something without checking.
  If a command failed, you'll know. If a process didn't start, you'll
  know.
- **Audit trail** — every action ARIA takes is logged. You can see
  exactly what happened and when.

---


## Quick examples

A few real things ARIA can do today. Each line is a real command you can
type or speak.

```
You    : "Hey ARIA, what's on my calendar today?"
ARIA   : "Three things: standup at 10, dentist at 1:30, and a tutor
          session at 5pm with Pranay."

You    : "Cancel the dentist and email them I'll reschedule next week."
ARIA   : "Drafted the email. It's sitting in Drafts — review it
          before I send. Calendar event will be removed once you
          confirm."

You    : "Read this PDF and tell me the three big takeaways."
        [drops a 40-page paper into the web app]
ARIA   : [reads it locally in 30 seconds]
         "1. The authors propose a new compression scheme that
          cuts memory by 60% on long contexts.
          2. Their benchmark shows it matches GPT-4 on 7 of 9 tasks.
          3. The catch: it needs a custom kernel that only works on
          NVIDIA H100s — not relevant for your AMD setup.
          Saved to my notes under research/papers/<filename>."

You    : "नमस्ते आरिया, कल का प्लान बताओ"
ARIA   : "कल आपकी सुबह 9 बजे मीटिंग है, फिर 11 बजे डॉक्टर का
          अपॉइंटमेंट, और शाम 4 बजे कोडिंग का काम।"

You    : "what's on my screen?"
ARIA   : [takes a screenshot, looks at it]
         "Your code editor with a Python file open — looks like
          a test for the calendar adapter. There's one failing
          assertion at line 82."

You    : "find duplicate files in my Downloads folder"
ARIA   : "Found 14 duplicates. Want me to delete them, or show you
          first? Dry-run output saved to /tmp/aria_dedupe.json"

You    : "email me a summary every morning at 8am"
ARIA   : "Scheduled. You'll get the daily briefing at 8:00 every
          day until you tell me to stop."
```

Nothing above involves cloud APIs. It all runs on your own laptop.

---


## How it works

You don't have to read this section to use ARIA, but here's the short
version of what's happening when you talk to it.

```
                    ┌──────────────────────────────────┐
                    │   You (chat / voice / phone)     │
                    └────────────────┬─────────────────┘
                                     │
                                     ▼
                    ┌──────────────────────────────────┐
                    │   ARIA's brain                   │
                    │   (qwen3.5:4b, runs on your GPU) │
                    └─┬─────────────────────┬──────────┘
                      │                     │
              "talk"  │                     │  "do"
                      ▼                     ▼
        ┌─────────────────┐       ┌──────────────────────┐
        │   Reply with    │       │   Pick a skill       │
        │   text + voice  │       │   (50+ available)    │
        └─────────────────┘       └──────────┬───────────┘
                                             │
                       ┌─────────────────────┴─────────────┐
                       ▼                                   ▼
                 ┌────────────┐                  ┌────────────────┐
                 │  Run it    │                  │  Ask first?    │
                 │  (verified)│                  │  (Trust gate)  │
                 └─────┬──────┘                  └────────┬───────┘
                       │                                  │
                       ▼                                  ▼
                  ┌──────────┐                   ┌──────────────┐
                  │ Memory   │                   │  You confirm │
                  │ Tree     │                   │  → run       │
                  └──────────┘                   └──────────────┘
```

**Three moving parts:**

1. **The brain.** A 4-billion-parameter language model called qwen3.5:4b,
   running locally through Ollama on your GPU. It speaks both English and
   Hindi well, fits in 8 GB of VRAM, and is the same model whether you're
   chatting or it's working on a goal in the background.

2. **The skills.** Folders under `skills/` that each do one thing —
   `email_agent`, `calendar_agent`, `browser_agent`, `vision`, etc. The
   brain picks the right one for what you asked. New skills can be
   dropped in any time. Each one has a verifier so ARIA can prove the
   action actually worked.

3. **The memory.** Three layers: a knowledge graph for facts (your name,
   your projects, key dates), a Markdown vault called the Memory Tree
   for narratives (what you've been working on lately), and a vector
   store for episodic recall (verbatim past conversations).

Everything else is plumbing: a queue so the GPU never gets two requests
at once, a scheduler that prioritizes voice over batch work, a verifier
that runs after every action, an audit log of everything ARIA did.

---


## What you need

ARIA is designed to run on hardware most people already own. You don't
need a server-grade GPU.

### Minimum

| Thing | Spec |
|---|---|
| **Operating system** | Linux (tested on Arch + Hyprland; should work on Ubuntu 22.04+, Fedora 39+, Pop!_OS) |
| **Display server** | Wayland (X11 works for chat-only; some power-user features need Wayland) |
| **GPU** | 8 GB VRAM. Tested on AMD RX 6600. Any NVIDIA card with 8 GB+ also works (RTX 3060, 4060, etc). |
| **RAM** | 16 GB |
| **Storage** | 20 GB free (most of that is model weights you'll download once) |
| **CPU** | 4 cores, anything from the last ~5 years |

### Recommended

| Thing | Spec |
|---|---|
| GPU | 12 GB+ VRAM if you want vision + voice running together with no swapping |
| RAM | 32 GB if you'll keep many skills warm |
| Microphone | Any USB or laptop built-in mic for voice input |
| Speakers | Same |

### Doesn't need

- Internet (after one-time setup downloads)
- A subscription
- A cloud account
- A credit card
- A NVIDIA card specifically — AMD ROCm works
- A specific distro — anything with PipeWire and a recent Python works

---

## Quick start

This gets you from zero to "talking to ARIA" in about 15 minutes plus one
big download.

### Step 1 — Install dependencies

```bash
# Arch / Manjaro
sudo pacman -S python git ffmpeg pipewire-pulse grim slurp ydotool espeak-ng

# Ubuntu / Debian / Pop!_OS
sudo apt install python3 python3-venv git ffmpeg pipewire-pulse \
                 grim slurp ydotool espeak-ng

# Fedora
sudo dnf install python3 python3-virtualenv git ffmpeg pipewire-pulseaudio \
                 grim slurp ydotool espeak-ng
```

### Step 2 — Install Ollama (the engine that runs the AI model)

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

That's it. Ollama runs on your machine and serves the model.

### Step 3 — Clone and bootstrap ARIA

```bash
git clone https://github.com/GamerX3560/Aria-V12.git ~/aria
cd ~/aria
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### Step 4 — Download the brain

```bash
# The main brain model — about 3 GB, one-time download.
ollama create aria-qwen -f bin/Modelfile.aria-qwen

# (Optional) The vision model — for screenshot / image understanding.
ollama pull qwen3-vl:4b
```

### Step 5 — Try it

```bash
# Sanity check
./bin/aria health
./bin/aria diagnostics

# First chat (text)
./bin/aria chat "Hello! Are you running?"

# Voice
./bin/aria voice tts "Namaste Aria" --speak

# Web app on phone (after step 6 below)
./bin/aria webui run --bind 0.0.0.0
```

If everything's working, you'll get a friendly reply, audio in your
speakers, and a web app at `http://<your-ip>:8420` reachable from any
device on your network.

### Step 6 — Connect your phone (optional, recommended)

The fastest way to use ARIA on the go is to set up [Tailscale](https://tailscale.com)
on both your laptop and phone. Tailscale gives them a private network
between just your devices — no port forwarding, no public exposure. Then
open `http://<your-laptop-tailscale-name>:8420` on your phone and install
the page as an app (iOS Safari: Share → Add to Home Screen; Android
Chrome: ⋮ → Install app).

You'll be prompted for a password the first time. Set it in `identity.yaml`
under `webhooks.webui_secret` — pick anything long and random.

---


## Connecting things you already use

ARIA is most useful when it can read your inbox, look at your calendar,
talk to your phone, and so on. None of these are required — ARIA still
works as a private chatbot without them — but here's how to wire them.

### Gmail and Google Calendar

ARIA uses your existing Google account through their official OAuth flow.
Your password is never seen or stored.

```bash
./bin/aria fetch register gmail      # walk you through Google login once per account
./bin/aria fetch register calendar   # uses the same tokens, no extra setup
```

You can connect as many Gmail accounts as you want (work, personal,
school). They all live in one ARIA timeline.

### GitHub

Drop a [fine-grained personal access token](https://github.com/settings/tokens?type=beta)
with read access to your repos, into `identity.yaml.github[].pat`. ARIA
uses it to surface activity from your repos in the daily briefing.

```bash
./bin/aria fetch register github
```

### Telegram bot

Already have a Telegram account? Set up a bot in 30 seconds via
[@BotFather](https://t.me/BotFather), drop the token in
`identity.yaml.telegram.bot_token`, and run `./bin/aria telegram start`.
You can chat with ARIA from anywhere.

### Webhooks (advanced)

ARIA listens for HTTP webhooks at port 8421. Useful for connecting
GitHub events, Tasker (Android automation), Stripe payment events, or
your own scripts. See `services/webhook_listener.py` for the full
auth model.

### Phone (Android, root, advanced)

There's experimental support for driving an Android phone over Tailscale
using a small bridge daemon. It's shipped but disabled by default —
needs root + Tailscale + the bridge running on the phone. See
`skills/phone_agent_v2/SKILL.md` if you want to try it.

### Composio (cloud SaaS, opt-in)

If you want ARIA to drive Slack, Notion, Linear, Stripe, etc., you can
optionally bridge through [Composio](https://composio.dev/). This is
the **only** path that sends data to a cloud service, and it's
disabled until you explicitly turn it on:

```yaml
# identity.yaml
composio:
  api_key: <your-composio-key>
  allow_cloud: true   # <— opt in explicitly
```

Without those two fields, ARIA stays 100% local.

---


## The `aria` command

Once installed, you've got a single binary called `aria` that does
everything. The most useful commands:

### Chat and basics

```
aria help                       # full command list
aria health                     # is everything alive?
aria diagnostics                # detailed system snapshot
aria chat "what's the weather?" # one-off question (no voice)
```

### Voice (Phase I)

```
aria voice tts "Hello world"           # synthesize speech (English)
aria voice tts "नमस्ते" --lang hi --speak   # Hindi, played through speakers
aria voice stt /tmp/recording.wav      # transcribe a wav file
aria voice langid "kal mujhe meeting hai"  # detect Hinglish
aria voice status                      # engine state + config
```

### Vision (Phase H)

```
aria vision describe my-photo.jpg      # what is this picture of?
aria vision screen                     # describe the active screen
aria vision screen --question "is the email loaded?"
aria vision swap-status                # which model is in VRAM right now
```

### Email and calendar (Phases F + M)

```
aria calendar today                    # today's events
aria calendar week                     # next 7 days
aria calendar create --summary "Lunch with Pranay" \
                     --start 2026-06-15T13:00 --end 2026-06-15T14:00
aria fetch run-once                    # pull everything fresh now
aria skills run email_triage           # classify your inbox
```

### Web app and phone

```
aria webui run                         # serve the chat UI at :8420
aria webui run --bind 0.0.0.0          # accessible from your network
aria webui status                      # secret + config check
```

### Files and bulk ops (Phase U)

```
aria mass-io rename "*.JPG" "{n:03d}_{name}.jpg"
aria mass-io move "~/Downloads/*.pdf" ~/Documents/papers/
aria mass-io dedupe ~/Downloads --dry-run
aria mass-io download urls.txt --to ~/aria/inbox
aria mass-io hash "*.iso" --algo sha256
```

### Browser tabs (Phase S)

```
aria browser tabs                      # list everything open
aria browser tab-open https://example.com
aria browser tab-close <id>
aria browser tab-switch <id>
aria browser search "kerbal review"
aria browser read-active               # title + URL of focused tab
```

### Computer use (Phase N — needs your permission for every action)

```
aria computer-use find "the Save button"
aria computer-use click "the Send button" --confirm
aria computer-use type "hello world"
aria computer-use scroll down --count 5
aria computer-use verify "the upload finished"
```

### Self-improvement and discovery

```
aria research run-once                 # one skill-discovery pass now
aria research status                   # last pass + queue
aria evals list-fixtures               # eval sets for prompt rollback
aria improve queue                     # what changes are queued for review
```

### Skills

```
aria skills list                       # all skills + their trust tier
aria skills list --personas            # just the conversational personas
aria skills run <skill_name> [args]    # run any skill manually
aria skills metrics                    # latency + success rate per skill
```

### Daily briefing (Phase P)

```
aria brief now                         # generate + speak the daily briefing
aria brief schedule --at 08:00 --speak # schedule it daily
```

### Knowledge

```
aria memory search "tutoring"          # search the Memory Tree
aria memory list                       # latest leaves
aria juice large_document.txt          # compress text before TTS / context
```

That's most of the surface. `aria <verb> --help` works on any of these
to dig deeper.

---


## Privacy and security

This is the section most people care about. ARIA was built around the
idea that **your data stays yours**. Concretely:

### Where your data lives

| Thing | Where it's stored | Who else can see it |
|---|---|---|
| Conversations | `~/aria/memory/` (local Markdown + SQLite) | No one. |
| Voice recordings | Discarded immediately after transcription. Never written to disk. | No one. |
| Images you upload | `/tmp/` for the duration of one query, then deleted. | No one. |
| Email content | Pulled from Gmail via your OAuth, summaries cached locally. Original mail stays in Gmail. | Google (your email is already on their servers). |
| Calendar | Same — Google holds the source. ARIA caches summaries locally. | Google. |
| Memory Tree | `~/aria/memory/tree/` as Markdown files. Read them with any text editor. | No one. |
| Audit log | `~/aria/memory/exec_history.jsonl`. Every action ARIA took. | No one. |

### What ARIA never does

- **Never sends your conversation to a cloud LLM.** The brain runs
  locally. Period.
- **Never uploads recordings, transcripts, or screenshots** unless you
  explicitly do so yourself (e.g. you ask it to email a file).
- **Never auto-installs paid services.** Cloud bridges (Composio) are
  opt-in via two explicit config flags.
- **Never claims to have done something it didn't actually do.** Every
  action runs through a verifier; if the command failed, ARIA tells
  you it failed.

### What you control

- A **trust ladder** with 5 levels. You decide which actions need a
  confirmation and which run automatically.
- A `--dry-run` mode on every destructive verb (rename, move, dedupe,
  click, type) so you can see what ARIA *would* do before it does it.
- Full audit logs you can `cat` any time. Nothing is hidden.
- A kill switch — `vision.enabled: false`, `voice.stt.cloud_fallback: false`,
  `composio.allow_cloud: false` — to disable any subsystem from one
  config line.

### Things to know

- Connecting Gmail or Google Calendar means **Google still has your email**
  on their servers. ARIA can't change that. What ARIA does is make sure
  *only you* can read those emails through ARIA — they don't get
  re-uploaded anywhere.
- The only outbound network calls in default config are: (a) Ollama
  pulling updates if you run `ollama pull`, (b) `wttr.in` for the daily
  briefing weather (no API key, no account, no tracking — but you can
  disable the briefing if you don't want it), (c) the Google APIs you
  explicitly authorized, (d) your Telegram bot if you set one up.
- Voice cloud fallback (Google STT) is **off by default**. If you flip
  it on for difficult audio, that audio goes to Google.

---


## Common things people ask

### Q: Is this open source?
Yes. MIT license. Read it, fork it, modify it, ship a fork — all good.

### Q: Do I have to know how to code?
No, to use it. The `aria` command is the surface most people stay on.
You'll need to be comfortable with a terminal once, for the install.
After that, you talk to ARIA in plain English (or Hindi).

### Q: Can it run on Windows or macOS?
Not yet officially. Most things would work on macOS with minor
tweaks (PipeWire → CoreAudio, `grim` → screencapture). Windows is a
bigger lift because of WSL+GPU passthrough. Help wanted.

### Q: What if I don't have an AMD card / 8 GB VRAM?
- **NVIDIA card with 8GB+**: works perfectly. Ollama auto-detects it.
- **No GPU at all**: works but slowly. The 4B brain on CPU is around
  2–4 tokens/sec on a recent Ryzen — fine for casual chat, painful
  for voice-loop.
- **Older AMD (RDNA1, GCN)**: ROCm support is hit-or-miss. Try, see
  what happens.
- **Apple Silicon**: Ollama supports M1/M2/M3 natively, ARIA itself
  hasn't been tested on macOS yet.

### Q: How big are the model files?
- Brain (qwen3.5:4b, Q4 quantization): ~3.2 GB
- Vision model (qwen3-vl:4b, optional): ~3.3 GB
- Embedding model (nomic-embed): ~260 MB
- Voice models (whisper for speech-to-text): ~800 MB
- Hindi TTS (IndicParler, optional): ~1.4 GB

Total if you want everything warm: ~9 GB on disk. You only download
what you actually use.

### Q: How fast is it?
On the test rig (AMD Ryzen 5 + RX 6600 8GB):
- Text chat: 30–60 tokens/sec, replies start in <1 second
- Voice round-trip (you stop talking → first word of ARIA's reply):
  ~2.5 seconds warm
- Vision (photo describe): ~5 seconds warm, ~25 seconds cold
- Daily briefing generation: ~8 seconds

### Q: What if it gets something wrong?
Tell it. ARIA logs every action and every correction. The
self-improvement daemon will pick up patterns and update its own
prompts within a day or two. You can also manually run `aria gepa
--apply <skill_name>` to force a tuning pass.

### Q: Can I add a new skill?
Yes. Drop a folder under `skills/<your_skill_name>/` with a `SKILL.md`
(YAML frontmatter + description) and a `skill.py` (the actual code).
Run `aria skills reload`. ARIA's brain will pick it up on the next
turn. The format is the [Anthropic Skills spec](https://github.com/anthropics/skills).

### Q: Is it really "private" if I'm using my own laptop?
Yes — but read the section above on Privacy and Security carefully.
ARIA itself doesn't phone home. The model weights are local. The
memory is local. The audit log is local. You decide what (if any)
cloud services to bridge in.

### Q: Will it work without internet?
Yes, completely, after the first-time setup downloads. Voice, chat,
memory, vision, file ops, browser tabs — all work offline. Email and
calendar obviously need internet to fetch new mail/events but the
already-cached data stays available.

### Q: How is this different from running Ollama directly?
Ollama is the engine. ARIA is the assistant on top — voice, memory,
skills, scheduler, verifier, persona system, self-improvement,
goal stack. Ollama gives you a chat box. ARIA gives you an assistant
that can actually do things and remembers them.

### Q: How is this different from Open WebUI / LibreChat / etc?
Those are great chat UIs around Ollama. ARIA goes further: actions,
verification, persistent memory across sessions, voice in/out,
vision, the trust ladder, autonomous goal pursuit, daily briefings.
You can absolutely use Open WebUI alongside ARIA — both can hit the
same Ollama server.

### Q: Is the code production-ready?
The core is solid — single-model rule, verified actions, audit log,
rollback. There are 580+ tests. That said, this is a side project,
not an enterprise product. There's no support contract. There may
be bugs in skills you haven't tried yet. File issues, send PRs.

### Q: Why qwen3.5:4b specifically?
After testing a bunch of small models on the same hardware, qwen3.5:4b
was the sweet spot for: fits in 8 GB VRAM, decent at tool use, decent
at multilingual (English + Hindi out of the box), Apache 2.0 license,
fast on local Ollama. You can swap in a different model by editing
`config.yaml` if you want.

### Q: Can I use a bigger model?
If you have the VRAM. ARIA was built around the 8 GB ceiling but
the architecture doesn't care — any Ollama-supported model works.
Edit `brain_model` in `config.yaml` and `ollama pull` whatever you
want.

---


## Troubleshooting

### "Ollama not reachable"
```bash
systemctl --user start ollama       # if it's installed as a user service
ollama serve                        # or run in foreground
curl http://localhost:11434/api/tags # check it's responding
```

### "Model not pulled"
```bash
ollama list                         # see what's local
ollama pull qwen3-vl:4b             # the missing one
```

### Voice doesn't work
```bash
aria voice status                    # see what engine state is
which grim ydotool ffmpeg            # all should resolve
pactl list sources | head            # confirms a mic exists
```

### "AMD GPU not detected"
You may need to set `HSA_OVERRIDE_GFX_VERSION=10.3.0` for older AMD
cards. If you used the Ollama installer, this is often the missing
piece. Edit `~/.config/systemd/user/ollama.service.d/env.conf`:

```ini
[Service]
Environment="HSA_OVERRIDE_GFX_VERSION=10.3.0"
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_KEEP_ALIVE=24h"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
```

Then `systemctl --user daemon-reload && systemctl --user restart ollama`.

### Phone web app shows "401"
You haven't set the bearer token. In `identity.yaml`:

```yaml
webhooks:
  webui_secret: "<a long random string of your choice>"
```

Then reload: `aria webui run`. The phone will prompt for the secret on
first load.

### Tests fail with `qdrant_client` errors at the very end
That's a Python 3.14 shutdown-order quirk in `qdrant_client.__del__`,
not a real test failure. The test results above the noise are what
matter.

### Hindi voice sounds robotic
You haven't downloaded the IndicParler model yet. It's gated on Hugging
Face — you need to:
1. Visit https://huggingface.co/ai4bharat/indic-parler-tts
2. Click "Agree and access repository" (one-time license accept)
3. Get a read-scope token from https://huggingface.co/settings/tokens
4. Run `huggingface-cli login` and paste the token
5. Run `aria voice tts "namaste" --lang hi --speak` to trigger the
   download (1.4 GB, one time)

Before that download completes, ARIA falls back to `espeak-ng` which
sounds robotic but always works.

### Browser tab commands don't work
Your browser needs to be launched with the debug port open:

```bash
brave --remote-debugging-port=9222 \
      --user-data-dir="$HOME/.config/brave-aria-profile" &
# or for chromium:
chromium --remote-debugging-port=9222 &
```

Then `aria browser tabs` should work.

---


## Roadmap

What's already shipped today (you can use it right now):

- ✅ Local English + Hindi voice loop
- ✅ Vision (describe images, look at screen)
- ✅ Memory Tree + episodic recall
- ✅ Email + Calendar integration (Gmail, Google Calendar)
- ✅ GitHub integration
- ✅ Browser automation (CDP-based, all major Chromium browsers)
- ✅ Bulk file operations
- ✅ Computer-use (VLM-grounded UI clicks)
- ✅ Daily briefing
- ✅ PWA on phone via Tailscale
- ✅ Persona system (7 specialists)
- ✅ Self-improvement daemon
- ✅ Eval-driven auto-rollback
- ✅ Trust ladder + verifier
- ✅ Telegram bot
- ✅ MCP server (drives ARIA from any MCP client)
- ✅ Continuous skill discovery
- ✅ Composio cloud bridge (opt-in)

What's next (rough order, no commitments):

- 🔜 Native installer for macOS and Windows
- 🔜 Friendlier setup wizard (skip the manual `huggingface-cli login`)
- 🔜 Browser extension for "ask ARIA about this page"
- 🔜 Mobile app (real native, not just a PWA)
- 🔜 Better multi-language: Spanish, Mandarin, Arabic
- 🔜 Wake-word detection without an always-on mic
- 🔜 Voice cloning so ARIA sounds like *your* voice (consent-first)
- 🔜 Plugin marketplace
- 🔜 Multi-user mode so a household can share one ARIA install

If something here matters to you, say so in an issue — that bumps it up.

---

## Project layout

For people who want to look around the codebase.

```
~/aria/
├── core/                  # Brain, scheduler, verifier, all the orchestration
├── skills/                # 50+ capability folders (SKILL.md + skill.py each)
├── voice/                 # STT, TTS, language detection, microphone loop
├── services/              # Long-running daemons (auto-fetch, webui, webhooks)
├── comms/                 # Telegram bot, etc.
├── tests/                 # Hundreds of unit tests
├── tools/                 # Migration scripts, build helpers
├── config.yaml            # All runtime config in one file
├── identity.yaml          # YOUR private profile + credentials (gitignored)
├── memory/                # ARIA's persistent state (gitignored)
├── vault/                 # OAuth tokens, encrypted secrets (gitignored)
├── voice/models/          # Downloaded ML weights (gitignored)
├── bin/aria               # The single CLI binary
└── README.md              # This file
```

Each skill is just two files. To see how to add your own, look at
`skills/calendar_agent/` or `skills/screenshot_describe/` as small,
clean examples.

---


## Contributing

Issues and pull requests welcome. A few things that make life easier:

- **Small PRs > big PRs.** A one-skill addition is way easier to
  review than a refactor.
- **Tests for new skills.** The pattern is in `tests/test_*.py`.
  Mock the LLM, mock subprocess, run cheap.
- **Don't add cloud dependencies to the default path.** If your
  feature needs the internet, gate it behind an explicit
  `allow_cloud: true` config flag.
- **Don't break the single-model rule.** Only one model on the GPU
  at a time. Hot-swap if you need a different one.
- **Document why, not what.** The code shows what; comments should
  explain why a decision was made.

If you want to chat about a bigger change before sending a PR, open
an issue with `[design]` in the title.

---

## Credits and prior art

ARIA stands on the shoulders of a lot of open-source work:

- [Ollama](https://ollama.com/) for making local LLM serving boringly
  reliable.
- [Qwen team at Alibaba](https://qwenlm.github.io/) for the brain
  model and its vision sibling. Apache 2.0, multilingual,
  excellent quality for the size.
- [AI4Bharat](https://ai4bharat.org/) for IndicParler-TTS — Indian
  languages get first-class voice support, finally.
- [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper)
  for fast, local speech-to-text.
- [Supertonic](https://github.com/supertone-inc/supertonic-py) for
  English TTS that doesn't suck on CPU.
- [browser-use](https://github.com/browser-use/browser-use) for the
  agentic browser layer.
- [Mem0](https://github.com/mem0ai/mem0) for the episodic memory
  scaffolding.
- The [Anthropic Skills](https://github.com/anthropics/skills) spec
  for inspiring our skill format.
- [Memory Tree concept](https://github.com/mraza007/echovault) for
  the hierarchical Markdown vault idea (MIT, attributed in code).
- DSPy and GEPA for the prompt-tuning patterns.
- [Tailscale](https://tailscale.com) for making personal-network
  setup painless.

If your work is here and you'd like the credit phrased differently,
open an issue.

---

## License

[MIT](LICENSE). Use it however you want, including commercially. No
warranty. If it breaks something, that's on you, but I'd love to
hear about it so I can fix it.

---

<div align="center">

<sub>
Built with ❤️ for people who want their AI assistant to belong to them.<br/>
Local-first. Free forever. Yours.
</sub>

</div>
