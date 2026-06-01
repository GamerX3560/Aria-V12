#!/usr/bin/env python3
"""ARIA ingest_document — Phase R.

Ingest a PDF / DOCX / TXT / MD file into the Memory Tree as a domain
leaf with summary + full text.

Failure-closed: backend error → graceful fallback, brain error →
saves leaf with empty summary, never raises.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

log = logging.getLogger("ARIA.ingest")


# ─── Extraction backends ────────────────────────────────────────────


def _extract_pdf(path: Path) -> str:
    try:
        import pypdf
    except Exception as exc:
        return f"[ERROR] ingest: pypdf unavailable: {exc}"
    try:
        reader = pypdf.PdfReader(str(path))
        parts: list[str] = []
        for page in reader.pages:
            try:
                parts.append(page.extract_text() or "")
            except Exception:
                continue
        return "\n\n".join(p for p in parts if p.strip())
    except Exception as exc:
        return f"[ERROR] ingest: pdf read failed: {exc}"


def _extract_docx(path: Path) -> str:
    try:
        import docx  # python-docx
    except Exception as exc:
        return f"[ERROR] ingest: python-docx unavailable: {exc}"
    try:
        doc = docx.Document(str(path))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n\n".join(paragraphs)
    except Exception as exc:
        return f"[ERROR] ingest: docx read failed: {exc}"


def _extract_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return f"[ERROR] ingest: read failed: {exc}"


def extract(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf(path)
    if suffix in {".docx", ".doc"}:
        return _extract_docx(path)
    return _extract_text(path)


# ─── Domain inference ───────────────────────────────────────────────


_DOMAIN_RULES = [
    (re.compile(r"resume|cv\b|curriculum.vitae", re.I), "personal/career"),
    (
        re.compile(r"\barxiv|abstract|references|bibliography|et al\.", re.I),
        "research/papers",
    ),
    (
        re.compile(r"invoice|receipt|statement|gst|tax.invoice", re.I),
        "finance/receipts",
    ),
    (re.compile(r"\bcontract|agreement|nda|terms.of.service", re.I), "personal/legal"),
    (
        re.compile(r"\bsyllabus|course|lecture|assignment|exam", re.I),
        "personal/education",
    ),
]


def infer_domain(filename: str, body: str) -> str:
    haystack = f"{filename}\n{body[:2000]}"
    for pattern, domain in _DOMAIN_RULES:
        if pattern.search(haystack):
            return domain
    slug = re.sub(r"[^a-z0-9]+", "_", Path(filename).stem.lower()).strip("_")
    return f"documents/{slug}" if slug else "documents/unknown"


# ─── Summary via brain ──────────────────────────────────────────────


_SUMMARY_SYSTEM = """You are summarizing a document into a clean,
useful Memory Tree leaf. Return strict JSON:

{
  "summary": "<= 200 words, distilled, no preamble>",
  "key_facts": ["fact 1", "fact 2", "..."]   // 3-7 short bullets
}

Reply with ONLY the JSON object."""


def summarize(text: str) -> dict:
    if not text.strip():
        return {"summary": "", "key_facts": []}
    try:
        from core.token_juice import JuiceRules, compress
        from core.ollama_client import ollama
    except Exception as exc:
        log.info("ingest: summary deps missing: %s", exc)
        return {"summary": "", "key_facts": []}

    try:
        compressed = compress(
            text[:30000], kind="markdown", rules=JuiceRules()
        ).markdown
    except Exception:
        compressed = text[:20000]

    try:
        payload = ollama.chat_json(
            compressed,
            system=_SUMMARY_SYSTEM,
            temperature=0.2,
            max_tokens=500,
            timeout=45,
        )
    except Exception as exc:
        log.info("ingest: brain summary failed: %s", exc)
        return {"summary": "", "key_facts": []}

    if not isinstance(payload, dict):
        return {"summary": "", "key_facts": []}
    return {
        "summary": str(payload.get("summary") or "")[:2000],
        "key_facts": [str(f)[:200] for f in (payload.get("key_facts") or []) if f][:7],
    }


# ─── Leaf assembly + save ───────────────────────────────────────────


def render_leaf(
    *,
    path: Path,
    domain: str,
    body: str,
    summary: str,
    key_facts: list[str],
) -> str:
    lines = [f"# Ingested: {path.name}", ""]
    if summary:
        lines += ["## Summary", "", summary, ""]
    if key_facts:
        lines += ["## Key facts", ""]
        lines.extend(f"- {f}" for f in key_facts)
        lines.append("")
    lines += ["## Source", f"- path: `{path}`", f"- domain: `{domain}`", ""]
    lines += ["## Full text", "", body[:200000]]
    return "\n".join(lines)


def save_leaf(
    *,
    path: Path,
    domain: str,
    body_md: str,
) -> Path:
    from core.memory_tree import get_tree

    tree = get_tree()
    return tree.add_leaf(
        body=body_md,
        domain=domain,
        source="ingest_document",
        kind="markdown",
        title=f"Ingested: {path.name}",
        tags=["ingest", "document", path.suffix.lstrip(".")],
        evidence_links=[str(path)],
    )


# ─── Entry point ────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--domain", default=None)
    args = parser.parse_args()

    src = Path(args.file).expanduser()
    if not src.exists():
        print(f"[ERROR] ingest: file not found: {src}")
        return 1
    if not src.is_file():
        print(f"[ERROR] ingest: not a file: {src}")
        return 1

    body = extract(src)
    if body.startswith("[ERROR]"):
        print(body)
        return 1
    if not body.strip():
        print(f"[ERROR] ingest: empty extraction from {src}")
        return 1

    domain = args.domain or infer_domain(src.name, body)
    distilled = summarize(body)
    leaf_md = render_leaf(
        path=src,
        domain=domain,
        body=body,
        summary=distilled["summary"],
        key_facts=distilled["key_facts"],
    )

    try:
        leaf_path = save_leaf(path=src, domain=domain, body_md=leaf_md)
    except Exception as exc:
        print(f"[ERROR] ingest: save failed: {exc}")
        return 1

    print(f"ingested: {len(body)} chars from {src} → {leaf_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
