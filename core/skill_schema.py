"""
ARIA v12 — SKILL.md schema (Anthropic agent skills spec, our flavor)
══════════════════════════════════════════════════════════════════════
Source of truth for the YAML frontmatter at the top of every
``skills/<name>/SKILL.md`` file.

Anthropic's open spec lets us:
  - declare progressive-disclosure metadata so the brain only loads the
    body of a skill once it's *triggered*
  - hang scripts, schemas, prompts, and tests next to the skill
  - bind execution to a verifier contract so the brain quotes verbatim

We extend the spec with three ARIA-specific concepts:

* ``priority`` — which scheduler queue this skill runs at
  (``VOICE`` / ``USER_INPUT`` / ``SERVICE`` / ``BATCH``)
* ``trust_tier`` — 0..4, drives dry-run + confirmation behaviour through
  the trust ladder (``core/trust_ladder.py``)
* ``verifies`` — declarative rules the executor evaluates against
  stdout/exit/fs *before* the brain narrates a result

Used by:
  - ``core/skill_registry.py``   (parses + caches every SKILL.md)
  - ``core/skill_executor.py``   (consumes ``verifies`` + ``trust_tier``)
  - ``tools/skill_migrator.py``  (writes new SKILL.md files)
  - ``bin/aria skills …``        (renders the manifest)

This module is pure data. No I/O outside of ``parse_skill_md`` /
``render_skill_md``.
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import IntEnum
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

# ────────────────────────────────────────────────────────────────────────
#  Enums + atom types
# ────────────────────────────────────────────────────────────────────────


class TrustTier(IntEnum):
    """Action class declared by a skill. Drives the trust ladder.

    0 — read-only / observe (logs, status, diagnostics)
    1 — reversible side effect (write a draft, save to vault)
    2 — outbound non-destructive (send draft, post to a queue)
    3 — destructive / financial (delete, transfer, public post)
    4 — first-time tool — operator must explicitly approve once
    """

    READ_ONLY = 0
    REVERSIBLE = 1
    OUTBOUND = 2
    DESTRUCTIVE = 3
    FIRST_TIME = 4


VerifierKind = Literal[
    "exit_code",
    "output_matches",
    "output_contains",
    "file_exists",
    "file_changed",
    "json_field",
]


class VerifierRule(BaseModel):
    """One declarative verifier rule.

    The ``spec`` field is interpreted by ``core/skill_verifier.py``
    according to ``kind``.  Examples::

        VerifierRule(kind="exit_code",        spec="0")
        VerifierRule(kind="output_matches",   spec=r"^Triaged \\d+ messages$")
        VerifierRule(kind="output_contains",  spec="✓")
        VerifierRule(kind="file_exists",      spec="/tmp/aria_field_test.png")
        VerifierRule(kind="file_changed",     spec="~/aria/config.yaml")
        VerifierRule(kind="json_field",       spec="result.success == true")
    """

    model_config = ConfigDict(extra="forbid")

    kind: VerifierKind
    spec: str
    description: Optional[str] = None


# ────────────────────────────────────────────────────────────────────────
#  Frontmatter
# ────────────────────────────────────────────────────────────────────────


class SkillFrontmatter(BaseModel):
    """The YAML block at the top of a SKILL.md file.

    Required: ``name``, ``description``.  Everything else has a sane
    default; absent keys do NOT crash the loader.
    """

    model_config = ConfigDict(extra="allow")  # tolerate forward-compat keys

    # ── identity
    name: str = Field(..., description="Lowercase snake_case identifier")
    description: str = Field(
        ..., description="One-sentence summary the brain reads at intent time"
    )
    version: str = "1.0.0"
    enabled: bool = True
    status: Literal["active", "experimental", "deferred", "deprecated"] = "active"

    # ── runtime
    priority: Literal["VOICE", "USER_INPUT", "SERVICE", "BATCH"] = "USER_INPUT"
    body: str = Field("skill.py", description="Body filename inside the skill folder")
    cli: Optional[str] = Field(
        None,
        description=(
            "Legacy CLI invocation pattern, kept verbatim for the back-compat "
            "shim and for SKILLS_REGISTRY.md regeneration."
        ),
    )

    # ── interface
    inputs: list[str] = Field(default_factory=list)
    outputs: Optional[str] = None
    examples: list[str] = Field(default_factory=list)

    # ── verification + trust
    verifies: list[VerifierRule] = Field(default_factory=list)
    trust_tier: TrustTier = TrustTier.REVERSIBLE
    trust_promotion_after: int = Field(
        3,
        description=(
            "After N successful confirmations of an identical input shape, "
            "the trust ladder auto-promotes the shape one tier lower."
        ),
    )
    requires_confirmation: bool = False
    tos_risk: Literal["low", "medium", "high"] = "low"

    # ── classification + search
    tags: list[str] = Field(default_factory=list)
    compress: Optional[dict[str, Any]] = Field(
        None,
        description="TokenJuice rule overlay (Phase C). Per-skill overrides for output compression.",
    )

    # ── persona-only fields (used when this skill is a persona)
    persona: bool = False
    retrieval_slice: list[str] = Field(default_factory=list)
    toolset: list[str] = Field(default_factory=list)
    system_prompt: Optional[str] = Field(
        None,
        description=(
            "Inline system prompt for personas. If absent, the loader looks "
            "for prompts/<name>.md inside the skill folder."
        ),
    )

    # ── migration provenance (set by tools/skill_migrator.py)
    legacy_path: Optional[str] = None
    legacy_description: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _name_is_snake_case(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", v):
            msg = (
                f"skill name {v!r} must be lowercase snake_case starting with a letter; "
                "got an invalid character"
            )
            raise ValueError(msg)
        return v

    @field_validator("description")
    @classmethod
    def _description_nonempty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("skill description must not be empty")
        return v

    @field_validator("trust_tier", mode="before")
    @classmethod
    def _tier_from_int(cls, v: Any) -> Any:
        # Allow plain ints in YAML.
        if isinstance(v, int) and not isinstance(v, TrustTier):
            return TrustTier(v)
        return v


# ────────────────────────────────────────────────────────────────────────
#  Manifest (frontmatter + filesystem context)
# ────────────────────────────────────────────────────────────────────────


class SkillManifest(BaseModel):
    """Frontmatter combined with on-disk paths and the body Markdown.

    Built by ``core/skill_registry.SkillRegistry.walk()``. Everything the
    brain needs to know about a skill at intent time lives here.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    frontmatter: SkillFrontmatter
    folder: Path
    skill_md_path: Path
    body_path: Path
    body_md: str = ""
    legacy_shim_path: Optional[Path] = None
    last_loaded_at: datetime = Field(default_factory=datetime.now)

    # Convenience accessors
    @property
    def name(self) -> str:
        return self.frontmatter.name

    @property
    def description(self) -> str:
        return self.frontmatter.description

    @property
    def enabled(self) -> bool:
        return self.frontmatter.enabled and self.frontmatter.status not in {
            "deferred",
            "deprecated",
        }

    @property
    def is_persona(self) -> bool:
        return self.frontmatter.persona

    def resolve_system_prompt(self) -> Optional[str]:
        """Return the persona's system prompt body.

        Lookup order (failure-closed: returns ``None`` on any error):
            1. ``frontmatter.system_prompt`` if inlined.
            2. ``<folder>/prompts/<short-name>.md`` (e.g.
               ``skills/personas/finance/prompts/finance.md``).
            3. ``<folder>/prompts/system.md``.
            4. ``self.body_md`` if non-empty (the markdown after the
               frontmatter).
        Only used when ``is_persona`` is True; the executor's persona
        path calls this. Other callers should treat ``None`` as
        "fall back to the default ARIA system prompt".
        """

        if not self.is_persona:
            return None

        inline = self.frontmatter.system_prompt
        if inline and inline.strip():
            return inline.strip()

        prompts_dir = self.folder / "prompts"
        # personas/finance → "finance"; reflect_with_me → "reflect_with_me"
        short = self.frontmatter.name.split("/", 1)[-1]
        for candidate in (prompts_dir / f"{short}.md", prompts_dir / "system.md"):
            try:
                if candidate.is_file():
                    text = candidate.read_text(encoding="utf-8").strip()
                    if text:
                        return text
            except Exception:  # pragma: no cover — any FS error is non-fatal
                continue

        if self.body_md and self.body_md.strip():
            return self.body_md.strip()

        return None


