"""
ARIA v12 — TokenJuice
══════════════════════════════════════════════════════════════════════
Pre-LLM compression layer. Runs *before* LLMLingua-2 (already in core)
on tool outputs and ingest payloads so the brain doesn't burn its
16k-token window on email signatures, HTML chrome, and 4-deep quote
chains.

Pipeline (in order, all skippable per JuiceRules):
  1. HTML → Markdown via trafilatura (precision-first), fallback
     `markdownify` when trafilatura returns empty (typical for
     short HTML fragments).
  2. Email-quote dedupe — drop ``> > >`` quotes deeper than
     ``quote_max_depth`` (default 2).
  3. URL shortening — replace long URLs with ``[link-N]`` and append
     a footer mapping. Multi-byte safe.
  4. JSON minify — when an entire payload (or a fenced block) parses
     as JSON, replace with a compact one-liner.
  5. Line-collapse — `\\n` runs >3 collapse to two; identical
     consecutive lines collapse to ``... (× N)``.

**Failure-closed.** Any internal exception returns the original
payload unchanged with ``notes=["compression skipped: <reason>"]``.

Inspired by OpenHuman's TokenJuice (Memory Tree gitbook) — the
*pattern* is borrowed; this is a clean Python implementation. Content
rephrased for compliance with licensing restrictions.

Used by:
  - ``services/auto_fetch.py``  (every fetched payload)
  - ``core/skill_executor.py``   (optional per-skill via SKILL.md)
  - ``aria juice <file>``        (operator preview CLI)
"""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger("ARIA.token_juice")

# Lazy imports for trafilatura / markdownify so loading this module
# stays cheap (tests don't always need them).
_trafilatura = None
_markdownify = None


def _load_trafilatura():
    global _trafilatura
    if _trafilatura is None:
        try:
            import trafilatura  # type: ignore

            _trafilatura = trafilatura
        except ImportError as exc:  # pragma: no cover — env-specific
            log.warning("trafilatura not installed: %s", exc)
            _trafilatura = False
    return _trafilatura or None


def _load_markdownify():
    global _markdownify
    if _markdownify is None:
        try:
            import markdownify  # type: ignore

            _markdownify = markdownify
        except ImportError as exc:  # pragma: no cover
            log.warning("markdownify not installed: %s", exc)
            _markdownify = False
    return _markdownify or None


# ────────────────────────────────────────────────────────────────────────
#  Models
# ────────────────────────────────────────────────────────────────────────


class JuiceRules(BaseModel):
    """Per-skill / per-source rule overlay.

    Defaults from ``config.yaml`` ``token_juice:``; per-skill overrides
    flow in via SKILL.md ``compress:`` frontmatter.
    """

    model_config = ConfigDict(extra="allow")

    html_to_markdown: bool = True
    email_quote_dedupe: bool = True
    quote_max_depth: int = 2
    url_shorten: bool = True
    url_shorten_min_chars: int = 64
    url_footer: bool = True
    json_minify: bool = True
    collapse_repeated_lines: bool = True
    collapse_threshold: int = 3
    multibyte_safe: bool = True  # informational; the impl is unicode-safe by default


class CompressedPayload(BaseModel):
    markdown: str
    original_chars: int
    compressed_chars: int
    ratio: float = Field(..., ge=0.0)
    notes: list[str] = Field(default_factory=list)


# ────────────────────────────────────────────────────────────────────────
#  Pipeline stages
# ────────────────────────────────────────────────────────────────────────


_HTML_HINTS = re.compile(
    r"<\s*(html|body|div|p|table|td|tr|br|span|a|img)\b", re.IGNORECASE
)


def _looks_like_html(text: str) -> bool:
    """Quick heuristic — avoid running trafilatura on plain Markdown."""
    sniff = text.lstrip()[:512]
    return bool(_HTML_HINTS.search(sniff)) or sniff.startswith("<!DOCTYPE")


