"""ARIA v12 Phase K — OCR-driven UI element finding for phone control.

Finds text on a phone screenshot and returns the centre-tap coordinates.
Uses EasyOCR (already a dep) with English + Hindi (Devanagari) so
labels in either language work. Lazy-loaded — the EasyOCR Reader takes
~3-4s to construct on cold start, but stays cached for subsequent
calls.

The `find_text` function returns a list of `Match` objects sorted by
match quality:

    Match(text='Send message', x=540, y=1820, width=320, height=72,
          confidence=0.93, contains='send')

Failure-closed: any OCR or image-loading error returns ``[]``. The
skill body checks for empty results and emits a verifier-friendly
``[UNVERIFIED] no match for "<query>"`` envelope.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional

log = logging.getLogger("ARIA.phone_ocr")

DEFAULT_LANGS = ("en", "hi")  # Hindi (Devanagari) supported by EasyOCR


# ─────────────────────────────────────────────────────────────────────
#  Reader cache (EasyOCR is heavy)
# ─────────────────────────────────────────────────────────────────────


_reader_lock = threading.Lock()
_reader: Any = None  # easyocr.Reader instance
_reader_langs: tuple[str, ...] = ()


def _get_reader(langs: tuple[str, ...] = DEFAULT_LANGS) -> Any:
    """Lazy-load and cache the EasyOCR Reader. Returns None if EasyOCR
    isn't installed or fails to initialise."""
    global _reader, _reader_langs
    with _reader_lock:
        if _reader is not None and _reader_langs == langs:
            return _reader
        try:
            import easyocr  # type: ignore
        except Exception as exc:
            log.info("easyocr not available: %s", exc)
            return None
        try:
            # gpu=False — keep the GPU free for the brain
            _reader = easyocr.Reader(list(langs), gpu=False, verbose=False)
            _reader_langs = langs
            return _reader
        except Exception as exc:
            log.warning("easyocr Reader failed to init: %s", exc)
            return None


# ─────────────────────────────────────────────────────────────────────
#  Match dataclass
# ─────────────────────────────────────────────────────────────────────


@dataclass
class Match:
    """One detected UI element with centre-tap coordinates."""

    text: str
    x: int  # centre x
    y: int  # centre y
    width: int
    height: int
    confidence: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "confidence": round(self.confidence, 3),
        }


# ─────────────────────────────────────────────────────────────────────
#  Finder
# ─────────────────────────────────────────────────────────────────────


def find_text(
    image_path: str | Path,
    query: str,
    *,
    langs: tuple[str, ...] = DEFAULT_LANGS,
    min_confidence: float = 0.30,
    case_sensitive: bool = False,
) -> List[Match]:
    """Return all UI text matches for ``query`` sorted by score.

    Score = OCR confidence × text-overlap fraction. Substring matches
    score 1.0 on overlap. Fuzzy multi-word matches score by token
    intersection over union.
    """

    if not query or not query.strip():
        return []

    img = Path(image_path)
    if not img.exists():
        log.info("phone_ocr: image not found: %s", img)
        return []

    reader = _get_reader(langs)
    if reader is None:
        return []

    try:
        # readtext returns: [(bbox, text, confidence), ...]
        # bbox is 4 corner points.
        raw = reader.readtext(str(img))
    except Exception as exc:
        log.warning("phone_ocr: readtext failed: %s", exc)
        return []

    needle = query if case_sensitive else query.lower()
    needle_tokens = set(re.findall(r"\w+", needle))

    matches: list[tuple[float, Match]] = []
    for bbox, text, conf in raw:
        if conf < min_confidence:
            continue
        haystack = text if case_sensitive else text.lower()

        # Exact substring → top score.
        if needle in haystack:
            score = float(conf)
        else:
            # Token-overlap (Jaccard) fallback for multi-word or fuzzy
            tokens = set(re.findall(r"\w+", haystack))
            if not tokens or not needle_tokens:
                continue
            overlap = len(tokens & needle_tokens) / max(1, len(tokens | needle_tokens))
            if overlap < 0.5:
                continue
            score = float(conf) * overlap

        # Compute centre + width / height from bbox
        xs = [int(p[0]) for p in bbox]
        ys = [int(p[1]) for p in bbox]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        cx = (x_min + x_max) // 2
        cy = (y_min + y_max) // 2

        matches.append(
            (
                score,
                Match(
                    text=text,
                    x=cx,
                    y=cy,
                    width=x_max - x_min,
                    height=y_max - y_min,
                    confidence=float(conf),
                ),
            )
        )

    matches.sort(key=lambda pair: pair[0], reverse=True)
    return [m for _, m in matches]


def find_first(
    image_path: str | Path,
    query: str,
    **kwargs: Any,
) -> Optional[Match]:
    """Return the highest-scoring match or ``None``."""
    matches = find_text(image_path, query, **kwargs)
    return matches[0] if matches else None
