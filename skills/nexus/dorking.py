"""
Nexus Dorking Engine — LLM-crafted advanced search queries.

Instead of static keyword searches, the LLM generates targeted
Google dork queries using site:, intitle:, inurl:, filetype: operators.
Uses DuckDuckGo as the execution backend (no API key needed).
"""

import asyncio
import logging

log = logging.getLogger("Nexus.Dorking")

# Avoid importing at module level — lazy load
_ddgs_class = None


def _get_ddgs():
    global _ddgs_class
    if _ddgs_class is None:
        try:
            from ddgs import DDGS

            _ddgs_class = DDGS
        except ImportError:
            from duckduckgo_search import DDGS

            _ddgs_class = DDGS
    return _ddgs_class


DORK_GENERATION_PROMPT = """You are an elite OSINT researcher. Generate 20 highly targeted search queries (Google dorks) to find the BEST, most HIDDEN tools, libraries, and implementations for:

TARGET CAPABILITY: "{target}"
SYSTEM: AMD RX 6600, Arch Linux, Wayland, Python 3.14, 16GB RAM

RULES:
1. Use advanced operators: site:, intitle:, inurl:, filetype:, intext:
2. Target SPECIFIC sites: github.com, reddit.com/r/LocalLLaMA, news.ycombinator.com, dev.to, arxiv.org
3. Include queries for HIDDEN gems (few stars but high quality)
4. Include queries that find COMPARISON articles ("X vs Y", "best X for Linux")
5. Include queries that find DEPENDENCY trees ("requirements.txt" + tool name)
6. Include queries for specific code patterns (filetype:py + imports)
7. Mix broad and hyper-specific queries
8. AVOID generic queries like "AI tools" — be SPECIFIC

Return a JSON array of 20 query strings. Example:
["site:github.com inurl:README \\"browser automation\\" \\"LLM\\" python", "site:reddit.com/r/LocalLLaMA \\"best browser agent\\" open source", ...]

Return ONLY the JSON array, no explanation."""


REFINEMENT_PROMPT = """Based on these initial search results for "{target}", generate 10 MORE SPECIFIC follow-up dork queries.

INITIAL FINDINGS:
{findings}

Generate queries that:
1. Dig DEEPER into the most promising tools found
2. Find ALTERNATIVES to the top tools
3. Find COMPARISON benchmarks
4. Find INTEGRATION examples with Python
5. Find issues/limitations discussions

Return ONLY a JSON array of 10 query strings."""


class DorkingEngine:
    """LLM-powered search query generator and executor."""

    def __init__(self, llm):
        self.llm = llm
        self._visited = set()
        self._rate_delay = 2.0  # seconds between DDG calls

    async def generate_dorks(self, target: str) -> list[str]:
        """Use LLM to generate advanced dork queries for a target."""
        prompt = DORK_GENERATION_PROMPT.format(target=target)
        result = await self.llm.ask_json(prompt, max_tokens=1200)
        if isinstance(result, list):
            dorks = [str(d) for d in result if isinstance(d, str) and len(d) > 5]
            log.info(f"  [Dorking] Generated {len(dorks)} dork queries")
            return dorks
        # Fallback: generate basic dorks
        return self._fallback_dorks(target)

    async def refine_dorks(self, target: str, findings_summary: str) -> list[str]:
        """Generate follow-up dorks based on initial findings (multi-hop)."""
        prompt = REFINEMENT_PROMPT.format(
            target=target, findings=findings_summary[:1500]
        )
        result = await self.llm.ask_json(prompt, max_tokens=800)
        if isinstance(result, list):
            return [str(d) for d in result if isinstance(d, str)]
        return []

    async def execute_dorks(
        self, dorks: list[str], max_results_per: int = 15
    ) -> list[dict]:
        """Execute dork queries via DuckDuckGo and return URLs + snippets."""
        DDGS = _get_ddgs()
        all_results = []

        for dork in dorks:
            if not dork.strip():
                continue
            try:
                results = await asyncio.to_thread(
                    self._search_ddg, dork, max_results_per, DDGS
                )
                for r in results:
                    url = r.get("href", "")
                    if url and url.startswith("http") and url not in self._visited:
                        self._visited.add(url)
                        all_results.append(
                            {
                                "url": url,
                                "title": r.get("title", ""),
                                "snippet": r.get("body", ""),
                                "source_query": dork,
                            }
                        )
            except Exception as e:
                log.debug(f"  [Dorking] Query failed: {e}")
            await asyncio.sleep(self._rate_delay)

        log.info(
            f"  [Dorking] {len(all_results)} unique results from {len(dorks)} dorks"
        )
        return all_results

    def _search_ddg(self, query: str, max_results: int, DDGS) -> list:
        """Synchronous DDG search."""
        results = []
        # Truncate very long queries
        words = query.split()
        if len(words) > 12:
            query = " ".join(words[:12])
        try:
            with DDGS() as ddgs:
                for r in ddgs.text(query, max_results=max_results):
                    results.append(r)
        except Exception as e:
            log.debug(f"  [Dorking] DDG error: {e}")
        return results

    def _fallback_dorks(self, target: str) -> list[str]:
        """Generate basic dorks without LLM."""
        words = target.lower().split()[:4]
        core = " ".join(words)
        return [
            f"site:github.com {core} python",
            f"site:github.com {core} tool linux",
            f'site:github.com intitle:"awesome" {core}',
            f"site:reddit.com {core} open source",
            f"site:news.ycombinator.com {core}",
            f"site:dev.to {core} tutorial",
            f'"{core}" best tool linux 2025',
            f'"{core}" vs site:reddit.com',
            f"site:arxiv.org {core} 2025",
            f"site:pypi.org {core}",
        ]
