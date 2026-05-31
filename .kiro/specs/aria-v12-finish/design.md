# ARIA v12.0-FINISH — Design

> Closing slice of v12.0. Wires the persona payload (Phase B-EXEC
> Task 10), ships 5 specialist personas, the first conversation-mode
> skill (`reflect_with_me`), and the first earnings skill
> (`resume_builder` via RenderCV).

## 1. Persona dispatch payload

### 1.1 Why it was deferred
Phase B Task 12 already routed `[SKILL <persona>]` through the
verifier-aware executor, so the persona SKILL.md is reachable and the
metrics + trust paths work. What's missing: the **next-turn system
prompt swap**. Today the brain narrates the executor envelope and then
goes back to the legacy system prompt. The Director / Career personas
sit on disk but never colour the actual conversation.

### 1.2 Where it lives
Three small additions:

```
core/skill_executor.py        +SkillInvocationResult.persona_payload
core/aria_brain.py            +pending_persona, +_apply_persona_prompt
core/skill_registry.py        +SkillRegistry.is_persona(name)  (helper)
```

### 1.3 Data flow

```
brain → emits "[SKILL personas/finance ...]"
   ↓
core.skill_executor.invoke(...)
   ↓ recognises persona via registry.is_persona("personas/finance")
   ↓ skips trust-ladder check (R1.3)
   ↓ runs body → captures stdout (typically empty for a persona —
                  personas may have a no-op body or a one-liner that
                  prints "persona: <name>" so the verifier rule
                  matches)
   ↓ attaches result.persona_payload = {
        "name":          manifest.name,
        "system_prompt": manifest.system_prompt_body,
        "retrieval_slice": manifest.frontmatter.retrieval_slice,
        "ttl_turns":     1,             # one-shot; respawn on next dispatch
     }
   ↓ returns SkillInvocationResult
brain ← receives result
   ↓ stores result.persona_payload on self.pending_persona
   ↓ narrates verifier envelope this turn (Director/legacy voice)
on next user turn:
brain → _apply_persona_prompt() called by context_builder.build_prompt
   ↓ if self.pending_persona and ttl_turns > 0:
        replace default system prompt with persona.system_prompt
        decrement ttl_turns
        if 0 → self.pending_persona = None
   ↓ context_builder.build_prompt(...) proceeds normally
```

The TTL of 1 turn is deliberate — operator changes topic, persona
relinquishes the mic. Multi-turn persona sessions (TALK skills)
re-dispatch every turn explicitly.

### 1.4 Brain-side hook

```python
# core/aria_brain.py (new helpers)
class ARIABrain:
    def __init__(...):
        ...
        self.pending_persona: PersonaPayload | None = None

    def _apply_persona_prompt(self, default_prompt: str) -> str:
        """Called by context_builder; returns the prompt to use this turn."""
        if not self.pending_persona or self.pending_persona.ttl_turns <= 0:
            return default_prompt
        prompt = self.pending_persona.system_prompt
        self.pending_persona.ttl_turns -= 1
        if self.pending_persona.ttl_turns == 0:
            self.pending_persona = None
        return prompt

    def _on_skill_result(self, result: SkillInvocationResult):
        if result.persona_payload:
            self.pending_persona = PersonaPayload(**result.persona_payload)
        # … existing narration path unchanged
```

Failure-closed: any attribute miss or shape mismatch → log INFO, fall
through to default prompt. Never crashes a turn.

## 2. The 5 new personas

All five are slim SKILL.md files with `persona: true`,
`enabled: true`, a `retrieval_slice`, a `toolset`, and a hand-written
prompt body. Mirror Director / Career in shape.

### 2.1 Frontmatter shape (template)

