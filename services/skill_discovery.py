"""
ARIA v11 — Skill discovery & scoring service
═══════════════════════════════════════════════════════
Phase 1.6 (post-spec). Walks every ``SKILL.md`` under ``reference_repos/`` —
the awesome-* skill registries we already mirror locally — scores each
candidate against ARIA's actual usage patterns, and writes a ranked report
of skills worth installing.

Why this is separate from ``core/skill_evolver.py``:
  * ``skill_evolver.py``        — discovers + installs in one pass.
  * ``core/skill_evolver_gepa.py`` — mutates *prompts* using exec_history.
  * ``services/skill_discovery.py`` (this) — scores *candidate skills* using
    exec_history, KG, and the user's installed-tool list. It does NOT
    install. It produces a markdown report + JSON queue that the user (or
    Genesis) consumes.

Usage:
    # One-shot run
    python -m services.skill_discovery

    # Cron line (weekly, Sundays 03:00 — runs at BATCH priority):
    0 3 * * 0  cd ~/aria && .venv/bin/python -m services.skill_discovery >> ~/aria/memory/skill_discovery.log 2>&1

The scorer is deterministic and dependency-free:
  * +3 for every distinct keyword in the skill's description that also
    appears in successful exec_history rows
  * +5 if the description mentions a CLI tool we already have installed
  * -3 if the skill name collides with one already in skills/ or skills/evolved/
  * -5 for blacklisted words (paid, cloud-only, requires_api_key) when the
    user's hardware-constraints policy says no paid services

Outputs land at ``~/aria/memory/skill_discovery/`` —
  * ``last_run.json``  — ranked candidates with rationale
  * ``last_run.md``    — human-readable report
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

ARIA_DIR = Path.home() / "aria"
sys.path.insert(0, str(ARIA_DIR))

log = logging.getLogger("ARIA.skill_discovery")

REFERENCE_DIR = ARIA_DIR / "reference_repos"
SKILLS_DIR = ARIA_DIR / "skills"
EVOLVED_DIR = SKILLS_DIR / "evolved"
OUT_DIR = ARIA_DIR / "memory" / "skill_discovery"

PAID_BLACKLIST = (
    "openai api",
    "anthropic api",
    "claude api",
    "elevenlabs",
    "paid plan",
    "subscription",
    "credit card",
    "deepgram",
    "assemblyai",
    "cloud-only",
    "requires api key",
)

KEYWORD_BONUS = 3
INSTALLED_TOOL_BONUS = 5
NAME_COLLISION_PENALTY = 3
PAID_PENALTY = 5
TOP_N = 20


# ─── Data classes ────────────────────────────────────────────────────────────


@dataclass
class SkillCandidate:
    name: str
    description: str
    source_repo: str
    source_path: str
    score: int = 0
    rationale: list[str] = field(default_factory=list)
    paid_flagged: bool = False
    name_collision: bool = False

    def add(self, points: int, reason: str) -> None:
        self.score += points
        sign = "+" if points >= 0 else ""
        self.rationale.append(f"{sign}{points} {reason}")


# ─── Mining helpers ──────────────────────────────────────────────────────────


def _parse_frontmatter(text: str) -> dict:
    """Parse a SKILL.md style YAML frontmatter block. Tolerant of trailing junk."""
    if not text.startswith("---"):
        return {}
    end = text.find("---", 3)
    if end < 0:
        return {}
    body = text[3:end].strip()
    out: dict = {}
    for line in body.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            out[key] = value
    return out


def collect_candidates() -> list[SkillCandidate]:
    """Walk every SKILL.md under reference_repos/ and build a candidate list."""
    if not REFERENCE_DIR.is_dir():
        log.warning(f"reference_repos missing at {REFERENCE_DIR}")
        return []

    out: list[SkillCandidate] = []
    seen: set[tuple[str, str]] = set()
    for skill_md in REFERENCE_DIR.rglob("SKILL.md"):
        try:
            text = skill_md.read_text(errors="ignore")
        except Exception as e:
            log.debug(f"skip {skill_md}: {e}")
            continue
        meta = _parse_frontmatter(text)
        name = meta.get("name") or skill_md.parent.name
        desc = meta.get("description") or _extract_first_paragraph(text)
        repo = _repo_root(skill_md)
        key = (repo, name.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(
            SkillCandidate(
                name=name,
                description=desc.strip()[:500],
                source_repo=repo,
                source_path=str(skill_md.relative_to(ARIA_DIR)),
            )
        )
    return out


def _repo_root(path: Path) -> str:
    """Best-effort identify which awesome-* repo the SKILL.md belongs to."""
    parts = path.relative_to(REFERENCE_DIR).parts
    return parts[0] if parts else "unknown"


def _extract_first_paragraph(text: str) -> str:
    # Skip frontmatter
    body = re.sub(r"^---.*?---\s*", "", text, count=1, flags=re.DOTALL)
    # First non-empty paragraph after the first heading
    body = re.sub(r"^#.*?\n", "", body, count=1)
    for chunk in body.split("\n\n"):
        chunk = chunk.strip()
        if chunk and not chunk.startswith("#"):
            return chunk[:500]
    return ""


# ─── Scoring helpers ─────────────────────────────────────────────────────────


def _exec_history_keywords(limit: int = 1000) -> set[str]:
    """Extract a keyword set from the most recent successful exec_history rows.

    A 'keyword' is a token >= 3 chars from the command (excluding common
    shell verbs we don't want to influence scoring like `cd`, `ls`, `cat`).
    """
    try:
        from core.exec_history import HISTORY_FILE
    except ImportError:
        return set()
    if not Path(HISTORY_FILE).exists():
        return set()

    stop = {
        "the",
        "and",
        "for",
        "with",
        "this",
        "that",
        "from",
        "ls",
        "cd",
        "cat",
        "grep",
        "echo",
        "rm",
        "cp",
        "mv",
        "sudo",
        "bash",
        "sh",
        "wget",
        "curl",
        "git",
        "python",
        "python3",
    }
    keywords: dict[str, int] = {}
    try:
        lines = Path(HISTORY_FILE).read_text().strip().splitlines()
    except Exception:
        return set()
    for line in lines[-limit:]:
        try:
            row = json.loads(line)
        except Exception:
            continue
        if not row.get("ok"):
            continue
        text = (
            (row.get("cmd") or "")
            + " "
            + (row.get("ctx") or "")
            + " "
            + (row.get("obs") or "")
        ).lower()
        for tok in re.findall(r"[a-z][a-z0-9_-]{2,}", text):
            if tok in stop:
                continue
            keywords[tok] = keywords.get(tok, 0) + 1

    # Keep tokens that occurred at least twice — single-shot noise is filtered.
    return {k for k, v in keywords.items() if v >= 2}


def _installed_tools() -> set[str]:
    """Cheap CLI-tool fingerprint: anything ``which`` finds for a curated set."""
    candidates = (
        "ffmpeg",
        "vips",
        "easyocr",
        "scrcpy",
        "yt-dlp",
        "borg",
        "pass",
        "fd",
        "rg",
        "exa",
        "bat",
        "jq",
        "tesseract",
        "ocrmypdf",
        "wf-recorder",
        "grim",
        "slurp",
        "gimp",
        "blender",
        "libreoffice",
        "imagemagick",
        "pandoc",
        "git",
        "ruff",
        "pyright",
        "mypy",
        "playwright",
        "chromium",
    )
    return {c for c in candidates if shutil.which(c)}


def _existing_skill_names() -> set[str]:
    out: set[str] = set()
    for d in (SKILLS_DIR, EVOLVED_DIR):
        if not d.is_dir():
            continue
        for p in d.glob("*.py"):
            out.add(p.stem.lower())
    return out


# ─── Scorer ──────────────────────────────────────────────────────────────────


def score(
    candidates: Iterable[SkillCandidate],
    *,
    exec_keywords: set[str],
    installed: set[str],
    existing: set[str],
) -> list[SkillCandidate]:
    scored: list[SkillCandidate] = []
    for cand in candidates:
        desc_lc = (cand.description or "").lower()

        # Keyword overlap
        desc_tokens = set(re.findall(r"[a-z][a-z0-9_-]{2,}", desc_lc))
        overlap = exec_keywords & desc_tokens
        if overlap:
            cand.add(
                KEYWORD_BONUS * min(len(overlap), 3),
                f"matches recent usage: {', '.join(sorted(overlap)[:5])}",
            )

        # Installed tools
        for tool in installed:
            if tool in desc_lc:
                cand.add(INSTALLED_TOOL_BONUS, f"uses installed tool '{tool}'")
                break

        # Name collision
        normalized_name = cand.name.replace("-", "_").replace(" ", "_").lower()
        if normalized_name in existing or any(
            normalized_name.startswith(e) for e in existing
        ):
            cand.add(-NAME_COLLISION_PENALTY, "name collides with installed skill")
            cand.name_collision = True

        # Paid services blacklist
        for word in PAID_BLACKLIST:
            if word in desc_lc:
                cand.add(-PAID_PENALTY, f"blacklisted phrase: '{word}'")
                cand.paid_flagged = True
                break

        scored.append(cand)
    scored.sort(key=lambda c: c.score, reverse=True)
    return scored


# ─── Reporting ───────────────────────────────────────────────────────────────


def write_report(scored: list[SkillCandidate]) -> tuple[Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUT_DIR / "last_run.json"
    md_path = OUT_DIR / "last_run.md"

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_scanned": len(scored),
        "top": [asdict(c) for c in scored[:TOP_N]],
        "all": [asdict(c) for c in scored],
    }
    json_path.write_text(json.dumps(payload, indent=2, default=str))

    lines = [
        "# ARIA Skill Discovery — Last Run",
        f"_generated {payload['generated_at']}_",
        "",
        f"Scanned **{payload['total_scanned']}** SKILL.md files under `reference_repos/`.",
        "",
        f"## Top {TOP_N} candidates",
        "",
    ]
    for i, c in enumerate(scored[:TOP_N], 1):
        flags = []
        if c.paid_flagged:
            flags.append("⚠️ paid")
        if c.name_collision:
            flags.append("⚠️ collision")
        flag_str = f" _{' · '.join(flags)}_" if flags else ""
        lines.append(f"### {i}. `{c.name}` (score {c.score}){flag_str}\n")
        lines.append(f"**Repo:** {c.source_repo}  \n**Path:** `{c.source_path}`\n")
        lines.append(f"{c.description}\n")
        if c.rationale:
            lines.append("Rationale:")
            for r in c.rationale:
                lines.append(f"- {r}")
        lines.append("")
    md_path.write_text("\n".join(lines))
    return json_path, md_path


# ─── Entrypoint ──────────────────────────────────────────────────────────────


def run_discovery(*, top_n: int = TOP_N) -> dict:
    candidates = collect_candidates()
    if not candidates:
        log.warning("no SKILL.md candidates found — nothing to do")
        return {"status": "empty", "scanned": 0}

    scored = score(
        candidates,
        exec_keywords=_exec_history_keywords(),
        installed=_installed_tools(),
        existing=_existing_skill_names(),
    )

    json_path, md_path = write_report(scored)
    log.info(
        f"discovery done: {len(scored)} candidates, "
        f"top={[(c.name, c.score) for c in scored[:5]]}"
    )
    return {
        "status": "ok",
        "scanned": len(scored),
        "top_n": top_n,
        "json": str(json_path),
        "md": str(md_path),
        "top": [(c.name, c.score) for c in scored[:top_n]],
    }


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(prog="skill_discovery")
    parser.add_argument(
        "--top",
        type=int,
        default=TOP_N,
        help=f"How many candidates to print (default {TOP_N})",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Skip the per-candidate console summary; just write the report files.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    out = run_discovery(top_n=args.top)
    if not args.quiet:
        print(json.dumps(out, indent=2, default=str))
    return 0 if out.get("status") in ("ok", "empty") else 1


if __name__ == "__main__":
    raise SystemExit(main())
