"""
ARIA v8.2 — Advanced Browser Agent with Semantic DOM Intelligence
Universal LLM-powered browser automation. No per-site training needed.

This is NOT a simple web scraper. ARIA's browser agent can:
- Navigate to ANY website and understand its structure via LLM vision
- Fill forms, click buttons, submit data — all autonomously
- Log into websites using credentials from EncryptedStorage
- Extract structured data from complex SPAs (React, Vue, Angular)
- Handle multi-page workflows (checkout flows, form wizards)
- Take screenshots and interpret visual elements
- Download files from complex sites

Architecture:
  Layer 1 — Scrapling (stealth fetcher for fast read-only scraping)
  Layer 2 — browser-use (LLM-driven autonomous browsing for interactive tasks)
  Layer 3 — Raw Playwright (fallback for precision DOM control)
  Layer 4 — Semantic DOM (zero-shot element interaction by concept name)

Upgrades from NEXUS Research Run 20260416_224902:
  - Semantic DOM Mapper (from AgentOccam) for zero-shot site navigation
  - Structured ExecutionResult for consistent output tracking

The agent auto-selects the best layer based on the task complexity.
"""

import os
import re
import asyncio
import logging
from pathlib import Path
from typing import Optional, Dict, Any

log = logging.getLogger("ARIA.browser")

# Graceful import of semantic mapper (NEXUS pattern: graceful degradation)
try:
    from core.browser.semantic_mapper import SemanticDOMMapper

    HAS_SEMANTIC = True
except ImportError:
    HAS_SEMANTIC = False
    log.debug("SemanticDOMMapper not available — semantic features disabled")

ARIA_DIR = Path.home() / "aria"
DOWNLOADS_DIR = ARIA_DIR / "downloads"
SCREENSHOTS_DIR = ARIA_DIR / "memory" / "screenshots"


