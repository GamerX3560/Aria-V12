---
name: phone_agent_v2
description: Phone agent v2 (composable) — DEFERRED placeholder; phone wiring skipped for v12.0 per operator instruction.
priority: SERVICE
status: deferred
enabled: false
trust_tier: 2
tos_risk: medium
tags:
- phone
- deferred
- placeholder
examples:
- (disabled — see backlog.md for reactivation path)
---

# phone_agent_v2 (deferred)

> **Status:** deferred. Phone wiring is intentionally skipped for v12.0
> per operator instruction. The `phone_skill` CLI primitives at
> `~/aria/phone_skill` remain on disk and can still be invoked manually.

This SKILL.md is a placeholder so the registry surfaces the capability
with a `[DEFERRED]` tag instead of pretending it doesn't exist. The
brain will not dispatch to this skill while `enabled: false`.

## Reactivation path

When the operator is ready to wire the phone agentic layer back in:

1. Confirm setup readiness (Tailscale check, ADB authorization, scrcpy
   daemon, `~/aria/phone_skill` primitives reachable).
2. Resurrect Phase K from `.kiro/specs/aria-v12-vision/backlog.md`
   into `roadmap.md`.
3. Re-introduce the phone integration tile in `identity.yaml`.
4. Run the auto-fetch sweep once to backfill
   `memory/tree/domains/personal/phone/`.
5. Flip `enabled: true` and `status: active` here, plus add a real
   `body: skill.py` plus `verifies:` block once the agent loop is
   implemented.

The Memory Tree branch placeholder lives at
`memory/tree/domains/personal/phone/.gitkeep` so reactivation doesn't
disrupt fold history.

See `.kiro/specs/aria-v12-vision/research-2026-05-31-part2.md` § 3 for
the full deferral rationale.
