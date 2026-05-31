"""
Nexus Network Layer — Anti-detection, rate limit evasion, multi-backend search.

Problems solved:
  - DuckDuckGo blocks bots → multiple search backends (DDG, Brave, Google scraping)
  - GitHub API only 10 searches/min unauthenticated → use PAT token (5000/hr)
  - Reddit bot detection → rotating User-Agents + proper delays
  - Rate limits → adaptive backoff with MAX cap (don't waste hours waiting)
  - Bot detection → randomized delays, realistic headers, session rotation

Strategy: If one source is blocked, SKIP IT and move to the next.
Never wait more than 30s for any single rate limit.
"""

import asyncio
import random
import time
import logging
import re
from urllib.parse import quote_plus, urlparse
from typing import Optional

import httpx
import trafilatura

log = logging.getLogger("Nexus.Network")

# Rotating User-Agents (realistic browser profiles)
USER_AGENTS = [
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]

# Rate limit tracking per domain
_rate_tracker: dict[str, dict] = {}  # domain -> {blocked_until, fail_count}

# Max time to wait for any rate limit
MAX_RATE_WAIT = 30  # seconds


def get_headers() -> dict:
    """Get randomized browser headers."""
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }


def is_domain_blocked(domain: str) -> bool:
    """Check if a domain is currently rate-limited."""
    info = _rate_tracker.get(domain, {})
    blocked_until = info.get("blocked_until", 0)
    if time.time() < blocked_until:
        return True
    return False


def mark_rate_limited(domain: str, wait_seconds: int = 60):
    """Mark a domain as rate-limited."""
    if domain not in _rate_tracker:
        _rate_tracker[domain] = {"fail_count": 0, "blocked_until": 0}
    _rate_tracker[domain]["fail_count"] += 1
    _rate_tracker[domain]["blocked_until"] = time.time() + min(wait_seconds, 120)
    log.warning(f"  [Network] {domain} rate-limited, skipping for {wait_seconds}s")


# ─── Smart Search (multi-backend) ────────────────────


async def smart_search(query: str, max_results: int = 10) -> list[dict]:
    """Search using multiple backends. If one fails, try the next."""
    results = []

    # Backend 1: DuckDuckGo (via DDGS library)
    if not is_domain_blocked("duckduckgo.com"):
        try:
            results = await _search_ddg(query, max_results)
            if results:
                return results
        except Exception as e:
            log.debug(f"  [Search] DDG failed: {e}")
            mark_rate_limited("duckduckgo.com", 120)

    # Backend 2: DuckDuckGo HTML fallback (different endpoint)
    if not is_domain_blocked("html.duckduckgo.com"):
        try:
            results = await _search_ddg_html(query, max_results)
            if results:
                return results
        except Exception:
            mark_rate_limited("html.duckduckgo.com", 120)

    # Backend 3: Brave Search (free, no API key needed for basic)
    if not is_domain_blocked("search.brave.com"):
        try:
            results = await _search_brave(query, max_results)
            if results:
                return results
        except Exception:
            mark_rate_limited("search.brave.com", 60)

    # Backend 4: Google scraping (last resort, most aggressive bot detection)
    if not is_domain_blocked("google.com"):
        try:
            results = await _search_google_scrape(query, max_results)
            if results:
                return results
        except Exception:
            mark_rate_limited("google.com", 300)

    log.warning(f"  [Search] All backends failed for: {query[:50]}")
    return []


async def _search_ddg(query: str, max_results: int) -> list[dict]:
    """DuckDuckGo via library."""
    from duckduckgo_search import DDGS
    import warnings

    warnings.filterwarnings("ignore")

    def _do():
        with DDGS() as ddg:
            return list(ddg.text(query, max_results=max_results))

    results = await asyncio.to_thread(_do)
    if not results:
        raise Exception("No results (likely rate-limited)")

    return [
        {
            "title": r.get("title", ""),
            "url": r.get("href", ""),
            "snippet": r.get("body", ""),
        }
        for r in results
    ]


async def _search_ddg_html(query: str, max_results: int) -> list[dict]:
    """DuckDuckGo HTML version (different endpoint, sometimes works when API doesn't)."""
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    async with httpx.AsyncClient(
        timeout=12, headers=get_headers(), follow_redirects=True
    ) as client:
        resp = await client.get(url)
        if resp.status_code != 200:
            raise Exception(f"Status {resp.status_code}")

        results = []
        # Parse HTML results
        links = re.findall(
            r'<a rel="nofollow" class="result__a" href="([^"]+)"[^>]*>(.*?)</a>',
            resp.text,
        )
        snippets = re.findall(
            r'<a class="result__snippet"[^>]*>(.*?)</a>', resp.text, re.DOTALL
        )

        for i, (href, title) in enumerate(links[:max_results]):
            snippet = snippets[i] if i < len(snippets) else ""
            # Clean HTML tags
            title = re.sub(r"<[^>]+>", "", title).strip()
            snippet = re.sub(r"<[^>]+>", "", snippet).strip()
            if href.startswith("//duckduckgo.com/l/?"):
                # Extract actual URL
                m = re.search(r"uddg=([^&]+)", href)
                if m:
                    from urllib.parse import unquote

                    href = unquote(m.group(1))
            results.append({"title": title, "url": href, "snippet": snippet})

        if not results:
            raise Exception("No results parsed")
        return results