class BrowserAgent:
    """
    Universal browser agent powered by LLM intelligence.

    Usage:
        agent = BrowserAgent(llm_api_key="nvapi-...", llm_base_url="https://...")

        # Simple scrape (Layer 1 — Scrapling, fast)
        content = await agent.scrape("https://example.com")

        # Smart browse (Layer 2 — browser-use, autonomous)
        result = await agent.browse("Go to GitHub and star the browser-use repo")

        # Interactive task with credentials
        result = await agent.browse(
            "Log into Gmail and check unread emails",
            credentials={"email": "user@gmail.com", "password": "xxx"}
        )

        # Screenshot
        path = await agent.screenshot("https://example.com")
    """

    def __init__(
        self, llm_api_key: str = None, llm_base_url: str = None, llm_model: str = None
    ):
        self._api_key = llm_api_key or os.environ.get("NVIDIA_API_KEY", "")
        self._base_url = llm_base_url or os.environ.get(
            "ARIA_LLM_BASE_URL", "https://integrate.api.nvidia.com/v1"
        )
        self._model = llm_model or os.environ.get(
            "ARIA_LLM_MODEL", "nvidia/llama-3.1-nemotron-ultra-253b-v1"
        )
        self._browser = None
        self._playwright_ctx = None
        self._initialized = False

        # Ensure directories
        DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

    # ─── Layer 1: Scrapling (Fast Read-Only) ──────────────

    async def scrape(
        self, url: str, extract_links: bool = False, css_selector: str = None
    ) -> Dict[str, Any]:
        """
        Fast stealth scrape of a URL. No browser needed.
        Best for: reading articles, getting page text, extracting links.

        Returns dict with: url, title, text, links (optional), html_snippet
        """
        try:
            from scrapling import StealthyFetcher

            fetcher = StealthyFetcher()
            # StealthyFetcher uses sync Playwright internally,
            # must run in a thread to avoid blocking the async loop
            page = await asyncio.to_thread(fetcher.fetch, url)

            # Scrapling v0.4 returns a Response object — use .css() not .css_first()
            title_els = page.css("title")
            title = title_els[0].text if title_els else ""

            result = {
                "url": url,
                "title": title,
                "status": "success",
            }

            if css_selector:
                elements = page.css(css_selector)
                result["selected"] = [el.text for el in elements]
                result["selected_count"] = len(elements)
            else:
                # Extract main text content
                body_els = page.css("body")
                if body_els:
                    text = body_els[0].get_all_text()
                    result["text"] = text[:8000] if len(text) > 8000 else text
                else:
                    result["text"] = ""

            if extract_links:
                links = []
                for a in page.css("a[href]"):
                    href = a.attrib.get("href", "")
                    link_text = str(a.text).strip() if a.text else ""
                    if (
                        href
                        and not href.startswith("#")
                        and not href.startswith("javascript:")
                    ):
                        links.append({"text": link_text[:100], "href": href})
                result["links"] = links[:50]

            return result

        except Exception as e:
            log.error(f"Scrape failed: {e}")
            return {"url": url, "status": "error", "error": str(e)}

    # ─── Layer 2: browser-use (LLM-Powered Autonomous) ────

    async def browse(
        self,
        task: str,
        url: str = None,
        credentials: Dict[str, str] = None,
        max_steps: int = 25,
        timeout: int = 300,
        *,
        use_cdp: bool = True,
        confirm_sensitive: bool = True,
    ) -> Dict[str, Any]:
        """
        Autonomous LLM-driven browsing. The agent understands any website
        and can perform complex multi-step interactions.

        v11 upgrades (Phase 1.4):
            * LLM calls route through ``core/scheduler.py`` at ``Priority.SERVICE``
              so background browsing never starves the user-facing voice path.
            * When ``use_cdp=True`` (default) we attach to the user's
              authenticated profile via Chrome DevTools Protocol — no need to
              re-login to sites.
            * ``confirm_sensitive=True`` (default) runs the ``sensitive_actions``
              classifier on the task text and short-circuits with a
              ``confirmation_required`` envelope if the task looks destructive.
              Set to False for headless background scrapes the user has
              pre-approved.
            * Per-step verification (URL + screenshot + DOM hash) is captured
              via ``core/browser/step_verification.py`` and persisted to
              ``exec_history``.

        Args:
            task: Natural language description of what to do.
            url: Optional starting URL.
            credentials: Optional dict with login credentials to inject.
            max_steps: Maximum browsing steps before giving up.
            timeout: Total timeout in seconds.
            use_cdp: Attach to a CDP browser instead of launching headless.
            confirm_sensitive: Halt on classifier-flagged destructive actions.

        Returns:
            Dict with: status, result, steps_taken, screenshots, verifications.
        """
        # ── Sensitive-action gate ────────────────────────────────────
        if confirm_sensitive:
            try:
                from core.browser.sensitive_actions import (
                    classify,
                    confirmation_required_payload,
                )

                decision = classify(task)
                if decision.is_sensitive:
                    log.info(
                        f"[BROWSER] Halting on sensitive action: "
                        f"{decision.category.value} — {decision.reason}"
                    )
                    return confirmation_required_payload(
                        decision, action=task, url=url or ""
                    )
            except Exception as e:
                log.debug(f"sensitive classifier unavailable: {e}")

        try:
            from browser_use import Agent, Browser, BrowserConfig

            # Build the full task prompt
            full_task = task
            if url:
                full_task = f"Go to {url} and then: {task}"
            if credentials:
                cred_str = ", ".join(f"{k}: {v}" for k, v in credentials.items())
                full_task += f"\n\nUse these credentials if login is needed: {cred_str}"

            # ── LLM via priority scheduler ───────────────────────────
            llm = await self._make_scheduler_llm()

            # ── Browser: prefer CDP attach, fall back to headless ────
            browser = await self._make_browser(use_cdp=use_cdp)

            # ── Playwright trace capture (best-effort) ───────────────
            from core.browser.tracing import TraceRecorder

            tracer = TraceRecorder(label=task[:80])
            try:
                # browser-use exposes the underlying Playwright BrowserContext
                # via ``browser.context`` / ``browser.playwright_context`` /
                # ``browser._context`` depending on version. Probe for it.
                ctx = (
                    getattr(browser, "context", None)
                    or getattr(browser, "playwright_context", None)
                    or getattr(browser, "_context", None)
                )
                if ctx is not None:
                    await tracer.start(ctx)
            except Exception as e:
                log.debug(f"trace start skipped: {e}")

            agent = Agent(
                task=full_task,
                llm=llm,
                browser=browser,
                max_actions_per_step=5,
            )

            # ── Per-step verification hook ───────────────────────────
            verifications: list = []
            try:
                from core.browser.step_verification import capture_step

                async def _verify_step(*args, **kwargs):
                    # browser-use's hook signature varies between versions —
                    # we accept any kwargs and look for `page`/`step` keys.
                    page = kwargs.get("page") or (args[0] if args else None)
                    label = kwargs.get("step") or kwargs.get("description") or "step"
                    if page is None:
                        return
                    rec = await capture_step(page, str(label)[:120])
                    verifications.append(rec.as_dict())

                # browser-use exposes `register_done_callback` / `step_callback`
                # depending on version. Hook whichever is present.
                for hook_attr in (
                    "register_step_callback",
                    "step_callback",
                    "on_step_end",
                ):
                    if hasattr(agent, hook_attr):
                        setter = getattr(agent, hook_attr)
                        if callable(setter):
                            try:
                                setter(_verify_step)
                                break
                            except TypeError:
                                # Some versions expose it as an attribute, not a setter.
                                setattr(agent, hook_attr, _verify_step)
                                break
            except ImportError:
                pass

            # Run the agent
            result = await asyncio.wait_for(
                agent.run(max_steps=max_steps), timeout=timeout
            )

            final_result = (
                result.final_result()
                if hasattr(result, "final_result")
                else str(result)
            )
            history = result.history() if hasattr(result, "history") else []

            try:
                trace_path = await tracer.stop()
                tracer.attach_to_history()
            except Exception:
                trace_path = None

            try:
                await browser.close()
            except Exception:
                pass

            return {
                "status": "success",
                "result": final_result,
                "steps_taken": len(history) if history else 0,
                "task": task,
                "verifications": verifications[-5:],
                "trace": str(trace_path) if trace_path else None,
            }

        except asyncio.TimeoutError:
            log.error(f"Browser agent timed out after {timeout}s")
            try:
                await tracer.stop()
                tracer.attach_to_history()
            except Exception:
                pass
            return {
                "status": "timeout",
                "error": f"Task timed out after {timeout}s",
                "task": task,
            }
        except ImportError as e:
            log.error(f"browser-use not properly installed: {e}")
            return {
                "status": "error",
                "error": f"Missing dependency: {e}",
                "task": task,
            }
        except Exception as e:
            log.error(f"Browser agent error: {e}")
            try:
                await tracer.stop()
                tracer.attach_to_history()
            except Exception:
                pass
            return {"status": "error", "error": str(e)[:500], "task": task}

    # ─── v11 helpers ──────────────────────────────────────

    async def _make_scheduler_llm(self):
        """Build a browser-use-compatible LLM client routed through the scheduler.

        We expose an OpenAI-compatible adapter so ``browser-use`` keeps
        working unchanged, but every chat completion is funneled through
        ``core/scheduler.py`` at ``Priority.SERVICE``.
        """
        from core.scheduler import ensure_scheduler_started
        from core.config import get_model

        scheduler_inst = await ensure_scheduler_started()
        model_name = get_model()

        class _SchedulerLLMShim:
            """Minimal OpenAI-style chat client backed by the scheduler."""

            provider = "openai"
            model = model_name

            def __init__(self):
                self.model_name = model_name
                self._scheduler = scheduler_inst

            async def acompletion(self, messages, **kwargs):
                result = await self._scheduler.submit(
                    messages,
                    priority="SERVICE",
                    max_tokens=kwargs.get("max_tokens", 1024),
                    temperature=kwargs.get("temperature", 0.3),
                    timeout=kwargs.get("timeout", 90.0),
                    caller="browser_agent",
                )
                return {
                    "choices": [
                        {"message": {"role": "assistant", "content": result.text}}
                    ]
                }

            # browser-use sometimes expects a LangChain-style ainvoke(...)
            async def ainvoke(self, messages, **kwargs):
                return await self.acompletion(messages, **kwargs)

        return _SchedulerLLMShim()

    async def _make_browser(self, *, use_cdp: bool = True):
        """Build a browser-use Browser, attaching via CDP when possible."""
        from browser_use import Browser, BrowserConfig

        if use_cdp:
            try:
                from core.browser.cdp import DEFAULT_CDP_PORT, ensure_cdp_running

                ready = await ensure_cdp_running(port=DEFAULT_CDP_PORT)
                if ready:
                    return Browser(
                        config=BrowserConfig(
                            cdp_url=f"http://localhost:{DEFAULT_CDP_PORT}",
                            disable_security=False,
                        )
                    )
            except Exception as e:
                log.debug(f"CDP attach failed, using headless: {e}")

        return Browser(config=BrowserConfig(headless=True, disable_security=False))

    # ─── Layer 3: Direct Playwright (Fine Control) ────────

    async def _ensure_playwright(self):
        """Initialize Playwright browser if not already running."""
        if self._playwright_ctx:
            return
        try:
            from playwright.async_api import async_playwright

            self._playwright_ctx = await async_playwright().start()
            self._browser = await self._playwright_ctx.chromium.launch(
                headless=True, args=["--no-sandbox", "--disable-gpu"]
            )
            log.info("Playwright browser launched")
        except Exception as e:
            log.error(f"Playwright init failed: {e}")

    async def screenshot(self, url: str, full_page: bool = False) -> str:
        """
        Take a screenshot of any URL.
        Returns the file path to the saved screenshot.
        """
        await self._ensure_playwright()
        if not self._browser:
            return "Error: Browser not available"

        try:
            context = await self._browser.new_context(
                viewport={"width": 1920, "height": 1080}
            )
            page = await context.new_page()
            await page.goto(url, wait_until="networkidle", timeout=30000)

            # Save screenshot
            filename = f"screenshot_{hash(url) % 100000}.png"
            filepath = str(SCREENSHOTS_DIR / filename)
            await page.screenshot(path=filepath, full_page=full_page)

            await context.close()
            log.info(f"Screenshot saved: {filepath}")
            return filepath

        except Exception as e:
            log.error(f"Screenshot failed: {e}")
            return f"Error: {e}"

    async def execute_js(self, url: str, script: str) -> str:
        """
        Navigate to a URL and execute arbitrary JavaScript.
        Returns the result of the JS evaluation.
        """
        await self._ensure_playwright()
        if not self._browser:
            return "Error: Browser not available"

        try:
            context = await self._browser.new_context()
            page = await context.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            result = await page.evaluate(script)
            await context.close()
            return str(result)
        except Exception as e:
            return f"Error: {e}"

    async def download_file(self, url: str, filename: str = None) -> str:
        """
        Download a file from a URL using the browser (handles JS-protected downloads).
        Returns path to the downloaded file.
        """
        await self._ensure_playwright()
        if not self._browser:
            return "Error: Browser not available"

        try:
            context = await self._browser.new_context(
                accept_downloads=True,
            )
            page = await context.new_page()

            # Start waiting for download before triggering it
            async with page.expect_download(timeout=60000) as download_info:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)

            download = await download_info.value
            save_path = str(DOWNLOADS_DIR / (filename or download.suggested_filename))
            await download.save_as(save_path)
            await context.close()

            log.info(f"Downloaded: {save_path}")
            return save_path

        except Exception as e:
            log.error(f"Download failed: {e}")
            return f"Error: {e}"

    # ─── Smart Task Router ────────────────────────────────

    async def auto(self, task: str, url: str = None, **kwargs) -> Dict[str, Any]:
        """
        Intelligent auto-routing: picks the best layer for the task.

        - Simple reads → Scrapling (fast, no browser overhead)
        - Interactive tasks → browser-use (LLM autonomous)
        - Screenshots → Playwright direct
        - Downloads → Playwright with download handler

        This is the main entry point ARIA's agent loop should call.
        """
        task_lower = task.lower()

        # Route: Screenshot
        if any(
            kw in task_lower
            for kw in ["screenshot", "capture screen", "take a picture of"]
        ):
            target_url = url or self._extract_url(task) or "https://google.com"
            path = await self.screenshot(target_url, full_page="full" in task_lower)
            return {
                "status": "success",
                "result": f"Screenshot saved: {path}",
                "path": path,
            }

        # Route: Simple scrape / read
        if url and any(
            kw in task_lower
            for kw in ["read", "scrape", "get text", "extract", "fetch"]
        ):
            result = await self.scrape(url, extract_links="link" in task_lower)
            return result

        # Route: Download
        if any(kw in task_lower for kw in ["download", "save file"]):
            target_url = url or self._extract_url(task)
            if target_url:
                path = await self.download_file(target_url)
                return {
                    "status": "success",
                    "result": f"Downloaded: {path}",
                    "path": path,
                }

        # Route: Everything else → autonomous LLM browser agent
        result = await self.browse(task, url=url, **kwargs)
        return result

    def _extract_url(self, text: str) -> Optional[str]:
        """Extract the first URL from text."""
        match = re.search(r'https?://[^\s<>"\']+', text)
        return match.group(0) if match else None

    # ─── Cleanup ──────────────────────────────────────────

    async def close(self):
        """Shutdown the browser."""
        if self._browser:
            await self._browser.close()
        if self._playwright_ctx:
            await self._playwright_ctx.stop()
        self._browser = None
        self._playwright_ctx = None

    # ─── Layer 4: Semantic DOM Intelligence ────────────────

    async def semantic_map(self, url: str) -> Dict[str, Any]:
        """
        Map a page's interactive elements into semantic concepts.
        Returns a human-readable view that LLMs can reason about.

        Example output:
          [0] Email Text Input → type  *required
          [1] Password Password Input → type  *required
          [2] Login Button → click
          [3] Sign up with Google Link → click
        """
        if not HAS_SEMANTIC:
            return {"status": "error", "error": "SemanticDOMMapper not available"}

        await self._ensure_playwright()
        if not self._browser:
            return {"status": "error", "error": "Browser not available"}

        try:
            context = await self._browser.new_context(
                viewport={"width": 1920, "height": 1080}
            )
            page = await context.new_page()
            await page.goto(url, wait_until="networkidle", timeout=30000)

            mapper = SemanticDOMMapper()
            elements = await mapper.map_page(page)
            semantic_view = mapper.format_for_llm(elements)

            await context.close()

            return {
                "status": "success",
                "url": url,
                "element_count": len(elements),
                "interactive_count": sum(1 for e in elements if e.interactive),
                "semantic_view": semantic_view,
                "elements": [
                    {"concept": str(e), "action": e.action, "locators": e.locators}
                    for e in elements
                    if e.interactive
                ],
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    async def semantic_interact(
        self, url: str, concept: str, action: str = None, value: str = None
    ) -> Dict[str, Any]:
        """
        Interact with a page element by semantic concept name.
        No CSS selectors needed — just say 'Login Button' or 'Email Input'.

        Args:
            url: Page URL
            concept: Human-readable concept like 'Login Button', 'Email Input'
            action: Override action ('click', 'type', 'toggle'). Auto-detected if None.
            value: Value to type (for text inputs)
        """
        if not HAS_SEMANTIC:
            return {"status": "error", "error": "SemanticDOMMapper not available"}

        await self._ensure_playwright()
        if not self._browser:
            return {"status": "error", "error": "Browser not available"}

        try:
            context = await self._browser.new_context(
                viewport={"width": 1920, "height": 1080}
            )
            page = await context.new_page()
            await page.goto(url, wait_until="networkidle", timeout=30000)

            mapper = SemanticDOMMapper()
            elements = await mapper.map_page(page)
            target = mapper.find(elements, concept)

            if not target:
                await context.close()
                return {
                    "status": "error",
                    "error": f"Element '{concept}' not found on page",
                    "available": [str(e) for e in elements if e.interactive][:10],
                }

            # Use the most stable locator
            if not target.locators:
                await context.close()
                return {
                    "status": "error",
                    "error": f"No usable locator for '{concept}'",
                }

            locator = target.locators[0]
            resolved_action = action or target.action

            if resolved_action == "click":
                await page.click(locator, timeout=5000)
            elif resolved_action == "type" and value:
                await page.fill(locator, value, timeout=5000)
            elif resolved_action == "toggle":
                await page.check(locator, timeout=5000)
            else:
                await context.close()
                return {
                    "status": "error",
                    "error": f"Unknown action '{resolved_action}' for '{concept}'",
                }

            # Take screenshot after interaction
            screenshot_path = str(
                SCREENSHOTS_DIR / f"semantic_{hash(concept) % 100000}.png"
            )
            await page.screenshot(path=screenshot_path)

            await context.close()

            return {
                "status": "success",
                "concept": str(target),
                "action": resolved_action,
                "locator_used": locator,
                "screenshot": screenshot_path,
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def get_status(self) -> str:
        """Get browser agent status."""
        layers = []
        try:
            import scrapling

            layers.append("Scrapling ✅")
        except ImportError:
            layers.append("Scrapling ❌")

        try:
            import browser_use

            layers.append("browser-use ✅")
        except ImportError:
            layers.append("browser-use ❌")

        try:
            import playwright

            layers.append("Playwright ✅")
        except ImportError:
            layers.append("Playwright ❌")

        layers.append(f"Semantic DOM {'✅' if HAS_SEMANTIC else '❌'}")

        return (
            f"🌐 Browser Agent Status:\n"
            f"  Layers: {' | '.join(layers)}\n"
            f"  Active Browser: {'Yes' if self._browser else 'No'}\n"
            f"  Downloads: {DOWNLOADS_DIR}\n"
            f"  Screenshots: {SCREENSHOTS_DIR}"
        )
