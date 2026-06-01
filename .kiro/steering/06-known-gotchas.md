---
inclusion: always
---

# Known Gotchas

Don't relearn these the hard way.

## Event loop / async

- **Telegram bot + `nest_asyncio`:** the loop is patched. Do not call `asyncio.run` from within a running loop. Use `await` or `loop.create_task`.
- **HTTP clients:** create `httpx.AsyncClient` / `aiohttp.ClientSession` inside an async context (after the loop is alive). Module-level singletons cause `AsyncLibraryNotFoundError`.
- **Blocking calls:** any sync I/O > 100ms (subprocess, requests, sqlite write barrier) must be wrapped in `asyncio.to_thread`.

## Ollama / LLM

- The model is `qwen3.5:4b`. Its "thinking-mode" can run away; always cap with `max_tokens` and prepend `/no_think` if not already injected by `structured_output.py`.
- Mem0's native extractor produces garbage on this model. Use `structured_output.extract_facts(...)` and write straight to the SQLite KG.
- Concurrent LLM calls collide. **Always** route through `core/scheduler.py`.

## Skill engine

- `importlib` reload requires `importlib.invalidate_caches()` first. Without it, modified skill files appear "stuck" on the old version.
- Skills register themselves through `SKILLS_REGISTRY.md`. Adding a new skill means updating that file too (registry is included in the system prompt).

## Ollama runner reloads (the VRAM sawtooth bug)

Ollama treats certain options as **fundamental model parameters** — if any request changes them, the runner subprocess gets killed and respawned (~12-17s cold start). The full list known to trigger reloads:

- `num_ctx` (context window)
- `num_gpu` (layers offloaded)
- `num_batch` (batch size)
- `flash_attention`
- `use_mmap`
- `kv_cache_type`

ARIA had a dozen call sites sending different `num_ctx` values (2048 / 4096 / 8192 / 16384) and most omitted `num_gpu` entirely. Result: every prompt triggered 5-7 reloads; VRAM oscillated 0 → 6 GiB constantly.

**The fix in v11.1**:
1. Custom Modelfile `bin/Modelfile.aria-qwen` bakes the canonical defaults into a model named `aria-qwen` (built via `ollama create aria-qwen -f bin/Modelfile.aria-qwen`).
2. `core/ollama_client.chat` always sends `num_ctx=16384, num_gpu=99, num_batch=512` and **NOT** `use_mmap` (Modelfile default = false; the option mismatches if we send `true`).
3. `core/structured_output.extract` passes the same trio via `extra_body.options` so the OpenAI-compat `/v1/chat/completions` endpoint matches.
4. `keep_alive` is the string `"24h"` everywhere — never the bare integer `-1` or the string `"-1"` (Ollama rejects "-1" with `time: missing unit in duration "-1"`).

If you add a new Ollama call site, route it through `core.ollama_client.ollama.chat()`. Don't open `urllib.request.urlopen("/api/chat")` directly.

