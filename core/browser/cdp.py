"""
ARIA v11 — Playwright over CDP (Chrome DevTools Protocol)
═══════════════════════════════════════════════════════
Phase 1.4 / Task 15.

Lets the browser agent attach to an already-running browser that owns the
user's authenticated profile (cookies, sessions, extensions). This avoids
having to re-login to Gmail / GitHub / Telegram-web / etc on every task.

Two patterns are supported:

  1. **Attach mode** — the user is already running Brave/Chromium/Antigravity
     with ``--remote-debugging-port=9222``. We connect via
     ``connect_over_cdp("http://localhost:9222")`` and reuse the live tabs.

  2. **Spawn mode** — we launch a dedicated Chromium with the user's profile
     and CDP enabled, then connect. Useful for headless scripts.

Runbook (drop into ``.kiro/steering/04-runbook.md`` if it isn't already there):

    # Attach to your existing browser session
    /opt/Antigravity/antigravity --remote-debugging-port=9222 &
    # or for a stock chromium:
    chromium --remote-debugging-port=9222 \\
             --user-data-dir="$HOME/.config/chromium-aria-profile" &

The launcher tries common binaries in order; the user can override via the
``ARIA_CDP_BROWSER`` environment variable.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

log = logging.getLogger("ARIA.browser.cdp")

DEFAULT_CDP_PORT = 9222
DEFAULT_USER_DATA_DIR = Path.home() / ".config" / "chromium-aria-profile"

_BROWSER_CANDIDATES = (
    os.environ.get("ARIA_CDP_BROWSER", ""),
    "/opt/Antigravity/antigravity",
    "/usr/bin/brave",
    "/usr/bin/brave-browser",
    "/usr/bin/chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
)


def _find_browser_binary() -> Optional[str]:
    for candidate in _BROWSER_CANDIDATES:
        if not candidate:
            continue
        if Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
        which = shutil.which(candidate)
        if which:
            return which
    return None


async def _is_cdp_ready(port: int) -> bool:
    try:
        import urllib.request

        await asyncio.to_thread(
            urllib.request.urlopen, f"http://localhost:{port}/json/version", 1.5
        )
        return True
    except Exception:
        return False


async def ensure_cdp_running(
    *,
    port: int = DEFAULT_CDP_PORT,
    user_data_dir: Path = DEFAULT_USER_DATA_DIR,
    headless: bool = False,
    timeout: float = 8.0,
) -> bool:
    """Launch a CDP-enabled Chromium if nothing is listening on ``port``.

    Returns True if a CDP endpoint is reachable when the call returns.
    """
    if await _is_cdp_ready(port):
        return True

    binary = _find_browser_binary()
    if not binary:
        log.warning(
            "No Chromium-family browser found; install brave/chromium or set "
            "ARIA_CDP_BROWSER to the binary path."
        )
        return False

    user_data_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        binary,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if headless:
        cmd.append("--headless=new")
    log.info(f"Launching CDP browser: {' '.join(cmd)}")
    subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await _is_cdp_ready(port):
            return True
        await asyncio.sleep(0.25)
    log.warning(f"CDP browser did not become ready within {timeout}s")
    return False


@asynccontextmanager
async def cdp_browser(port: int = DEFAULT_CDP_PORT, *, autostart: bool = True):
    """Async context manager that yields a Playwright browser connected via CDP.

    Usage:
        async with cdp_browser() as browser:
            page = await browser.contexts[0].new_page()
            ...
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError as e:
        raise RuntimeError(
            "playwright is not installed. Run: pip install playwright && "
            "playwright install chromium"
        ) from e

    if autostart:
        await ensure_cdp_running(port=port)

    async with async_playwright() as pw:
        browser = await pw.chromium.connect_over_cdp(f"http://localhost:{port}")
        try:
            yield browser
        finally:
            # Don't close the browser — the user owns it. Just disconnect.
            await browser.close()


async def cdp_get_or_create_context(browser, viewport: dict | None = None):
    """Reuse the first existing browser context (with cookies) or create one."""
    if browser.contexts:
        return browser.contexts[0]
    return await browser.new_context(
        viewport=viewport or {"width": 1920, "height": 1080}
    )
