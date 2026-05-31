"""
ARIA v11 — Per-step browser verification
═══════════════════════════════════════════════════════
Phase 1.4 / Task 16.

After every browser step, capture:
  * URL
  * Screenshot (PNG, viewport-only by default)
  * DOM hash (sha256 of the body's outerHTML, used to detect "did anything change")

…and persist a row to ``exec_history`` so the brain can reflect on what
worked and what didn't. Screenshots land under
``~/aria/memory/screenshots/browser_steps/`` so they don't pollute the user
data dir.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("ARIA.browser.verify")

ARIA_DIR = Path.home() / "aria"
STEP_SCREENSHOTS_DIR = ARIA_DIR / "memory" / "screenshots" / "browser_steps"
STEP_SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class StepVerification:
    step: str
    url: str
    screenshot: str
    dom_hash: str
    elapsed_ms: int
    timestamp: float
    success: bool
    note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


async def capture_step(
    page: Any,
    step_label: str,
    *,
    success: bool = True,
    note: str = "",
) -> StepVerification:
    """Capture URL + screenshot + DOM hash for a Playwright Page.

    The function never raises — verification is best-effort observability,
    not a control-flow gate. Errors are logged and surfaced via ``note``.
    """
    t0 = time.monotonic()
    url = ""
    screenshot_path = ""
    dom_hash = ""

    try:
        url = page.url if hasattr(page, "url") else ""
    except Exception as e:
        note = f"{note} | url-error: {e}".strip(" |")

    # Screenshot
    try:
        filename = (
            f"step_{int(time.time() * 1000)}_"
            f"{hashlib.md5(step_label.encode()).hexdigest()[:8]}.png"
        )
        screenshot_path = str(STEP_SCREENSHOTS_DIR / filename)
        if hasattr(page, "screenshot"):
            shot = page.screenshot(path=screenshot_path)
            if hasattr(shot, "__await__"):
                await shot
    except Exception as e:
        log.debug(f"step screenshot failed: {e}")
        note = f"{note} | screenshot-error: {e}".strip(" |")
        screenshot_path = ""

    # DOM hash
    try:
        if hasattr(page, "evaluate"):
            html_promise = page.evaluate(
                "() => document.body && document.body.outerHTML"
            )
            html = (
                await html_promise
                if hasattr(html_promise, "__await__")
                else html_promise
            )
            if isinstance(html, str):
                dom_hash = hashlib.sha256(
                    html.encode("utf-8", errors="ignore")
                ).hexdigest()[:16]
    except Exception as e:
        log.debug(f"step DOM hash failed: {e}")
        note = f"{note} | dom-error: {e}".strip(" |")

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    record = StepVerification(
        step=step_label,
        url=url,
        screenshot=screenshot_path,
        dom_hash=dom_hash,
        elapsed_ms=elapsed_ms,
        timestamp=time.time(),
        success=success,
        note=note,
    )

    # Persist to exec_history.
    try:
        from core.exec_history import log_execution

        log_execution(
            command=f"[BROWSER_STEP] {step_label}",
            observation=(
                f"url={url} dom={dom_hash} screenshot={screenshot_path} "
                f"elapsed_ms={elapsed_ms} note={note}"
            )[:300],
            success=success,
            context="browser_step_verification",
        )
    except Exception as e:
        log.debug(f"exec_history log failed: {e}")

    return record


def dom_changed(prev: Optional[StepVerification], curr: StepVerification) -> bool:
    """Convenience: True if the DOM hash differs from the previous step."""
    if prev is None:
        return True
    if not prev.dom_hash or not curr.dom_hash:
        return False
    return prev.dom_hash != curr.dom_hash