def _html_to_markdown(payload: str, notes: list[str], *, kind: str = "html") -> str:
    if not _looks_like_html(payload):
        return payload

    # For email, prefer markdownify because trafilatura's precision mode
    # strips link URLs (it focuses on the visible text). markdownify
    # keeps `(href)` syntax which our URL shortener can then process.
    converters_in_order = (
        ["markdownify", "trafilatura"]
        if kind == "email"
        else ["trafilatura", "markdownify"]
    )

    fallbacks: list[str] = []
    for name in converters_in_order:
        if name == "trafilatura":
            traf = _load_trafilatura()
            if traf is None:
                continue
            try:
                extracted = traf.extract(
                    payload,
                    output_format="markdown",
                    favor_precision=True,
                    include_comments=False,
                    include_tables=True,
                    include_images=False,
                    no_fallback=False,
                )
            except Exception as exc:
                fallbacks.append(f"trafilatura failed: {type(exc).__name__}")
                continue
            if extracted and len(extracted.strip()) >= 32:
                notes.append("html→md via trafilatura")
                return extracted
            fallbacks.append("trafilatura: empty/short output")
        else:
            md = _load_markdownify()
            if md is None:
                continue
            try:
                converted = md.markdownify(payload, heading_style="ATX")
            except Exception as exc:
                fallbacks.append(f"markdownify failed: {type(exc).__name__}")
                continue
            if converted and converted.strip():
                notes.append("html→md via markdownify")
                return converted
            fallbacks.append("markdownify: empty output")

    notes.append(
        "html→md skipped: " + "; ".join(fallbacks)
        if fallbacks
        else "no converter available"
    )
    return payload


_QUOTE_LINE = re.compile(r"^(\s*(?:>\s*)+)(.*)$")


def _dedupe_email_quotes(text: str, *, max_depth: int, notes: list[str]) -> str:
    """Drop quote lines deeper than ``max_depth``.

    Operates on Markdown ``> ...`` lines (already converted from HTML).
    Preserves indentation and intra-quote blank lines so the output
    still reads naturally.
    """

    if max_depth < 0:
        return text

    out: list[str] = []
    skipped = 0
    for line in text.splitlines():
        match = _QUOTE_LINE.match(line)
        if not match:
            out.append(line)
            continue
        prefix = match.group(1)
        depth = prefix.count(">")
        if depth > max_depth:
            skipped += 1
            continue
        out.append(line)
    if skipped:
        notes.append(f"quote-dedupe: dropped {skipped} lines >{max_depth} levels")
    return "\n".join(out)


_URL_PATTERN = re.compile(r"https?://[^\s)>\]\"']+", re.UNICODE)


def _shorten_urls(
    text: str, *, min_chars: int, append_footer: bool, notes: list[str]
) -> str:
    """Replace long URLs inline with ``[link-N]`` and optionally append footer.

    Identical URLs share the same ID. When ``append_footer=False``, the
    full URL is dropped entirely (useful when the link text alone is
    enough — the brain reads "click here" and acts; we don't need the
    operator-friendly footer in the LLM context).
    """

    found: dict[str, int] = {}
    counter = [0]

    def _swap(match: re.Match) -> str:
        url = match.group(0)
        if len(url) < min_chars:
            return url
        if url not in found:
            counter[0] += 1
            found[url] = counter[0]
        return f"[link-{found[url]}]"

    rewritten = _URL_PATTERN.sub(_swap, text)
    if not found:
        return text

    if not append_footer:
        notes.append(f"url-shorten: {len(found)} URLs dropped (no footer)")
        return rewritten

    footer_lines = ["", "<!-- urls -->"]
    for url, idx in sorted(found.items(), key=lambda kv: kv[1]):
        footer_lines.append(f"  link-{idx}: {url}")
    notes.append(f"url-shorten: {len(found)} URLs collapsed")
    return rewritten + "\n" + "\n".join(footer_lines)


_JSON_FENCE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL)


def _minify_json(text: str, notes: list[str]) -> str:
    """Compact stand-alone JSON payloads + JSON inside fenced blocks."""

    stripped = text.strip()

    # Whole payload looks like JSON?
    if stripped.startswith(("{", "[")):
        try:
            data = json.loads(stripped)
            new = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            if len(new) < len(stripped):
                notes.append(f"json-minify: whole payload {len(stripped)} → {len(new)}")
                return new
        except json.JSONDecodeError:
            pass

    minified_count = 0

    def _swap_fence(match: re.Match) -> str:
        nonlocal minified_count
        body = match.group(1).strip()
        if not body or body[0] not in "[{":
            return match.group(0)
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return match.group(0)
        compact = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        minified_count += 1
        return f"```json\n{compact}\n```"

    rewritten = _JSON_FENCE.sub(_swap_fence, text)
    if minified_count:
        notes.append(f"json-minify: {minified_count} fenced block(s)")
    return rewritten


