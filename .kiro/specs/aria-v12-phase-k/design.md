# ARIA v12 Phase K — Phone agent v2 — Design

> Reactivates the deferred phone integration. The composable agentic
> layer over the existing IPC bridge. Code built + tested in this
> session; ``enabled: false`` keeps it dormant until operator flips
> the switch.

## 1. Where this fits

The existing `~/aria/phone_skill` CLI is a deterministic shell wrapper
around a JSON-over-Unix-socket bridge at `/tmp/aria_bridge.sock`. The
bridge daemon (`skills/android_root_agent.py`) handles the Tailscale
WebSocket back to a KernelSU-rooted Android phone.

What was missing was the **composable** layer: a brain-dispatchable
verifier-aware skill that can chain bridge + OCR into multi-step
tasks like "open WhatsApp, find Pranay's chat, type 'running late',
hit Send."

That's what Phase K ships.

## 2. Module layout

```
core/phone_bridge.py            # Programmatic IPC wrapper (singleton)
core/phone_ocr.py               # EasyOCR find_text → Match coords
skills/phone_agent_v2/
├── SKILL.md                    # Anthropic spec, enabled: false
└── skill.py                    # 9-verb argparse front-end
services/webhook_listener.py    # +phone_notif synthetic-prompt path
```

## 3. Why these choices

### 3.1 OCR over UI Automator

I considered three approaches for "tap by text label":

1. **`uiautomator dump`** — extracts the view hierarchy XML. Most
   accurate, but breaks on apps that use custom-drawn surfaces
   (WhatsApp media viewers, web browsers, anything Flutter / native
   GL).
2. **Accessibility services** — most reliable, but requires a
   dedicated APK on the phone with Accessibility permission, plus
   IPC plumbing to ARIA.
3. **OCR over screenshot** — works on every app including Flutter /
   game UIs, but slower (~1-3s per find on CPU) and lossy on tiny
   text.

Phase K picks #3 because:
- The screenshot path already works through the bridge.
- EasyOCR with `gpu=False` keeps the brain's GPU free.
- Hindi script support is built in (Devanagari).
- Computer-use research in 2026 is converging on screenshot-driven
  approaches for exactly the cross-app reliability reason. (See
  [DroidClaw](https://medium.com/write-a-catalyst/from-openclaw-to-droidclaw-your-friendly-guide-to-android-ai-automation-2b17de9ed67f),
  rephrased for licensing compliance.)

When latency matters more than reliability, Phase K.2 can layer a
`uiautomator` fast-path that falls back to OCR.

### 3.2 Reuse the existing bridge

The IPC bridge protocol already works. Wrapping it as a Python class
adds zero risk and gives test mockability. The phone-side daemon
(`android_root_agent.py`) is unchanged.

### 3.3 EasyOCR over PaddleOCR / Tesseract

EasyOCR is already a dep (`screenshot_agent` uses it). Tesseract has
weaker mixed-script handling. PaddleOCR is faster but adds a heavy
GPU dep. EasyOCR is the right floor for v12.

### 3.4 Verifier "phone:" sentinel

Every successful path prints exactly one line starting with `phone:`.
The brain quotes that line verbatim. The pattern matches the existing
`screenshot_agent` and `git_status_aria` skills shipped in Phase B.

## 4. Score function

```
substring_match: score = ocr_confidence
fuzzy_match:     score = ocr_confidence × jaccard(haystack_tokens, needle_tokens)
                 where jaccard ≥ 0.5 to be considered a match
```

Sort descending. `find_first` returns the top match or None.

## 5. Notification mirror

The `manual` channel of the Phase T webhook listener already accepts
arbitrary Bearer-authenticated payloads. The synthetic-prompt builder
gains one branch: when `kind == "phone_notif"` is set, format as
`[webhook:phone] notif from <app>: <title>: <body>` so the brain
parses it as a phone event rather than a generic manual prompt.

The bridge daemon (operator-side) is responsible for hooking Android's
`NotificationListenerService` and posting the payload. ARIA's side is
a one-line prompt-format extension; the existing HMAC + replay
protection covers it.

## 6. Trust posture

- **Tier 2 default** — outbound (tapping, typing) needs dry-run +
  confirm the first time per input shape. Auto-promotes to tier 1
  after N successful confirmations of the same shape (existing
  trust ladder behaviour, unchanged).
- **Phase W self-grounding does NOT fire** because tier-2 isn't the
  destructive class. For tier-3 phone actions (factory reset,
  payment confirm), wrap a thin tier-3 skill on top.

## 7. Reactivation flow (operator-side)

```bash
# 1. Confirm the bridge daemon is running
~/aria/phone_skill status

# 2. If not, start it (existing systemd-user unit)
systemctl --user start aria-phone-bridge

# 3. Flip the manifest
$EDITOR ~/aria/skills/phone_agent_v2/SKILL.md
# Change:
#   enabled: false       →  enabled: true
#   status: deferred     →  status: active

# 4. Reload registry
aria skills reload phone_agent_v2

# 5. Sanity-probe
python3 ~/aria/skills/phone_agent_v2/skill.py status
# Expected: phone: connected — battery <NN>%

# 6. Optional: notification-mirror via webhooks
# Add to identity.yaml:
#   webhooks:
#     manual_secret: "<long random string>"
# Configure the bridge daemon to POST notifications to
#   http://gamerx.local:8421/webhook/manual
# with Authorization: Bearer <secret> and the phone_notif payload.
```

## 8. Risks + mitigations

- **OCR mistakes a similar label.** Mitigated by `--min-confidence`
  knob (default 0.3, tunable); fuzzy matches require Jaccard ≥ 0.5;
  `find` preview lets the operator see top-3 before committing to a
  tap.
- **Coordinate space changes between phones.** The skill uses
  device-relative coordinates returned by OCR — no hardcoded pixel
  positions. Scroll uses canonical 1080p centre coordinates which
  work on most modern Android.
- **Bridge daemon crashes mid-task.** The IPC wrapper is failure-
  closed — every method returns ``ERROR:`` strings. Skill exits 1
  with a verifier-friendly `[ERROR] phone:` line.
- **EasyOCR cold start (~3-4s).** Reader is cached per-process. The
  first call pays the cost; subsequent calls are sub-second.

## 9. Out of scope (Phase K.2+)

- UI Automator fast path (XML view hierarchy) for known apps.
- Phone-side Accessibility service.
- ML-classified "what's on screen" rather than just text matching.
- Phone-driven WhatsApp message-send wrapper at tier-3.
- Battery-aware polling (skip when < 20% on the phone).
- ToS-risk tagging per-app (WhatsApp automation has higher risk
  than Settings navigation).