Reference: [Ollama issue #7773](https://github.com/ollama/ollama/issues/7773) — content rephrased for compliance with licensing.

## SQLite

- Use WAL mode for the KG file. Multiple async readers + one writer pattern; never share a connection across threads.

## Threading locks

- `core/memory.py` uses `threading.RLock` (not `Lock`). The plain `Lock` causes a self-deadlock: `save_session` holds the lock while building a data dict that reads `compaction_stats`, which reads `token_count`, which re-acquires the lock. Stay reentrant or restructure the property accessors to skip the lock.

## Wayland / desktop automation

- `desktop_agent.py` uses `ydotool`. It needs the user's `ydotoold` daemon running.
- `grim` for screenshots, `slurp` for region selection, `wf-recorder` for screen capture.
- No X11 fallback: `xdotool` will silently fail on this Wayland session.

## ROCm / AMD

- `HSA_OVERRIDE_GFX_VERSION=10.3.0` is required for the RX 6600. Without it, ROCm falls back to CPU silently.
- VAAPI works for ffmpeg; ROCm doesn't accelerate ffmpeg.

## Git

- Branch is `v8.1-release`. Default remote is `origin2`. The `origin` remote may point elsewhere — verify before pushing.

## Tests

- The test suite expects a live Ollama daemon and live Qdrant. CI is not configured. Run locally.
- Don't `rm` files in `nexus_data/`, `vault/`, `memory/` — they hold real user data.


## v12 Phase B — Skill folders (2026-05-31)

* **`skills/<name>.py` is now a runpy shim**, not the body. The real
  body lives at `skills/<name>/skill.py`. Both `python3 ~/aria/skills/<name>.py …`
  and `import skills.<name>` still work — the shim re-exports the body's
  symbols. If you edit `skills/<name>.py` directly, you're editing the
  shim, not the skill — your changes are wiped by the next
  `aria skills regen-registry` / `--regenerate-shims` pass.
* **`SKILLS_REGISTRY.md` is auto-generated.** The header carries
  `<!-- generated: do not edit by hand -->`. Hand edits are wiped by
  the next `aria skills regen-registry`. Edit the SKILL.md frontmatter
  instead.
* **The brain emits `[SKILL <name> arg1 arg2]` for verifier-aware
  dispatch.** The executor (`core/skill_executor.py`) captures
  stdout / exit / fs snapshots, runs every `verifies:` rule against
  them, and returns a `[VERIFIED] / [UNVERIFIED] / [CONFIRM] /
  [BLOCKED] / [TIMED OUT]` envelope the brain quotes verbatim. Bash
  blocks still work and bypass the verifier — use them as a fall-back.
* **Trust ladder gates tier ≥ 2 actions.** Outbound (tier 2) does
  dry-run + ask the first time, then auto-promotes to tier 1 after
  N (default 3) operator confirmations on the same input shape.
  Destructive (tier 3) always asks. State lives in
  `memory/trust_ladder.db`. CLI: `aria trust list / audit / promote
  / demote / check`.
* **Per-skill metrics live in `memory/skill_metrics.db`.** Visible
  via `aria diagnostics` `[Skills]` section. Failure tags
  (`prompt_bug` / `skill_bug` / `tool_missing` / `verifier_blocked`
  / `runtime_error` / `timeout` / `trust_blocked` / `ambiguous_input`)
  drive the v12 Phase E self-improvement daemon's remediation router.
* **Phone is deferred.** `skills/phone_agent_v2/SKILL.md` is
  registered with `enabled: false, status: deferred`. Routing skips
  it. Don't try to dispatch — the executor returns a `[BLOCKED]`
  envelope. Reactivation steps in
  `.kiro/specs/aria-v12-vision/research-2026-05-31-part2.md` § 3.


## v12 Phase B-EXEC + D-MONOLOGUE — Executive layer + Inner monologue (2026-05-31)

* **Three triggers wake the agent (per proactiveagents.dev pattern):**
  Time (Executive heartbeat every 60s, Inner monologue every 90s),
  Change (`Executive.on_memory_tree_leaf_added` / `on_skill_failure` /
  `on_integration_delta` callbacks add short-term goals),
  Message (existing user-input ingress; the brain calls
  `Executive.mark_user_active()` on every turn so the autonomy loops
  back off for `user_active_window_s` seconds).
* **Both autonomy loops route through `core/scheduler.py` at
  `Priority.BATCH`.** They never preempt VOICE / USER_INPUT / SERVICE.
  When `queue_depth >= queue_threshold` (default 3) the tick skips.
* **Single shared `asyncio.Lock` between Executive and Inner monologue.**
  Important on the single-LLM-resident host — only one BATCH-priority
  brain call runs at a time, even if both timers happen to fire
  together.
* **Goal stack is append-only.** `aria goals close` flips the
  `status` column to `done`/`dropped`/`paused`; rows are never
  deleted. Audit trail lives in `goals_audit`. Run
  `aria goals seed` after editing the `goals.standing:` block in
  `identity.yaml` (idempotent — duplicates by title are skipped).
* **Inner monologue is gated by confidence + urgency + daily quota.**
  Defaults: confidence ≥ 0.7, max 8 spontaneous messages/day, urgency
  must be `now` to break through the user-active window. Every
  thought (sent OR skipped) appends a row to
  `~/aria/memory/inner_thoughts.jsonl` so we can tune the threshold
  later.
* **Personality drift is failure-closed.** When
  `Personality.detect_drift` raises or times out, the brain falls
  back to the v11 system prompt — anti-drift NEVER blocks a real
  user-facing turn. Last drift score cached at
  `~/aria/memory/personality_drift.json` and printed by
  `aria personality show`.
* **Disable everything via config.** `executive.enabled: false` and
  `monologue.enabled: false` reproduces v11.1 byte-identical
  behaviour; the loops won't even spawn.


## v12 Phase C — Memory Tree, TokenJuice, Auto-fetch (2026-05-31)

* **The on-disk Markdown is the source of truth.** `~/aria/memory/tree/`
  is the operator-visible vault; SQLite is a derived index that
  `aria memory reindex` rebuilds at any time. If the SQLite DB
  corrupts or vanishes, the Markdown still has every leaf and
  reindex restores everything.
* **Atomic writes.** `MemoryTree.add_leaf` writes ``<path>.tmp`` →
  fsync → rename → SQL transaction. If the SQL transaction raises,
  the on-disk `.md` is removed before the exception propagates. Never
  leaves half-states.
* **Idempotent ingest.** Chunk IDs are content-addressed
  (`sha256(body)[:12]`). Re-ingesting byte-identical canonical
  Markdown is a no-op — same chunk_id, same path, no duplicate row.
  Pass `force=True` to overwrite (rare; mostly for compaction).
* **Tiered search defaults to FTS5 first.** Pattern lifted from
  `mraza007/echovault` (MIT, 2026) — content rephrased for
  compliance. We only embed the query when fewer than
  `min_strong_matches` (default 3) hits cross the 0.15 normalized
  score threshold. Saves 5-20s embedding latency on most queries.
* **TokenJuice is failure-closed.** Any internal exception returns
  the original payload unchanged with a `notes:` entry. Never raises
  to the caller. Ingest never blocks on a malformed input.
* **TokenJuice email URLs drop the footer.** For `kind="email"`,
  long URLs are replaced inline with `[link-N]` but the
  `link-N: <url>` footer is omitted — the brain acts on the link
  text, not the URL. For `html` / `markdown` / `code`, the footer
  is kept so the operator can recover the original URL.
* **Auto-fetch quiet hours.** Default 02:00-06:00 local. The daemon
  returns `skipped_quiet_hours=True` and does not run any adapter
  during the window. Operator can override with `--source` for
  manual triggers (no quiet-hours bypass — by design).
* **Watermark store is a JSON file, not the DB.** Lives at
  `~/aria/memory/auto_fetch_watermarks.json`. One file, atomic
  rename, easy to inspect / reset by hand.
* **`memory_tree.enabled=false` is the v11.1 fallback.** When
  disabled, `core.context_builder.memory_tree_section` returns
  `""` and the brain runs the original `kg_facts_section` path
  byte-identical. Disabling is reversible without data loss — leaves
  remain on disk, just unread.
* **Don't add `memory_tree` to `requirements.txt`.** It uses only
  stdlib SQLite + FTS5 (already available on Arch's Python build),
  PyYAML (already a dep), and `markdownify` + `trafilatura` which
  are in the Phase C install.


## v12.0-FINISH — Persona dispatch payload + 5 personas + reflect/resume (2026-05-31)

* **Persona dispatch is a real verifier-aware skill, not a special case.**
  Each persona folder ships a tiny `skill.py` that prints a sentinel
  (`persona: <name>`); the executor dispatches it normally, the
  verifier rule (`output_contains "persona: <name>"`) passes, and the
  result envelope's `persona_payload` field is populated.
* **`core/persona_state.py` is a process-local singleton.** `set_pending`
  / `consume` / `clear` only. The executor calls `set_pending` after a
  successful persona dispatch; `core/context_builder.build_prompt`
  calls `consume` on every turn. Default TTL is 1 turn — operator changes
  topic, persona relinquishes the mic. Multi-turn TALK skills
  (e.g. `reflect_with_me`) re-dispatch on every turn explicitly.
* **Persona override preserves auxiliary blocks.** When a persona is
  queued, its `system_prompt` body replaces the default voice up to the
  first `══ ` block boundary; the skills / Memory Tree / KG blocks under
  that line are preserved so the persona retains situational awareness.
* **Personas bypass the trust ladder.** Pure prompt swap, no destructive
  side effects. They still flow through `skill_metrics` so the
  `aria diagnostics [Skills]` leaderboard reflects every dispatch.
* **`SkillManifest.resolve_system_prompt()` lookup order:**
  inline `frontmatter.system_prompt` → `<folder>/prompts/<short>.md` →
  `<folder>/prompts/system.md` → `body_md`. Returns `None` (failure-
  closed) for non-personas or any error; the brain falls back to the
  default ARIA system prompt.
* **`reflect_with_me` is failure-closed twice over.** Empty Memory Tree
  → graceful "nothing filed" fallback (exit 0, verifier marks
  UNVERIFIED). Brain unreachable → "[reflect] brain unavailable"
  fallback (same). Saving a leaf failure → printed, exit 0. The skill
  never raises. Token budget capped at ~3 500 (≈14 kB) before the
  brain call.
* **`resume_builder` requires the `[full]` extras.** Plain
  `pip install rendercv` ships only the lib; the `rendercv` CLI
  binary needs `pip install 'rendercv[full]>=2.8,<3'` (which adds
  `typst` + `rendercv-fonts` + `watchdog`). Pinned in
  `requirements.txt`. The skill prefers the `.venv/bin/rendercv`
  when PATH lookup fails.
* **`resume_builder --polish` is opt-in and fail-open.** Off by
  default → 100 % offline / deterministic. When enabled, each bullet
  is rewritten via Ollama at BATCH priority; any model failure or
  garbage reply (length > 200, "Sure!" preamble, etc.) keeps the
  original. Resume rendering never blocks on the brain.
* **`aria skills list --personas` filters to persona-only rows.**
  Useful when you want to confirm all 7 personas are present
  (Director + Career + Finance + Business + Research + Content +
  Health).
* **`./bin/aria test` now runs full unittest discovery.** Previously
  it only ran 7 v11 modules; the new command is
  `python -m unittest discover -s tests -p 'test_*.py'`. Expect
  **280 / 280 passing** as of the v12.0-FINISH ship.


## v12 Phase F + E — Integrations + self-improvement daemon (2026-05-31)

* **Adapters are NOT auto-registered on startup.** The fetcher boots
  with zero adapters; `aria fetch register gmail` / `register github`
  / `register local` add them. This is intentional — prevents
  accidental Gmail polls during a `aria diagnostics` smoke test.
* **Gmail watermark is a base64 JSON blob.** All 12 (or however many)
  accounts share the single `gmail` watermark slot in
  `~/aria/memory/auto_fetch_watermarks.json`. Decode with
  `core.integrations.gmail_adapter._decode_watermark`. Schema:
  `{"<addr>": {"history_id": "...", "fetched_at": "..."}}`.
* **Gmail history is 7-day TTL.** `users.history.list` returns 404
  when the watermark is too old. We catch and fall back to the
  first-run path (`messages.list(maxResults=20)`). Never silently
  loses messages, but a multi-week pause on a quiet account *will*
  miss the gap (only the latest 20 INBOX entries are fetched on
  re-bootstrap).
* **Gmail noisy filters drop messages but advance the watermark.**
  `_is_noisy()` skips no-reply, security alerts, empty bodies. The
  watermark still advances so the same noise isn't re-fetched.
  When debugging "why didn't this email show up", check
  `_NOREPLY_FROM` / `_NOISY_SUBJECT` regexes first.
* **GitHub adapter uses httpx, NOT PyGithub.** PyGithub doesn't
  expose ETag headers cleanly. We send `If-None-Match` directly and
  observe `ETag` / `X-Poll-Interval` / `X-RateLimit-*` headers.
* **GitHub watermark is also a base64 JSON blob.** Same shape:
  `{"<username>": {"etag": "...", "last_event_id": "...",
  "next_poll_at": "..."}}`.
* **GitHub state copy-on-read.** `state = dict(wm_blob.get(username)
  or {})` — DO NOT remove the `dict(...)` wrap. Without it, mutating
  `state` mutates the shared `wm_blob` and the watermark-advance
  detection breaks.
* **Self-improvement daemon is alert-only by default.** It writes
  `improvement_queue.jsonl` lines per cluster but does NOT
  auto-execute GEPA / Genesis. Auto-rollback is the one exception
  and is gated by a conservative 10pp drop + 20 invocations + 7-day
  window. Operator can disable via `self_improvement.auto_rollback:
  false`.
* **Daemon dedupes by cluster digest within 24h.** Same
  `(skill, tag, count_bucket, top-3-input-hashes)` produces the same
  digest. Re-running `aria improve run-once` repeatedly emits a
  single queue line per cluster per day. Dedupe is best-effort —
  scanning the queue file lazily.
* **Daemon cluster sort = highest count first.** When the operator
  runs `aria improve queue`, the most active failure modes appear at
  the top of recent lines.
* **Auto-rollback uses `prompt_versions.revert_last_promotion`.**
  Same code path the operator hits via `aria rollback <name>`. Logged
  twice: once to `improvement_queue.jsonl` (lane: `auto_rollback`),
  once to `exec_history.jsonl` (kind: `self_improvement.rollback`).
* **The daemon NEVER crashes.** Every step is wrapped in try/except.
  A bad row, a missing DB, an Ollama timeout — all logged to
  `report.failures`, daemon exits 0. Check `aria improve status` for
  the latest report including any caught failures.
* **Calendar / Drive / Notion / Slack / LinkedIn need separate
  OAuth scopes.** Gmail tokens are scoped `gmail.modify` only. Don't
  try to add a Calendar adapter without re-auth-ing every account
  with the calendar scope first.


## v12 Phase G + L + W + T (2026-05-31)

* **Multi-intent decomposition uses `ollama.chat_json`, not `ollama.chat`
  with `messages=`.** The latter is a different signature mismatch —
  it takes `prompt` + `system` as kwargs, not `model=` and `messages=`.
  All three brain-call paths shipped in this batch (`multi_intent`,
  `self_grounding`, `email_triage`, plus `reflect_with_me` retro-fixed)
  use `chat_json`.
* **The brain often returns a list at the top level for multi-intent.**
  qwen3.5:4b normalizes the wrapper away — produces
  `[<intent>, …]` instead of `{"intents": [...]}`. `_validate_payload`
  is tolerant of both. It also aliases `intent_id` → `id` because the
  model uses both names interchangeably.
* **Multi-intent timeout budget is 45s + 10s slack.** The full brain
  call for a 3-step DAG can take 30s+ on the operator's box because
  qwen3.5:4b emits its full JSON shape. Don't tighten this without
  re-measuring against a real prompt.
* **`looks_compound` is a cheap pre-filter.** It avoids a brain call
  for simple prompts. If you add a new connective ("first … then" /
  "step 1: … step 2: …"), extend `_CONNECTIVES`. Heuristic also
  triggers on ≥2 commas.
* **DAG runner halts on first failure by default.** Set
  `halt_on_failure=False` if you want best-effort multi-step. Halt is
  the safer default — downstream intents that depend on a failed
  step's output would just produce garbage.
* **Email triage is read-only in v12.0.** No Gmail label moves, no
  archives, no replies. Drafts are Phase L.2 — the report leaf is the
  daily audit trail for now.
* **Email triage reads from the Memory Tree, NOT Gmail directly.**
  Phase F's `gmail` adapter has to be registered + run at least once
  (`aria fetch register gmail && aria fetch run-once`) before triage
  has anything to chew on.
* **Self-grounding fires BEFORE the trust ladder.** Order in the
  executor: persona-bypass check → self-grounding (tier ≥ 3 only) →
  trust ladder gate → run body. If self-grounding asks a clarifying
  question, the trust ladder is never consulted (operator confirms
  the *specific* question, not a generic prompt).
* **Self-grounding's audit log is at `~/aria/memory/self_grounding.jsonl`.**
  Every check (asked + skipped) appends a row. Operator should review
  this weekly to tune `threshold` (default 0.7) — too many `asked=true`
  on obviously-fine actions means raise the threshold; too many
  destructive runs slipping through means lower it.
* **Webhook listener is operator-launched, not auto-started.**
  Default bind is `127.0.0.1:8421`. Open to LAN with `--bind 0.0.0.0`
  or Tailscale's IP only after configuring secrets. Empty-secret
  channels return 503 ("channel not configured").
* **Webhook routes are registered via `app.router.add_route`, not
  `app.add_api_route`.** Python 3.14's PEP 749 lazy annotations break
  FastAPI's introspection of closure-captured `Request` parameters.
  Don't switch back to `@app.post(...)` decorators with type-annotated
  closure params — the test suite caught this and the workaround is
  permanent.
* **GitHub webhooks need `X-Hub-Signature-256: sha256=<hex>`.** The
  prefix is mandatory. Stripe webhooks need `t=<unix>,v1=<hex>` with
  300s default tolerance. Tasker / manual webhooks need
  `Authorization: Bearer <secret>`. All three use
  `hmac.compare_digest` to dodge timing attacks.
* **`webhooks` block in `identity.yaml`.** Add per-channel secrets:
  ```yaml
  webhooks:
    github_secret: "..."
    tasker_secret: "..."
    manual_secret: "..."
  ```
  Reload requires a listener restart — secrets are read once at
  startup.


## v12 Phase K — Phone agent v2 (composable, deferred) (2026-05-31)

* **The skill ships `enabled: false`.** The executor returns
  `[BLOCKED] phone_agent_v2 — Skill is currently deferred` on
  dispatch. Activation is a manifest flip + bridge daemon start;
  the body is fully tested.
* **OCR is the find-by-text engine, not UI Automator.** Decided
  intentionally — UI Automator breaks on Flutter / native GL apps;
  OCR over a screenshot works on every app at the cost of ~1-3s per
  find on CPU. EasyOCR Reader is cached per-process so subsequent
  calls are fast.
* **EasyOCR cold-start is ~3-4s.** First `tap`/`find`/etc. call pays
  it. Don't tighten the executor timeout below 30s for the first
  call after a fresh process.
* **`gpu=False` for EasyOCR is deliberate.** Keeps the GPU free for
  the brain. Single-LLM-resident rule still applies even on the
  phone path.
* **Hindi (Devanagari) OCR is supported.** The Reader is loaded with
  `("en", "hi")` so labels in either language match. Don't drop
  `hi` — apps localized to Hindi (Paytm, WhatsApp Hindi) need it.
* **The IPC bridge socket is `/tmp/aria_bridge.sock`.** This is the
  same path the standalone `~/aria/phone_skill` CLI uses. The bridge
  daemon (`skills/android_root_agent.py`) is operator-launched, not
  spawned by the brain.
* **`phone_bridge.PhoneBridge` is failure-closed.** Every method
  returns `ERROR:`-prefixed strings (or `None` for `battery_level`)
  on bridge failure. The skill body checks for that prefix.
* **Verifier sentinel is `phone:`.** Every success line begins with
  it. Every failure line begins with `[ERROR] phone:`. The brain
  quotes verbatim.
* **Trust tier 2 — Phase W self-grounding does NOT fire.** Tap and
  type are reversible (mostly); the trust ladder's first-time
  dry-run + confirm covers the safety floor. For tier-3 phone
  actions (factory reset, payment confirm), wrap a thin tier-3
  skill on top.
* **Notification mirror rides the `manual` webhook channel.** The
  bridge daemon POSTs `{"kind": "phone_notif", "app": ..., "title":
  ..., "body": ...}` to `/webhook/manual` with the bearer secret;
  the synthetic-prompt builder formats it as
  `[webhook:phone] notif from <app>: <title>: <body>`.
* **Don't write a separate "phone notification" channel.** Reusing
  `manual` keeps secrets count down and the existing replay
  protection / HMAC verification applies unchanged.
