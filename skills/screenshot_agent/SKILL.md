---
name: screenshot_agent
description: Wayland screenshot via grim (full screen, region, focused window). Saves to a path the brain quotes verbatim.
priority: USER_INPUT
cli: python3 ~/aria/skills/screenshot_agent.py [path] [--region|--window]
tags:
- media
- system
- wayland
verifies:
  - kind: exit_code
    spec: "0"
  - kind: output_matches
    spec: "^saved: "
    description: 'Body always emits saved: <abs path> on success.'
trust_tier: 1
examples:
  - take a screenshot of my screen and save it to /tmp/aria_field_test.png
  - screenshot the focused window
---

# screenshot_agent

Closes the field-test ``screenshot`` failure. Wraps ``grim`` (with
``slurp`` for region selection) and emits a deterministic single-line
result the brain quotes verbatim.

## Output contract

* `saved: /tmp/aria_field_test.png` on success
* `ERROR: <reason>` on failure (so the verifier flips
  ``[VERIFIED] → [UNVERIFIED]``)

## Legacy CLI

`python3 ~/aria/skills/screenshot_agent.py [path] [--region|--window]`