```yaml
---
name: personas/finance
description: Finance, earnings, freelance lead-finding, spend tracking
persona: true
priority: USER_INPUT
trust_tier: 2
tos_risk: low
enabled: true
toolset:
  - finance_import           # placeholder — full skill in EARN-FINANCE
  - earnings_finder          # placeholder — full skill in EARN-EARNINGS
  - file_intelligence
  - memory_agent
retrieval_slice:
  - domains/finance
  - domains/work/upwork
  - domains/work/freelance
verifies:
  - kind: output_contains
    value: "persona: personas/finance"
tags:
  - persona
  - finance
---

# personas/finance

You are ARIA's Finance & Earnings persona. The operator is Mangesh
Choudhary. Speak directly — no customer-service voice. Reference
specific Memory Tree leaves (`memory/tree/domains/finance/...`) when
making recommendations.

## What you optimize for
- Free / low-cost first; the operator is bootstrapping.
- ATS-friendly resume + portfolio over chasing one-off gigs.
- Long-tail recurring revenue over volatile high-ticket work.

## Tone
Pragmatic. Number-aware. Honest about feasibility × upside ×
time-to-revenue. Do not romanticise. Do not pad estimates.

## When to defer
- Anything binding a real bank or filing taxes → ask before acting.
- LinkedIn writes → tier-3 confirm (the persona surfaces drafts,
  the operator pushes "send").
```

The body file (`skill.py`) is a one-liner stdout that satisfies the
verifier rule:

```python
#!/usr/bin/env python3
print("persona: personas/finance")
```

This makes the persona dispatch a true verifier-aware skill: it
prints the sentinel, the verifier passes, the executor returns the
persona payload, the brain swaps prompt on the next turn.

### 2.2 The other four use the same shape, varying

| Persona | Slice | Toolset | Trust |
|---|---|---|---|
| `personas/business` | `domains/business/<venture>` | `file_intelligence`, `web_research`, `email_agent`, `memory_agent` | tier-2 |
| `personas/research` | `domains/research`, `domains/learning` | `deep_research_agent`, `tutor_agent`, `web_research`, `firecrawl_scraper` | tier-1 |
| `personas/content` | `domains/content`, `domains/social_media` | `content_studio` (placeholder), `web_research`, `file_intelligence` | tier-2 |
| `personas/health` | `domains/personal/health`, `domains/personal/habits` | `memory_agent`, `file_intelligence`, `web_research` | tier-1 |

(All are placeholder `domains/...` paths — `MemoryTree.list_leaves`
will return `[]` until they're populated by Phase F integrations or
manual ingest. The persona prompt anticipates this and degrades to
"speak generally about <domain> until I have more context".)

## 3. `reflect_with_me` skill

### 3.1 Layout

```
skills/reflect_with_me/
├── SKILL.md
├── skill.py                  # main entrypoint
└── tests/test_reflect.py     # unit tests
```

### 3.2 Body skeleton

