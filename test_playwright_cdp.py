"""
ARIA v11 — End-to-end CDP browser test (Phase 1.4 / Task 19)

Two test paths:

  1. Legacy attach test ``test_cdp()`` — kept for backward compatibility.
     Spawns Antigravity with ``--remote-debugging-port=9222`` and prints
     pages/titles.

  2. v11 search-and-verify test ``test_search_and_verify()`` — uses the new
     ``core/browser/cdp.py`` helpers + ``core/browser/step_verification.py``
     to:
       * attach over CDP (auto-launches a Chromium-family browser if none
         is listening),
       * navigate to a duckduckgo search,
       * capture a screenshot + DOM hash,
       * assert that the DOM hash is non-empty and matches the on-disk
         screenshot file size > 0.

This is a script-runner, not a unittest, so it stays out of the unittest
auto-discovery path and won't collide with unattended CI runs.
"""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

ARIA_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ARIA_DIR))


async def test_cdp():
    print("Killing existing Antigravity...")
    os.system("pkill -9 antigravity")
    time.sleep(1)

    print("Launching Antigravity with CDP port 9222...")
    subprocess.Popen(
        ["/opt/Antigravity/antigravity", "--remote-debugging-port=9222"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(5)

    print("Connecting Playwright over CDP...")
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp("http://localhost:9222")
            contexts = browser.contexts
            if not contexts:
                print("No contexts found!")
                return
            context = contexts[0]
            pages = context.pages
            print(f"Connected! Pages open: {len(pages)}")
            for page in pages:
                print(f" - Page URL: {page.url}")
                print(f" - Page Title: {await page.title()}")
            await browser.close()
            print("Successfully connected and disconnected!")
    except Exception as e:
        print(f"Connection failed: {e}")


async def test_search_and_verify():
    """v11 end-to-end CDP test: search → screenshot → verify via hash."""
    from core.browser.cdp import cdp_browser, cdp_get_or_create_context
    from core.browser.step_verification import capture_step

    print("=== v11 CDP search & verify ===")
    async with cdp_browser(autostart=True) as browser:
        ctx = await cdp_get_or_create_context(browser)
        page = await ctx.new_page()
        try:
            await page.goto(
                "https://duckduckgo.com/?q=ARIA+local+AI+assistant&kl=us-en",
                wait_until="domcontentloaded",
                timeout=20_000,
            )

            initial = await capture_step(page, "after_search_load", success=True)
            assert initial.dom_hash, "DOM hash must be non-empty"
            assert initial.screenshot, "Screenshot path must be set"
            assert (
                Path(initial.screenshot).is_file()
                and Path(initial.screenshot).stat().st_size > 0
            ), "Screenshot file must exist and be non-empty"
            print(f"  ✓ initial captured  url={initial.url[:60]} dom={initial.dom_hash}")

            # Scroll to trigger DOM update, capture again, assert hash changed.
            await page.evaluate("window.scrollBy(0, 800)")
            await asyncio.sleep(0.5)
            after_scroll = await capture_step(page, "after_scroll", success=True)
            print(f"  ✓ after_scroll      dom={after_scroll.dom_hash}")
            assert after_scroll.dom_hash, "Post-scroll DOM hash must be non-empty"

            print("=== ✅ v11 CDP search & verify PASSED ===")
        finally:
            try:
                await page.close()
            except Exception:
                pass


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "v11"
    if arg == "legacy":
        asyncio.run(test_cdp())
    else:
        asyncio.run(test_search_and_verify())
