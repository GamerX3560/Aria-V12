#!/usr/bin/env python3
"""ARIA resume_builder — generate ATS-compliant resume PDF via RenderCV.

Reads ``identity.yaml``, maps it to a RenderCV-compliant YAML, runs
``rendercv render``, copies the PDF to the requested output path, and
prints ``Resume rendered: <abs-path>`` on success. Verifier rules:

    exit_code == 0
    output_matches "^Resume rendered: .+\\.pdf$"

The ``--polish`` path opt-ins to LLM bullet rewrites (BATCH priority).
Off by default → 100% offline / deterministic. Failure mode is always
"keep the original" so a misbehaving model never blocks shipping.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

IDENTITY_PATH = Path.home() / "aria" / "identity.yaml"
DEFAULT_THEME = "engineeringresumes"
RENDERCV_BIN = shutil.which("rendercv") or str(ROOT / ".venv" / "bin" / "rendercv")


# ─────────────────────────────────────────────────────────────────────
#  identity.yaml → RenderCV YAML mapping
# ─────────────────────────────────────────────────────────────────────


def _scrub(value: Any) -> bool:
    """Return True when ``value`` is a real value (not FILL_IN / blank)."""
    if value is None:
        return False
    if isinstance(value, str):
        v = value.strip()
        return bool(v) and v.upper() != "FILL_IN"
    return True


def _section_education(identity: dict) -> list[dict]:
    rows: list[dict] = []
    for entry in identity.get("education", []) or []:
        if not _scrub(entry.get("degree")) and not _scrub(entry.get("institution")):
            continue
        row: dict[str, Any] = {}
        if _scrub(entry.get("institution")):
            row["institution"] = entry["institution"]
        if _scrub(entry.get("area")):
            row["area"] = entry["area"]
        if _scrub(entry.get("degree")):
            row["degree"] = entry["degree"]
        if _scrub(entry.get("location")):
            row["location"] = entry["location"]
        if _scrub(entry.get("start_date")):
            row["start_date"] = str(entry["start_date"])
        if _scrub(entry.get("end_date")):
            row["end_date"] = str(entry["end_date"])
        highlights = [h for h in entry.get("highlights", []) or [] if _scrub(h)]
        if highlights:
            row["highlights"] = highlights
        if row:
            rows.append(row)
    return rows


def _section_experience(identity: dict) -> list[dict]:
    rows: list[dict] = []
    for entry in identity.get("experience", []) or []:
        if not _scrub(entry.get("company")) and not _scrub(entry.get("position")):
            continue
        row: dict[str, Any] = {}
        if _scrub(entry.get("company")):
            row["company"] = entry["company"]
        if _scrub(entry.get("position")):
            row["position"] = entry["position"]
        if _scrub(entry.get("location")):
            row["location"] = entry["location"]
        if _scrub(entry.get("start_date")):
            row["start_date"] = str(entry["start_date"])
        if _scrub(entry.get("end_date")):
            row["end_date"] = str(entry["end_date"])
        highlights = [h for h in entry.get("highlights", []) or [] if _scrub(h)]
        if highlights:
            row["highlights"] = highlights
        if row:
            rows.append(row)
    return rows


def _section_projects(identity: dict) -> list[dict]:
    rows: list[dict] = []
    for entry in identity.get("projects", []) or []:
        if not _scrub(entry.get("name")):
            continue
        row: dict[str, Any] = {"name": entry["name"]}
        if _scrub(entry.get("date")):
            row["date"] = str(entry["date"])
        if _scrub(entry.get("location")):
            row["location"] = entry["location"]
        highlights = [h for h in entry.get("highlights", []) or [] if _scrub(h)]
        if highlights:
            row["highlights"] = highlights
        rows.append(row)
    return rows


def _section_skills(identity: dict) -> list[dict]:
    skills_block = identity.get("skills") or {}
    rows: list[dict] = []
    if isinstance(skills_block, dict):
        for label, items in skills_block.items():
            if not items:
                continue
            if isinstance(items, list):
                items_str = ", ".join(str(i) for i in items if _scrub(i))
            else:
                items_str = str(items)
            if items_str:
                rows.append({"label": label.title(), "details": items_str})
    elif isinstance(skills_block, list):
        cleaned = [str(s) for s in skills_block if _scrub(s)]
        if cleaned:
            rows.append({"label": "Skills", "details": ", ".join(cleaned)})
    return rows


def _social_links(identity: dict) -> list[dict]:
    links: list[dict] = []
    for gh in identity.get("github") or []:
        username = gh.get("username")
        if _scrub(username):
            links.append({"network": "GitHub", "username": username})
            break  # primary GitHub only on the resume
    if links and any(
        l.get("network") == "LinkedIn" for l in identity.get("social_networks") or []
    ):
        return links
    profile = identity.get("profile") or {}
    if _scrub(profile.get("linkedin")):
        links.append({"network": "LinkedIn", "username": profile["linkedin"]})
    return links


def _primary_email(identity: dict) -> str | None:
    for entry in identity.get("emails") or []:
        purposes = [p.lower() for p in (entry.get("purpose") or [])]
        if "primary" in purposes:
            return entry.get("address")
    if identity.get("emails"):
        return identity["emails"][0].get("address")
    return None


def identity_to_rendercv(identity: dict, *, theme: str) -> dict:
    profile = identity.get("profile") or {}
    name = profile.get("name") or identity.get("name") or "Mangesh Choudhary"
    location = profile.get("location") or identity.get("location") or "Pune, India"

    sections: dict[str, Any] = {}
    education = _section_education(identity)
    if education:
        sections["education"] = education
    experience = _section_experience(identity)
    if experience:
        sections["experience"] = experience
    projects = _section_projects(identity)
    if projects:
        sections["projects"] = projects
    skills = _section_skills(identity)
    if skills:
        sections["skills"] = skills

    cv: dict[str, Any] = {
        "name": name,
        "location": location,
        "social_networks": _social_links(identity),
        "sections": sections,
    }
    email = _primary_email(identity)
    if email:
        cv["email"] = email
    if _scrub(profile.get("phone")):
        cv["phone"] = profile["phone"]
    if _scrub(profile.get("website")):
        cv["website"] = profile["website"]

    return {
        "cv": cv,
        "design": {"theme": theme},
    }


# ─────────────────────────────────────────────────────────────────────
#  Optional --polish pass (LLM bullet rewrite)
# ─────────────────────────────────────────────────────────────────────


def _polish_bullet(original: str) -> str:
    """Submit a single bullet to the brain. Fail-open: return original on any error."""

    if not isinstance(original, str) or len(original) < 4:
        return original
    try:
        from core.ollama_client import ollama  # type: ignore

        resp = ollama.chat(
            model="aria-qwen:latest",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Rewrite this resume bullet to be ATS-friendly: "
                        "action-verb start, <=140 chars, concrete verbs and "
                        "numbers. Reply ONLY the rewrite text."
                    ),
                },
                {"role": "user", "content": original},
            ],
            options={"num_predict": 80, "temperature": 0.3},
            stream=False,
            keep_alive="24h",
        )
        text = resp["message"]["content"].strip() if isinstance(resp, dict) else ""
    except Exception:
        return original

    # Sanity-check the rewrite
    if not text:
        return original
    if len(text) > 200 or len(text) < 8:
        return original
    if text.lower().startswith(("i'd", "i would", "sure", "here is", "here's")):
        return original
    return text


def _polish_yaml(payload: dict) -> dict:
    """Apply bullet rewrites to every highlights list under cv.sections."""
    sections = payload.get("cv", {}).get("sections", {}) or {}
    for section in sections.values():
        if not isinstance(section, list):
            continue
        for entry in section:
            if not isinstance(entry, dict):
                continue
            highlights = entry.get("highlights")
            if not isinstance(highlights, list):
                continue
            entry["highlights"] = [_polish_bullet(h) for h in highlights]
    return payload


# ─────────────────────────────────────────────────────────────────────
#  RenderCV invocation
# ─────────────────────────────────────────────────────────────────────


def _run_rendercv(yaml_path: Path, out_dir: Path) -> Path:
    cmd = [
        RENDERCV_BIN,
        "render",
        str(yaml_path),
        "--output-folder",
        str(out_dir),
        "--dont-generate-html",
        "--dont-generate-png",
        "--dont-generate-markdown",
        "--quiet",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip()[:2048] or proc.stdout.strip()[:2048])
    pdfs = sorted(out_dir.rglob("*.pdf"))
    if not pdfs:
        raise RuntimeError("rendercv produced no PDF output")
    return pdfs[0]


# ─────────────────────────────────────────────────────────────────────
#  Entry point
# ─────────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default=str(Path.home() / "aria" / "out" / "resume.pdf"),
        help="destination path for the rendered PDF",
    )
    parser.add_argument("--theme", default=DEFAULT_THEME)
    parser.add_argument(
        "--polish",
        action="store_true",
        help="opt-in: rewrite each bullet via the brain (BATCH, fail-open)",
    )
    parser.add_argument(
        "--identity",
        default=str(IDENTITY_PATH),
        help="path to identity.yaml",
    )
    args = parser.parse_args()

    output_path = Path(args.output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    os.environ["OUTPUT_PATH"] = str(output_path)  # for the verifier

    identity_path = Path(args.identity).expanduser()
    if not identity_path.exists():
        print(f"[resume_builder] identity not found: {identity_path}")
        return 1
    try:
        identity = yaml.safe_load(identity_path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        print(f"[resume_builder] could not parse identity.yaml: {exc}")
        return 1

    payload = identity_to_rendercv(identity, theme=args.theme)

    if args.polish:
        payload = _polish_yaml(payload)

    if not RENDERCV_BIN or not Path(RENDERCV_BIN).exists():
        print(
            "[resume_builder] rendercv not on PATH. Install with "
            "`pip install 'rendercv[full]>=2.8,<3'`"
        )
        return 1

    with tempfile.TemporaryDirectory(prefix="rendercv_") as tmpdir:
        tmp = Path(tmpdir)
        yaml_path = tmp / "_rendercv_input.yaml"
        yaml_path.write_text(
            yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

        try:
            pdf = _run_rendercv(yaml_path, tmp / "out")
        except Exception as exc:
            print(f"[resume_builder] rendercv failed:\n{exc}")
            return 1

        try:
            shutil.copy2(pdf, output_path)
        except Exception as exc:
            print(f"[resume_builder] copy to {output_path} failed: {exc}")
            return 1

    print(f"Resume rendered: {output_path}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
