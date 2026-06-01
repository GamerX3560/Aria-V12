# Implementation Plan: ARIA v12 Phase K — Phone agent v2

## Overview

5 tasks. Bridge wrapper + OCR finder are independent; the agentic
skill composes them; webhook gets one phone-notif prompt branch;
docs + tests close the slice. No new pip dep.

The skill ships ``enabled: false`` so the executor returns ``[BLOCKED]``
on dispatch until the operator flips it. The code is fully tested
(33 new test cases) so the flip is the *only* operator action
required to bring it online.

## Tasks

- [x] 1. **`core/phone_bridge.py`**
  - `PhoneBridge` dataclass + `_send` JSON-over-Unix-socket helper.
  - 13 verbs mirroring `phone_skill` CLI 1:1.
  - Singleton via `get_bridge` / `reset_bridge`.
  - Failure-closed (returns `ERROR:` strings, never raises).
  - _Requirements: R1.1, R1.2_
  - **Done.**

- [x] 2. **`core/phone_ocr.py`**
  - EasyOCR Reader cached per-process, languages `("en", "hi")`,
    `gpu=False`.
  - `find_text` substring + Jaccard fuzzy scoring.
  - `find_first` convenience wrapper.
  - Failure-closed (returns `[]`).
  - _Requirements: R2.1, R2.2, R2.3_
  - **Done.**

- [x] 3. **`skills/phone_agent_v2/{SKILL.md,skill.py}`**
  - 9 argparse verbs: status / open / close / screenshot / tap /
    type / scroll / find / battery.
  - Verifier rules: `exit_code == 0` + `output_contains "phone:"`.
  - Friendly app-name → package map (lifted from `phone_skill`).
  - `enabled: false`, `status: deferred` — operator flips manually.
  - _Requirements: R3.1, R3.2, R3.3, R3.4_
  - **Done.**

- [x] 4. **Webhook phone-notif branch**
  - File: `services/webhook_listener.py` extension.
  - When `manual` channel receives `{"kind": "phone_notif", ...}`,
    synthetic prompt becomes
    `[webhook:phone] notif from <app>: <title>: <body>`.
  - File: `tests/test_webhook_listener.py` — +1 case.
  - _Requirements: R4.1_
  - **Done.**

- [x] 5. **Tests + closeout**
  - `tests/test_phone_bridge.py` — 10 cases (10 pass).
  - `tests/test_phone_ocr.py` — 11 cases (11 pass).
  - `tests/test_phone_agent_v2.py` — 12 cases (12 pass).
  - `tests/test_webhook_listener.py` — +1 case (20 total).
  - Live integration test deferred to operator (needs the bridge
    daemon running).
  - **Done.**

## Task Dependency Graph

```json
{
  "waves": [
    {"name": "Bridge", "tasks": [1], "rationale": "Foundation."},
    {"name": "OCR", "tasks": [2], "rationale": "Independent."},
    {"name": "Skill", "tasks": [3], "rationale": "Composes 1 + 2."},
    {"name": "Webhook + closeout", "tasks": [4, 5], "rationale": "Independent."}
  ],
  "criticalPath": [1, 2, 3, 5],
  "parallelizable": [4]
}
```
