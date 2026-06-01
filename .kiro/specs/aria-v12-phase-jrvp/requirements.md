# ARIA v12 Phase J + R + V + P — Requirements

> Four self-contained phases that lift daily UX:
>
> - **J**: PWA so ARIA's reachable from the phone browser via Tailscale.
> - **R**: drop-and-forget PDF/docx ingest into the Memory Tree.
> - **V**: brain remembers past conversations (Mem0 retrieval per turn).
> - **P**: daily briefing — 60-second TTS at a configurable time.
>
> All four ride on existing infrastructure (FastAPI, scheduler,
> Memory Tree, Mem0+Qdrant, Supertonic TTS). No heavy new pip deps.

## R1 — Web UI / PWA (Phase J)

### R1.1 FastAPI streaming chat
- A new `services/webui_server.py` SHALL expose:
    * `GET /` → static `index.html` (chat shell)
    * `GET /pwa/manifest.webmanifest` → PWA manifest
    * `GET /pwa/service-worker.js` → tiny offline-cache SW
    * `GET /api/health` → JSON `{ok: true, brain_reachable: bool}`
    * `POST /api/chat` → SSE stream of `{type: "token", text: ...}` /
      `{type: "done", reply: ...}` chunks. Routes through
      `core.aria_brain.process(...)` at `Priority.USER_INPUT`.
- The server SHALL NOT auto-start with the brain; operator runs
  `aria webui run --bind --port` (default `127.0.0.1:8420`).

### R1.2 Bearer-token auth
- The server SHALL require `Authorization: Bearer <secret>` on every
  `/api/*` endpoint, verified with `hmac.compare_digest` against
  `identity.yaml.webhooks.webui_secret`.
- The static shell at `/` reads the secret from `localStorage` and
  prompts on first load.
- 401 on mismatch.

### R1.3 PWA installable
- Manifest SHALL declare `name`, `short_name`, `start_url: "/"`,
  `display: "standalone"`, `theme_color`, an icon at
  `/pwa/icon-512.png`.
- Service worker SHALL cache the static shell + manifest so the app
  opens offline and shows a "you're offline" banner inside the chat
  area.

### R1.4 Failure-closed
- Any brain error SHALL stream as `{type: "error", message: ...}`
  and the connection closes cleanly. The PWA shows the error inline
  and stays usable.

## R2 — Knowledge mining (Phase R)

### R2.1 New `ingest_document` skill
- A new `skills/ingest_document/skill.py` SHALL accept any PDF, DOCX,
  TXT, or Markdown file and produce a Memory Tree leaf at
  `domains/<inferred>/<source>_<digest>.md` with:
    * frontmatter (`source: ingest_document`, `kind`, `domain`,
      `evidence_links: [<original-path>]`),
    * a 200-word LLM-distilled summary,
    * a "key facts" bullet block extracted via structured output,
    * the full extracted text (TokenJuice-compressed) as the body.

### R2.2 Extraction backends
- PDF text → `pypdf` (fast path, vector PDFs).
- PDF images → fall through to `easyocr` (uses existing dep).
- DOCX → `python-docx` (existing dep).
- TXT / MD → read raw.
- Failure-closed: on any backend error, the skill SHALL print
  `[ERROR] ingest:` + reason and exit 1.

### R2.3 Domain inference
- The skill SHALL infer the leaf's `domain` from filename + content
  heuristics:
    * Resume/CV keywords → `personal/career`
    * Academic / paper / arxiv / abstract → `research/papers`
    * Invoice / receipt / payment → `finance/receipts`
    * Default → `documents/<slug>`
- Operator SHALL be able to override via `--domain <path>`.

### R2.4 Verifier
- `exit_code == 0`
- `output_contains "ingested:"`
- Success line: `ingested: <pages|chars> from <path> → <leaf-path>`.

### R2.5 Trust posture
- `trust_tier: 1` (read + summarize, write to local tree only).

## R3 — Long-term episodic recall (Phase V)

### R3.1 Per-turn context injection
- `core/context_builder.build_prompt(user_message=...)` SHALL call
  `core.mem0_memory.memory.get_relevant_context(message, max_tokens=300)`
  and inject the returned `[REMEMBERED FACTS]` block ahead of the
  Memory Tree section.
- When Mem0 is unavailable / disabled / returns empty, the prompt
  SHALL be byte-identical to the pre-Phase-V version.

### R3.2 Conversation harvest
- After each successful brain turn, the brain SHALL call
  `memory.add(...)` with the full user-turn-then-assistant-turn pair
  at `Priority.BATCH` so Mem0 extracts and stores facts without
  blocking the user-facing reply.
- Harvest SHALL be wrapped in try/except — Mem0 failures NEVER
  block a turn.

### R3.3 Disable knob
- `mem0.recall_enabled: false` in `config.yaml` SHALL disable the
  injection (Mem0 still receives writes, just not reads). Default
  `true`.

### R3.4 Brain-prompt token cost
- The injected block SHALL be capped at 300 tokens (~1.2 KB) by
  default. Operator-tunable via `mem0.recall_max_tokens`.

## R4 — Daily briefing (Phase P)

### R4.1 New `daily_briefing` skill
- A new `skills/daily_briefing/skill.py` SHALL produce a 60-second
  TTS-friendly summary covering:
    * weather (via `wttr.in` curl-style fetch — no API key)
    * today's calendar (from Memory Tree leaves under
      `domains/calendar/` if present; gracefully skipped otherwise)
    * unread email count (from latest `domains/email/_triage/` leaf
      if present)
    * top-3 standing goals from `goal_stack`
    * top-3 GitHub events from the last 24h (from
      `domains/github/<user>/` leaves)
    * one-line motivational close
- Output SHALL be under 800 chars by default (TTS-friendly).

### R4.2 Output paths
- Print the briefing text to stdout.
- Save a `domains/personal/briefings/brief_<yyyy-mm-dd>.md` leaf for
  audit.
- When `--speak` is passed AND `voice/supertonic_speaker` is reachable,
  pipe the briefing through TTS and play it.

### R4.3 Failure-closed
- Any individual section that fails to fetch (wttr down, no calendar
  leaves, etc.) SHALL be skipped silently. The briefing always emits
  *something* readable.

### R4.4 Trust posture + verifier
- `trust_tier: 1`.
- `exit_code == 0`, `output_contains "briefing saved at"`.

### R4.5 Optional cron-style auto-run
- When the operator runs `aria brief schedule --at 08:00`, the brain
  starts a background task that runs `daily_briefing --speak` at the
  configured local time. Skipped when the brain isn't running.

## R5 — Cross-cutting

### R5.1 No new pip dep
- `pypdf`, `python-docx`, `mem0`, `qdrant_client`, `fastapi`,
  `aiofiles`, `sse-starlette` already installed.
- Weather uses stdlib `urllib.request` against `wttr.in`.

### R5.2 Tests
- ≥ 30 new tests across the four phases (J: 6, R: 8, V: 6, P: 8).

### R5.3 CLIs
- `aria webui run / status` (Phase J)
- `aria skills run ingest_document --file <path>` (Phase R)
- (Phase V is silent — no CLI surface; just a context-builder hook)
- `aria brief now / schedule [--at HH:MM]` (Phase P)

### R5.4 Diagnostics
- `aria diagnostics` gains a `[Web UI]` block when the listener is
  configured, and a `[Mem0]` block (existing — verify it now reflects
  the per-turn recall).