# ────────────────────────────────────────────────────────────────────────
#  Parse / render
# ────────────────────────────────────────────────────────────────────────

_FRONTMATTER_DELIM = re.compile(r"^---\s*$", re.MULTILINE)


class SkillParseError(Exception):
    """Raised when SKILL.md frontmatter cannot be parsed.

    The registry catches this per-skill, logs it, and skips the offending
    file — never crashes the brain.
    """


def split_frontmatter(text: str) -> tuple[str, str]:
    """Split ``text`` into ``(yaml_block, body_md)``.

    Returns ``("", text)`` when no frontmatter delimiters are found.
    """

    text = text.lstrip("\ufeff")  # tolerate UTF-8 BOM
    if not text.startswith("---"):
        return "", text

    parts = _FRONTMATTER_DELIM.split(text, maxsplit=2)
    # parts == ['', yaml_block, body] when frontmatter present
    if len(parts) < 3:
        return "", text
    return parts[1].strip("\n"), parts[2].lstrip("\n")


def parse_skill_md(path: Path) -> SkillManifest:
    """Parse a single SKILL.md file → SkillManifest.

    Raises ``SkillParseError`` on bad YAML or invalid frontmatter; the
    registry uses this to skip-and-log instead of crashing the brain.
    """

    if not path.exists():
        raise SkillParseError(f"SKILL.md not found at {path}")

    raw = path.read_text(encoding="utf-8")
    yaml_block, body_md = split_frontmatter(raw)
    if not yaml_block:
        raise SkillParseError(
            f"{path} is missing a YAML frontmatter block — start the file with '---'"
        )

    try:
        data = yaml.safe_load(yaml_block) or {}
    except yaml.YAMLError as exc:
        raise SkillParseError(f"YAML error in {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise SkillParseError(
            f"frontmatter in {path} must be a YAML mapping, got {type(data).__name__}"
        )

    try:
        frontmatter = SkillFrontmatter.model_validate(data)
    except ValidationError as exc:
        raise SkillParseError(
            f"frontmatter validation failed for {path}: {exc}"
        ) from exc

    folder = path.parent
    body_path = folder / frontmatter.body
    legacy_shim_path = folder.parent / f"{frontmatter.name}.py"

    return SkillManifest(
        frontmatter=frontmatter,
        folder=folder,
        skill_md_path=path,
        body_path=body_path,
        body_md=body_md,
        legacy_shim_path=legacy_shim_path if legacy_shim_path.exists() else None,
    )