def _collapse_repeats(text: str, *, threshold: int, notes: list[str]) -> str:
    """Collapse runs of identical consecutive lines + multi-blank runs.

    Also strips empty markdownify table scaffolding (``|  |``,
    ``| --- |``) which carries no content but adds significant chars.
    """

    # Drop empty-ish table rows that markdownify emits for HTML tables.
    cleaned: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped in {"|  |", "| --- |", "|---|"}:
            continue
        # Lines that are only pipes + dashes + whitespace are scaffolding.
        if stripped and set(stripped) <= set("|- "):
            continue
        cleaned.append(raw)
    lines = cleaned
    out: list[str] = []
    run_value: Optional[str] = None
    run_count = 0
    blank_run = 0
    collapsed_runs = 0

    def flush_run() -> None:
        nonlocal run_count, run_value, collapsed_runs
        if run_value is None:
            return
        out.append(run_value)
        if run_count > threshold:
            out.append(f"... (× {run_count - 1} more)")
            collapsed_runs += 1
        else:
            for _ in range(run_count - 1):
                out.append(run_value)
        run_value = None
        run_count = 0

    for line in lines:
        # Dedupe consecutive blanks.
        if not line.strip():
            blank_run += 1
            if blank_run > 2:
                continue
            flush_run()
            out.append(line)
            continue
        blank_run = 0
        if line == run_value:
            run_count += 1
        else:
            flush_run()
            run_value = line
            run_count = 1
    flush_run()

    if collapsed_runs:
        notes.append(f"line-collapse: {collapsed_runs} run(s)")
    return "\n".join(out)


# ────────────────────────────────────────────────────────────────────────
#  Public API
# ────────────────────────────────────────────────────────────────────────


def compress(
    payload: str,
    *,
    kind: str = "html",
    rules: Optional[JuiceRules] = None,
) -> CompressedPayload:
    """Run the full TokenJuice pipeline on ``payload``.

    ``kind`` is informational metadata (``html`` / ``email`` / ``json`` /
    ``markdown`` / ``code``). The pipeline stages decide what to apply
    based on the rules + a quick payload sniff.
    """

    if not isinstance(payload, str):
        return CompressedPayload(
            markdown="",
            original_chars=0,
            compressed_chars=0,
            ratio=1.0,
            notes=["compression skipped: non-string payload"],
        )
    if not payload:
        return CompressedPayload(
            markdown="",
            original_chars=0,
            compressed_chars=0,
            ratio=1.0,
        )

    original_chars = len(payload)
    rules = rules or JuiceRules()
    notes: list[str] = []
    text = payload

    try:
        if rules.html_to_markdown and (
            kind in {"html", "email"} or _looks_like_html(text)
        ):
            text = _html_to_markdown(text, notes, kind=kind)
        if rules.email_quote_dedupe and ("> " in text or kind == "email"):
            text = _dedupe_email_quotes(
                text, max_depth=rules.quote_max_depth, notes=notes
            )
        if rules.url_shorten:
            # For email kind, drop the footer — the brain acts on link
            # text, not the URL itself. For html / markdown / code,
            # keep the footer so the operator can recover the URL.
            footer = rules.url_footer and kind != "email"
            text = _shorten_urls(
                text,
                min_chars=rules.url_shorten_min_chars,
                append_footer=footer,
                notes=notes,
            )
        if rules.json_minify and (
            "```json" in text or text.lstrip().startswith(("{", "["))
        ):
            text = _minify_json(text, notes)
        if rules.collapse_repeated_lines:
            text = _collapse_repeats(
                text, threshold=rules.collapse_threshold, notes=notes
            )
    except Exception as exc:
        log.warning("[JUICE] pipeline failed: %s", exc)
        return CompressedPayload(
            markdown=payload,
            original_chars=original_chars,
            compressed_chars=original_chars,
            ratio=1.0,
            notes=[f"compression skipped: {type(exc).__name__}: {exc}"],
        )

    compressed_chars = len(text)
    ratio = compressed_chars / original_chars if original_chars else 1.0
    return CompressedPayload(
        markdown=text,
        original_chars=original_chars,
        compressed_chars=compressed_chars,
        ratio=ratio,
        notes=notes,
    )


__all__ = ["CompressedPayload", "JuiceRules", "compress"]