async def _search_brave(query: str, max_results: int) -> list[dict]:
    """Brave Search scraping (no API key needed)."""
    url = f"https://search.brave.com/search?q={quote_plus(query)}"
    async with httpx.AsyncClient(
        timeout=12, headers=get_headers(), follow_redirects=True
    ) as client:
        resp = await client.get(url)
        if resp.status_code != 200:
            raise Exception(f"Status {resp.status_code}")

        results = []
        # Extract result links and titles
        blocks = re.findall(
            r'<a[^>]*href="(https?://[^"]+)"[^>]*>\s*<span[^>]*>(.*?)</span>', resp.text
        )
        for href, title in blocks[:max_results]:
            title = re.sub(r"<[^>]+>", "", title).strip()
            if title and not any(x in href for x in ["brave.com", "javascript:"]):
                results.append({"title": title, "url": href, "snippet": ""})

        if not results:
            raise Exception("No results parsed")
        return results


async def _search_google_scrape(query: str, max_results: int) -> list[dict]:
    """Google scraping (last resort)."""
    url = f"https://www.google.com/search?q={quote_plus(query)}&num={max_results}"
    async with httpx.AsyncClient(
        timeout=12, headers=get_headers(), follow_redirects=True
    ) as client:
        resp = await client.get(url)
        if resp.status_code != 200:
            raise Exception(f"Status {resp.status_code}")

        results = []
        # Extract result links
        links = re.findall(r'<a href="/url\?q=(https?://[^&"]+)', resp.text)
        for href in links[:max_results]:
            from urllib.parse import unquote

            href = unquote(href)
            if not any(
                x in href for x in ["google.com", "youtube.com", "accounts.google"]
            ):
                results.append({"title": "", "url": href, "snippet": ""})

        if not results:
            raise Exception("No results parsed")
        return results


# ─── Smart Scraping (anti-detection) ─────────────────


async def smart_scrape(url: str, max_retries: int = 2) -> str:
    """Scrape a URL with anti-detection and retry logic."""
    domain = urlparse(url).netloc
    if is_domain_blocked(domain):
        return ""

    for attempt in range(max_retries + 1):
        try:
            async with httpx.AsyncClient(
                timeout=12,
                headers=get_headers(),
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)

                if resp.status_code == 429:
                    retry_after = int(resp.headers.get("Retry-After", "30"))
                    wait = min(retry_after, MAX_RATE_WAIT)
                    if wait > 10:
                        mark_rate_limited(domain, wait)
                        return ""
                    await asyncio.sleep(wait)
                    continue

                if resp.status_code == 403:
                    mark_rate_limited(domain, 60)
                    return ""

                if resp.status_code != 200:
                    return ""

                content_type = resp.headers.get("content-type", "")
                if "text/html" not in content_type and "text/plain" not in content_type:
                    return ""

                text = await asyncio.to_thread(trafilatura.extract, resp.text)
                if text and len(text) > 100:
                    return re.sub(r"\n+", "\n", text).strip()
                return ""

        except httpx.TimeoutException:
            if attempt == max_retries:
                return ""
            await asyncio.sleep(1)
        except Exception:
            return ""

    return ""


# ─── GitHub API (authenticated) ──────────────────────


async def github_api(endpoint: str, token: str = "") -> Optional[dict]:
    """Call GitHub API with authentication for higher rate limits."""
    headers = {
        **get_headers(),
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
        # With token: 5000 req/hr (vs 60/hr without)

    if is_domain_blocked("api.github.com"):
        return None

    url = f"https://api.github.com{endpoint}" if endpoint.startswith("/") else endpoint

    try:
        async with httpx.AsyncClient(timeout=15, headers=headers) as client:
            resp = await client.get(url)

            if resp.status_code == 403:
                remaining = int(resp.headers.get("X-RateLimit-Remaining", "0"))
                if remaining == 0:
                    reset = int(resp.headers.get("X-RateLimit-Reset", "0"))
                    wait = max(0, reset - int(time.time()))
                    wait = min(wait, MAX_RATE_WAIT)
                    mark_rate_limited("api.github.com", wait)
                return None

            if resp.status_code == 200:
                return resp.json()

    except Exception as e:
        log.debug(f"  [GitHub] API error: {e}")

    return None


# ─── Randomized Delay ────────────────────────────────


async def polite_delay(min_sec: float = 0.5, max_sec: float = 2.0):
    """Random delay to look human-like."""
    await asyncio.sleep(random.uniform(min_sec, max_sec))


def get_rate_status() -> dict:
    """Get current rate limit status for all domains."""
    now = time.time()
    return {
        domain: {
            "blocked": now < info.get("blocked_until", 0),
            "fails": info.get("fail_count", 0),
            "unblock_in": max(0, int(info.get("blocked_until", 0) - now)),
        }
        for domain, info in _rate_tracker.items()
    }
