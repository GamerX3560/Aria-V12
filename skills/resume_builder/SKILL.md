---
name: resume_builder
description: Generate ATS-compliant resume PDF from identity.yaml via RenderCV
priority: USER_INPUT
trust_tier: 1
tos_risk: low
enabled: true
verifies:
- kind: exit_code
  spec: "0"
- kind: output_matches
  spec: "^Resume rendered: .+\\.pdf$"
inputs:
- output
- theme
- polish
outputs: <output-pdf>
tags:
- earnings
- resume
- career
- rendercv
examples:
- build me a resume pdf
- generate a resume with the engineeringresumes theme
- rebuild resume.pdf with a polished bullet rewrite
---

# resume_builder

Builds an ATS-compliant resume PDF from `identity.yaml` (with optional
Memory Tree enrichment from `domains/work/`) using RenderCV (Apache
2.0, bundles Typst).

## CLI

```
python3 ~/aria/skills/resume_builder/skill.py
       --output ~/aria/out/resume.pdf
       [--theme engineeringresumes|classic|sb2nov|moderncv|engineeringclassic]
       [--polish]
```

* `--output PATH` — destination for the rendered PDF (parent directory
  created if missing).
* `--theme NAME` — RenderCV theme. Defaults to `engineeringresumes`
  (single-column, ATS-tested by upstream).
* `--polish` — opt-in pass that submits each bullet through the brain
  (Ollama, BATCH priority) for an ATS-friendly rewrite. **Off by
  default.** Fail-open: any model failure or schema violation keeps
  the original bullet. Off keeps the path 100 % offline.

## Behaviour

* Reads `identity.yaml` for `profile`, `education`, `skills`,
  `projects`, `experience`. Skips `FILL_IN` placeholders cleanly.
* Optional enrichment from `domains/work/` Memory Tree leaves (when
  populated). Currently best-effort; turns into real signal once
  Phase F integrations land.
* Writes a RenderCV-compliant YAML to
  `<output-dir>/_rendercv_input.yaml`, invokes
  `rendercv render <yaml>`, locates the output PDF, copies it to
  `--output`, and prints `Resume rendered: <path>` on success.
* On RenderCV failure, prints the captured stderr (truncated to 2 kB)
  and exits 1 — verifier marks `[UNVERIFIED]`.
