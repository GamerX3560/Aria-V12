---
name: phone_agent_v2
description: Composable phone agent — open apps, tap by text via OCR, type, scroll, screenshot, with verifier-aware envelopes
priority: SERVICE
status: deferred
enabled: false
trust_tier: 2
tos_risk: medium
verifies:
- kind: exit_code
  spec: "0"
- kind: output_contains
  spec: "phone:"
inputs:
- subcommand
- target
- text
outputs: phone state line + screenshot path
tags:
- phone
- android
- agentic
- composable
examples:
- open WhatsApp on my phone
- find the "Send" button on my screen and tap it
- screenshot my phone and OCR what's on screen
---

# phone_agent_v2 — composable phone agent

> **Status:** built but DEFERRED — `enabled: false` until the operator
> wires the bridge daemon. To activate:
>
> 1. Start the bridge: `cd ~/aria && python3 -m skills.android_root_agent &`
> 2. Confirm: `~/aria/phone_skill status`
> 3. Flip this manifest to `enabled: true` and `status: active`.
>
> When `enabled: false`, the skill is registered but the executor
> returns a `[BLOCKED] phone_agent_v2 — disabled` envelope on dispatch
> instead of running.

This skill composes the existing `phone_skill` primitives + EasyOCR
text-finding + the IPC bridge at `/tmp/aria_bridge.sock` into a single
verifier-aware surface the brain can dispatch.

## What's inside

* **`core/phone_bridge.py`** — Python wrapper around the Unix socket
  bridge. Exposes `tap`, `swipe`, `type_text`, `keyevent`, `screenshot`,
  `launch`, `force_stop`, `battery_level`, etc.
* **`core/phone_ocr.py`** — EasyOCR-based `find_text` returns sorted
  `Match` objects with centre-tap coordinates. Supports English +
  Hindi (Devanagari) so labels in either language work.
* **`skills/phone_agent_v2/skill.py`** — argparse front-end that
  composes the two into 8 verbs:
    * `status` — bridge + battery health
    * `open <app>` — launch by friendly name (uses `phone_skill`'s
      package map)
    * `close <app>` — force-stop
    * `screenshot` — pull a fresh screen → `/tmp/phone_screen.png`
    * `tap <text>` — OCR the screen, find best match for `<text>`,
      tap centre. Fails closed if nothing matches above the
      confidence threshold.
    * `type <text>` — synthetic key events
    * `scroll <up|down>` — vertical swipe
    * `find <text>` — OCR + return top-3 matches as JSON without
      tapping (preview mode)
    * `battery` — level + charge state

## CLI

```
python3 ~/aria/skills/phone_agent_v2/skill.py status
python3 ~/aria/skills/phone_agent_v2/skill.py open whatsapp
python3 ~/aria/skills/phone_agent_v2/skill.py screenshot
python3 ~/aria/skills/phone_agent_v2/skill.py tap "New chat"
python3 ~/aria/skills/phone_agent_v2/skill.py type "hello there"
python3 ~/aria/skills/phone_agent_v2/skill.py find "Send"
python3 ~/aria/skills/phone_agent_v2/skill.py scroll down
python3 ~/aria/skills/phone_agent_v2/skill.py battery
```

## Verifier rules

* `exit_code == 0`
* `output_contains "phone:"` — every successful path prints exactly
  one line beginning with `phone:` (e.g. `phone: opened whatsapp`,
  `phone: tapped "Send" at (540, 1820)`, `phone: battery 87% Charging`)

The brain quotes that line verbatim. Failure paths print
`[ERROR] phone:` so the verifier marks the run as `[UNVERIFIED]` and
the brain narrates the truth.

## Trust posture

* **Tier 2** — outbound writes (tapping, typing) need dry-run + confirm
  the first time per shape. Auto-promotes to tier 1 after N successful
  confirmations of the same shape.
* The brain's self-grounding gate (Phase W) does NOT fire here because
  tier-2 isn't the destructive class. For tier-3 phone actions
  (factory reset, payment confirmation), wrap a thin tier-3 skill on
  top of this one.

## Toolset for personas

The Director persona can dispatch this directly. The Career persona
shouldn't (LinkedIn / GitHub work goes through the desktop browser
adapters, not the phone). The Health persona may use it for fitness-
tracker readouts via `tap` + `screenshot` + OCR.

## Deferral rationale

The bridge daemon (`skills/android_root_agent.py`) needs operator-side
setup (Tailscale auth, KernelSU root permission, autostart on phone
boot). The skill body itself is self-contained and tested; the
operator's `enabled: false` keeps it dormant until that setup happens.

## Notification mirror

A separate, optional path: when the bridge daemon receives a
notification on the phone, it can POST to ARIA's webhook listener at
`/webhook/manual` with a Bearer token (configured per
`identity.yaml.webhooks.manual_secret`). The synthetic prompt becomes
`[webhook:manual] phone notif: <app> <title> <body>` and flows into
the brain at `Priority.SERVICE`.

See `.kiro/specs/aria-v12-vision/research-2026-05-31-part2.md` § 3 for
the full reactivation rationale.
