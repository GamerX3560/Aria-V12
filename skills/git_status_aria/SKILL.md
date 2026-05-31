---
name: git_status_aria
description: Quote-verbatim git status of the ARIA repo (branch + porcelain summary), no paraphrase.
priority: USER_INPUT
cli: python3 ~/aria/skills/git_status_aria.py [--repo PATH]
tags:
- system
- code
verifies:
  - kind: exit_code
    spec: "0"
  - kind: output_matches
    spec: "^branch: "
trust_tier: 0
examples:
  - what is the git status of ~/aria
  - is anything uncommitted in aria
---

# git_status_aria

Closes the field-test ``git_status_aria`` "stale info" failure: the
brain was paraphrasing `git status` and reporting "up to date" when the
working tree had 100+ uncommitted files.

The body emits a deterministic block:

```
branch: <branch>
upstream: <upstream-or-(none)>
ahead: <N>  behind: <N>
modified: <N>  added: <N>  deleted: <N>  untracked: <N>
last_commit: <short> <subject>
```

The verifier rule ``output_matches: ^branch: `` plus the exact-shape
report makes it impossible for the brain to invent a status. The brain
then reproduces this block in its reply prefixed with ``[VERIFIED]``.
