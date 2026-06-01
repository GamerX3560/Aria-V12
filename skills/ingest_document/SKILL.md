---
name: ingest_document
description: Ingest a PDF/DOCX/TXT/MD into the Memory Tree as a domain leaf with summary + full text
priority: USER_INPUT
trust_tier: 1
tos_risk: low
enabled: true
verifies:
- kind: exit_code
  spec: "0"
- kind: output_contains
  spec: "ingested:"
inputs:
- file
- domain
outputs: domains/<inferred>/<source>_<digest>.md
tags:
- documents
- pdf
- ingest
- knowledge
examples:
- ingest this PDF into my memory
- summarize and file ~/Downloads/contract.pdf
- save this docx as a leaf under research/papers
---

# ingest_document

Drop a file → ARIA pulls the text (vector PDF via `pypdf`, DOCX via
`python-docx`, plain text/markdown raw), TokenJuice-compresses it,
asks the brain for a 200-word distillation + key facts, and saves a
Memory Tree leaf at `domains/<inferred>/<source>_<digest>.md`.

## CLI

```
python3 ~/aria/skills/ingest_document/skill.py
       --file <path>
       [--domain <slug>]      # override inferred domain
```

## Behaviour

- **Domain inference** from filename + content keywords:
    - `resume`/`cv`/`curriculum` → `personal/career`
    - `paper`/`abstract`/`arxiv`/`bibliography` → `research/papers`
    - `invoice`/`receipt`/`statement` → `finance/receipts`
    - default → `documents/<slug>`
- **Summary**: brain @ BATCH priority distills to ≤ 200 words.
  Failure-closed — empty summary on brain error, full body still saved.
- **Verifier sentinel**: `ingested: <chars> chars from <path> → <leaf>`

## Trust posture

Tier 1 — read + summarize + write to local Memory Tree. No outbound.