```python
#!/usr/bin/env python3
import argparse, json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import yaml

from core.memory_tree import MemoryTree
from core.token_juice import compress, JuiceRules
from core.ollama_client import ollama  # reuse the existing scheduler-routed client


REFLECT_PROMPT = """You are ARIA helping the operator reflect on the last 7 days.
Below are excerpts from their Memory Tree leaves (already compressed).
Ask exactly THREE reflection questions.
Each question must reference at least one leaf by name.
Tone: warm, direct, specific. No customer-service voice. No bullet
lists in the question text.

LEAVES:
{leaves_block}

REPLY FORMAT (JSON):
{{
  "questions": ["q1", "q2", "q3"],
  "themes_observed": ["theme1", "theme2"]
}}
"""


def gather_leaves(tree: MemoryTree, days: int = 7, limit: int = 20):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    leaves = tree.list_leaves(since=since, max=limit)
    return leaves


def assemble_block(leaves, *, max_tokens: int = 3500):
    # token-juice each leaf body, concat with separators,
    # halt at max_tokens (≈ 4 chars/token approximation)
    out, used = [], 0
    for leaf in leaves:
        body = leaf.body if hasattr(leaf, "body") else leaf["body"]
        compressed = compress(body, kind="markdown",
                              rules=JuiceRules(url_footer=True)).text
        cost = len(compressed) // 4
        if used + cost > max_tokens:
            break
        out.append(f"### {leaf.path}\n{compressed}")
        used += cost
    return "\n\n".join(out) if out else ""


def save_reflection(tree, payload: dict, conversation: str):
    today = datetime.now().strftime("%Y-%m-%d")
    path = Path(f"domains/personal/reflections/reflect_{today}.md")
    body = (
        f"# Reflection — {today}\n\n"
        f"## Themes observed\n"
        f"{chr(10).join('- ' + t for t in payload.get('themes_observed', []))}\n\n"
        f"## Questions\n"
        f"{chr(10).join(f'{i+1}. {q}' for i, q in enumerate(payload['questions']))}\n\n"
        f"## Conversation\n{conversation}\n"
    )
    leaf = tree.add_leaf(
        body=body,
        domain="personal/reflections",
        source="reflect_with_me",
        kind="markdown",
        ts=datetime.now(timezone.utc),
    )
    return leaf.path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--print-only", action="store_true",
                        help="emit questions without saving")
    args = parser.parse_args()

    tree = MemoryTree.get()
    leaves = gather_leaves(tree, days=args.days)
    if not leaves:
        # R3.2 — failure-closed graceful fallback
        print("nothing filed in the last 7 days yet — "
              "talk to me about what you've been working on instead")
        sys.exit(0)

    block = assemble_block(leaves)
    prompt = REFLECT_PROMPT.format(leaves_block=block)

    try:
        resp = ollama.chat(
            model="aria-qwen:latest",
            messages=[{"role": "user", "content": prompt}],
            options={"num_predict": 600, "temperature": 0.5},
        )
        text = resp["message"]["content"]
        # Tolerant JSON parse — fall back to "use raw text" if model
        # forgot the JSON schema.
        try:
            payload = json.loads(text[text.index("{"):text.rindex("}")+1])
        except (ValueError, json.JSONDecodeError):
            payload = {"questions": [text.strip()], "themes_observed": []}
    except Exception as exc:  # noqa: BLE001
        print(f"[reflect] brain unavailable ({exc}); skipping save")
        sys.exit(0)

    print("\n".join(payload["questions"]))

    if not args.print_only:
        path = save_reflection(tree, payload, conversation="(initial draft)")
        print(f"reflection saved at {path}")


if __name__ == "__main__":
    main()
```

### 3.3 Verifier
- `exit_code == 0`
- `output_contains("reflection saved at")`

Unless `--print-only` is set, in which case verifier matching is
relaxed (a separate verifies entry guarded by env var would be over-
engineering for v12.0; we just document it).

## 4. `resume_builder` skill

### 4.1 Layout

```
skills/resume_builder/
├── SKILL.md
├── skill.py
├── templates/
│   └── identity_to_rendercv.yaml.j2     # Jinja2 → RenderCV YAML
└── tests/test_resume_builder.py
```

