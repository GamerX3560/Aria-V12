---
name: daily_briefing
description: 60-second TTS-friendly morning summary — weather + calendar + email + goals + GitHub + close
priority: USER_INPUT
trust_tier: 1
tos_risk: low
enabled: true
verifies:
- kind: exit_code
  spec: "0"
- kind: output_contains
  spec: "briefing saved at"
inputs:
- speak
- max_chars
outputs: domains/personal/briefings/brief_<yyyy-mm-dd>.md
tags:
- briefing
- morning
- daemon
examples:
- give me my morning briefing
- aria brief now
- run a daily briefing and speak it
---

# daily_briefing

60-second TTS-friendly morning summary covering: weather (via wttr.in,
no API key), today's calendar (from Memory Tree if filed), unread email
count (from latest triage leaf), top-3 standing goals, top-3 GitHub
events from the last 24h, plus a one-line motivational close.

## CLI

```
python3 ~/aria/skills/daily_briefing/skill.py
       [--speak]                # pipe through Supertonic TTS
       [--max-chars 800]        # TTS budget cap
       [--location "Pune,IN"]   # wttr.in query
```

## Behaviour

- Each section is **failure-closed** — wttr down, no calendar leaves,
  empty goals, etc. → that section is silently skipped. Briefing
  always emits *something*.
- Saves a leaf at `domains/personal/briefings/brief_<yyyy-mm-dd>.md`
  for audit + Memory Tree retrieval.
- Verifier sentinel: `briefing saved at <path>`.

## Trust tier

`1` — read-only fetches + local tree write.
