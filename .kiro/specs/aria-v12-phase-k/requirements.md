# ARIA v12 Phase K — Phone agent v2 (composable)

> Reactivates the deferred phone integration. The skill code is
> built and tested; ``enabled: false`` keeps it dormant until the
> operator wires the on-phone bridge daemon (Tailscale + KernelSU
> root + bridge autostart). Flipping the manifest's `enabled: true`
> + `status: active` is the only operator action needed to bring it
> online.

## R1 — IPC bridge wrapper

### R1.1 Programmatic API around the existing socket
- A new ``core/phone_bridge.py`` SHALL expose ``PhoneBridge`` whose
  methods mirror the verbs of the standalone ``~/aria/phone_skill``
  CLI 1:1 (``shell``, ``screenshot``, ``tap``, ``swipe``,
  ``type_text``, ``keyevent``, ``home``, ``back``, ``recents``,
  ``launch``, ``force_stop``, ``battery_level``, ``battery_status``,
  ``status``, ``is_connected``).
- The wrapper SHALL talk to the existing IPC bridge at
  ``/tmp/aria_bridge.sock`` using the same JSON protocol.
- All methods SHALL be failure-closed — network errors return strings
  beginning with ``ERROR:`` (or ``None`` for ``battery_level``); the
  caller decides whether to abort.

### R1.2 Singleton
- ``get_bridge(socket_path)`` SHALL return a process-wide singleton.
  ``reset_bridge()`` is a test helper.

## R2 — OCR-driven element finder

### R2.1 EasyOCR with English + Hindi
- A new ``core/phone_ocr.py`` SHALL expose ``find_text(image_path,
  query)`` returning a list of ``Match`` objects sorted by score.
- The Reader SHALL be lazy-loaded with languages ``("en", "hi")`` and
  ``gpu=False`` so the GPU stays free for the brain.
- Hindi script support is REQUIRED — the operator's UI may render
  labels in Devanagari (e.g. WhatsApp Hindi, Paytm Hindi).

### R2.2 Match scoring
- Substring matches SHALL score = OCR confidence.
- Multi-token fuzzy matches SHALL score = OCR confidence × Jaccard
  intersection-over-union over word tokens.
- Matches below ``min_confidence`` (default 0.30) SHALL be dropped.

### R2.3 Failure-closed
- Any OCR error / missing image / EasyOCR not installed SHALL return
  ``[]``.

## R3 — Composable agentic skill

### R3.1 Verbs
- ``skills/phone_agent_v2/skill.py`` SHALL implement nine verbs:
    * ``status`` — bridge + battery health
    * ``open <app>`` — launch by friendly name (lifts the package map
      from ``phone_skill``)
    * ``close <app>`` — force-stop
    * ``screenshot`` — pull a fresh screen → ``/tmp/phone_screen.png``
    * ``tap <text>`` — OCR the screen, find best match for ``<text>``,
      tap centre. Fails closed if nothing matches above the
      confidence floor.
    * ``type <text>`` — synthetic input keys
    * ``scroll <up|down|left|right>`` — canonical-coordinate swipe
    * ``find <text>`` — OCR preview that returns top-N matches as JSON
      without tapping
    * ``battery`` — level + charge state

### R3.2 Verifier envelope
- Every successful path SHALL print exactly one line beginning with
  ``phone:`` (e.g. ``phone: tapped 'Send' at (540, 1820) confidence=0.92``).
- Every failure path SHALL print ``[ERROR] phone:`` and exit 1.
- Verifier rules: ``exit_code == 0`` AND ``output_contains "phone:"``.

### R3.3 Trust posture
- ``trust_tier: 2`` (OUTBOUND) — outbound writes need dry-run +
  confirm the first time per shape. Tier-3 wrappers (factory reset,
  payment confirm) ride on top later.

### R3.4 Deferred until operator confirms
- The manifest SHALL ship with ``enabled: false`` and
  ``status: deferred`` so the executor returns ``[BLOCKED]`` on
  dispatch.
- The reactivation path is documented in the manifest body.

## R4 — Notification mirror via webhook

### R4.1 Phone-notif payload via Phase T's `manual` channel
- The Phase T webhook listener at ``/webhook/manual`` SHALL recognize
  payloads with ``{"kind": "phone_notif", "app": ..., "title": ...,
  "body": ...}`` and produce a synthetic prompt of the form
  ``[webhook:phone] notif from <app>: <title>: <body>``.
- The bridge daemon (operator-side) is responsible for posting these
  payloads when an Android notification arrives.

## R5 — Cross-cutting

### R5.1 No new pip dep
- EasyOCR is already installed (used by `screenshot_agent`).
- All other plumbing uses stdlib + existing deps.

### R5.2 Tests
- ``tests/test_phone_bridge.py`` — 10 cases.
- ``tests/test_phone_ocr.py`` — 11 cases.
- ``tests/test_phone_agent_v2.py`` — 12 cases.
- ``tests/test_webhook_listener.py`` — +1 case for the phone-notif
  prompt.
- Total: 34 new tests. All mocked — no real ADB / phone needed.

### R5.3 No autostart
- The brain SHALL NOT start the bridge daemon on boot. The skill is
  ``enabled: false`` until the operator flips it; the bridge daemon
  itself remains an operator-launched process (existing systemd-user
  unit, unchanged).