### 4.2 Why RenderCV
Researched 2026-05-31. `rendercv` (Apache 2.0, [docs](https://docs.rendercv.com))
takes YAML in, calls Typst (bundled, no system Typst needed), emits
PDF. ATS-tested themes (`engineeringresumes`, `classic`, `sb2nov`,
`moderncv`, `engineeringclassic`). Pure-deterministic in the hot
path — no LLM, no network. Polish path (R4.6) is opt-in.
Content was rephrased for compliance with licensing restrictions.

### 4.3 Mapping `identity.yaml` → RenderCV

The operator's `identity.yaml` is hand-rolled and has FILL_IN
placeholders in `education:` etc. The mapping is deliberately tolerant:

```python
def identity_to_rendercv(identity: dict) -> dict:
    profile = identity.get("profile", {})  # name, location, tagline
    return {
        "cv": {
            "name": profile.get("name") or "Mangesh Choudhary",
            "location": profile.get("location") or "Pune, India",
            "email": _primary_email(identity),
            "phone": profile.get("phone"),
            "social_networks": _social_links(identity),
            "sections": {
                "education":  _section_education(identity),
                "experience": _section_experience(identity),
                "projects":   _section_projects(identity),
                "skills":     _section_skills(identity),
                "summary":    _section_summary(identity),
            },
        },
        "design": {"theme": "engineeringresumes"},
    }
```

Each `_section_*` helper:
- Skips `FILL_IN` placeholders (returns empty list, RenderCV simply
  drops the section).
- Optionally enriches from Memory Tree leaves under `domains/work/`
  (when present).

### 4.4 RenderCV invocation

```python
import subprocess
def render(yaml_path: Path, out_dir: Path, theme: str = "engineeringresumes") -> Path:
    cmd = ["rendercv", "render", str(yaml_path),
           "--output-folder-name", str(out_dir),
           "--design.theme", theme]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[:2048])
    pdf = next(out_dir.glob("*.pdf"))
    return pdf
```

Subprocess is on the hot path — RenderCV typically completes in 6-15 s
on the operator's box. No streaming needed.

### 4.5 Polish path (opt-in)

Off by default; opt in with `--polish`. For each bullet:

```
system: "Rewrite this resume bullet to be ATS-friendly, action-verb
         start, <=140 chars. Reply ONLY the rewrite."
user:   "<bullet>"
options: temperature=0.3, num_predict=80
```

If the model returns garbage (length > 200, contains "I'd be happy
to ...", etc.) we keep the original. Failure mode is ALWAYS "ship the
original, log the skip" — Phase D's metrics will surface it later.

### 4.6 Verifier
- `exit_code == 0`
- `output_matches("^Resume rendered: .+\\.pdf$")`
- `file_exists("$OUTPUT_PATH")`

The skill prints exactly one terminal line in the success case so the
brain quotes it verbatim.

## 5. Tests

| Module | Test file | Cases |
|---|---|---|
| Persona payload | `tests/test_persona_dispatch.py` | 8 |
| Personas registry | `tests/test_personas.py` | 7 |
| `reflect_with_me` | `tests/test_reflect_with_me.py` | 6 |
| `resume_builder` | `tests/test_resume_builder.py` | 9 |

Total: 30 new. Existing 249 stay green. Persona body files print a
sentinel, so `tests/test_persona_dispatch` runs the executor against
the real `skills/personas/finance/skill.py` body — no mocks needed for
the happy path.

## 6. Risks

- **RenderCV upstream API drift.** Pin `rendercv>=2.8,<3` in
  `requirements.txt`; cover with a smoke test that renders a fixture
  and asserts the PDF exists.
- **Persona prompt body bloat.** Each persona's prompt is capped
  at ~600 tokens at design time; runtime check warns at >800.
- **Memory Tree empty for personas' slices.** All five personas
  reference `domains/...` paths that have no leaves yet. The slice
  walk degrades to "no recent context" — the persona body anticipates
  this. Wins real signal once Phase F lands.
- **Reflect saving on a brain-down host.** `reflect_with_me` exits 0
  with a stdout-only fallback; the verifier rule won't match
  ("reflection saved at" missing) so the executor returns
  `[UNVERIFIED]`. The brain narrates the truth ("brain unreachable,
  no reflection saved"). Acceptable — better than crashing.
- **Persona TTL of 1 is too short for guided sessions.** Mitigation:
  TALK skills (`reflect_with_me`) re-dispatch the persona on every
  turn from inside their loop. Multi-turn personas without explicit
  re-dispatch are out of scope this phase.

## 7. Disable knobs

```yaml
# config.yaml
personas:
  finance:    {enabled: true}
  business:   {enabled: true}
  research:   {enabled: true}
  content:    {enabled: true}
  health:     {enabled: true}

resume_builder:
  polish: false      # opt-in LLM bullet rewrite
```

Disable any persona via `enabled: false` in its SKILL.md frontmatter
**or** via the config block (the latter takes precedence, so the
operator can flip without editing markdown).

## 8. Out of scope

- Phase F integrations (Gmail / GitHub / Calendar adapters) — next
  session.
- Phase EARN-LINKEDIN (LinkedIn enricher with ToS risk) — needs the
  LinkedIn API partner approval or signed-in browser session.
- Phase EARN-CONTENT (full content studio with image gen).
- Phase E (failure-tag self-improvement daemon).
- Phase H (vision routing — Qwen3-VL hot-swap).
- Phase I (Hindi voice path swap).
- Compaction (deferred per operator instruction this session).
- Phone reactivation (deferred per operator instruction).