def _yaml_dump(data: dict[str, Any]) -> str:
    """YAML dump tuned for human-readable SKILL.md output."""

    return yaml.safe_dump(
        data,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        width=88,
    )


def render_skill_md(
    frontmatter: SkillFrontmatter,
    body_md: str = "",
    *,
    drop_defaults: bool = True,
) -> str:
    """Render a SkillFrontmatter + body back into SKILL.md text.

    By default, fields whose value equals the schema default are
    omitted to keep the file lean. Set ``drop_defaults=False`` to dump
    the full record (useful for diffs in tests).
    """

    full = frontmatter.model_dump(mode="json", exclude_none=True)

    if drop_defaults:
        defaults = SkillFrontmatter(
            name=frontmatter.name, description=frontmatter.description
        ).model_dump(mode="json", exclude_none=True)

        compact: dict[str, Any] = {}
        for key, value in full.items():
            if key in {"name", "description"}:
                compact[key] = value
                continue
            if defaults.get(key) == value:
                continue
            compact[key] = value
        full = compact

    yaml_block = _yaml_dump(full).rstrip()
    body = body_md.rstrip()
    if body:
        return f"---\n{yaml_block}\n---\n\n{body}\n"
    return f"---\n{yaml_block}\n---\n"


# ────────────────────────────────────────────────────────────────────────
#  Helpers used elsewhere
# ────────────────────────────────────────────────────────────────────────


def schema_template() -> str:
    """Return a reference SKILL.md template as Markdown.

    Used by ``skills/SKILL_TEMPLATE.md`` regeneration.
    """

    sample = SkillFrontmatter(
        name="example_skill",
        description="One-sentence summary the brain reads at intent time.",
        priority="USER_INPUT",
        cli="python3 ~/aria/skills/example_skill.py --help",
        inputs=["query?", "limit?"],
        outputs="schemas/example_result.json",
        verifies=[
            VerifierRule(kind="exit_code", spec="0"),
            VerifierRule(
                kind="output_matches",
                spec=r"^OK ",
                description="Successful runs start with OK",
            ),
        ],
        trust_tier=TrustTier.REVERSIBLE,
        tos_risk="low",
        tags=["example", "template"],
        examples=[
            "How do I find files containing 'hello world'?",
            "Run example_skill on /tmp",
        ],
    )

    body = (
        "# example_skill\n\n"
        "Body of the skill — Markdown understood by the brain. Loaded only when\n"
        "the skill is triggered (progressive disclosure). Keep this short and\n"
        "operational; long-form docs live alongside in `docs/` if needed.\n\n"
        "## Inputs\n\n"
        "- `query` (optional) — what to search for\n"
        "- `limit` (optional) — max results, default 10\n\n"
        "## Outputs\n\n"
        "Plain text, one result per line.\n"
    )

    return render_skill_md(sample, body, drop_defaults=False)


__all__ = [
    "SkillFrontmatter",
    "SkillManifest",
    "SkillParseError",
    "TrustTier",
    "VerifierKind",
    "VerifierRule",
    "parse_skill_md",
    "render_skill_md",
    "schema_template",
    "split_frontmatter",
]
