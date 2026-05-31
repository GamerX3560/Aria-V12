"""
Nexus Multi-Vector Collector — Orchestrates all 7 intelligence gathering vectors.

Vectors:
  1. LLM-Crafted Google Dorking (via dorking.py)
  2. GitHub Deep Mining (via github_miner.py)
  3. Forum Intelligence (Reddit, HN, StackOverflow)
  4. Awesome List Cascade
  5. ArXiv / Papers
  6. Package Registry Mining (PyPI, AUR)
  7. Web scraping with LLM-guided link following
"""

import asyncio
import re
import logging
from urllib.parse import quote_plus, urlparse

import httpx
import trafilatura

log = logging.getLogger("Nexus.Collector")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
}

# Domains to always skip
SKIP_DOMAINS = {
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "twitter.com",
    "instagram.com",
    "tiktok.com",
    "linkedin.com",
    "pinterest.com",
}


class MultiVectorCollector:
    """Orchestrates all intelligence gathering vectors."""

    def __init__(self, llm, dorking_engine, github_miner, checkpointer=None):
        self.llm = llm
        self.dorking = dorking_engine
        self.github = github_miner
        self.checkpoint = checkpointer
        self._visited = set()

    async def collect_all(self, target: str) -> dict:
        """Run all collection vectors for a target capability."""
        results = {
            "target": target,
            "dork_results": [],
            "github_repos": [],
            "github_deep_analyses": [],
            "dependency_gems": [],
            "forum_insights": [],
            "awesome_tools": [],
            "arxiv_papers": [],
            "package_discoveries": [],
            "web_pages": [],
        }

        # ─── Vector 1: Google Dorking ─────────────────
        if not (self.checkpoint and self.checkpoint.is_done(f"{target}:dorking")):
            log.info("  Vector 1/7: LLM-Crafted Dorking...")
            dorks = await self.dorking.generate_dorks(target)
            dork_results = await self.dorking.execute_dorks(dorks)
            results["dork_results"] = dork_results
            if self.checkpoint:
                self.checkpoint.mark_done(
                    f"{target}:dorking", {"count": len(dork_results)}
                )
        else:
            log.info("  Vector 1/7: Dorking (cached)")

        # ─── Vector 2: GitHub Deep Mining ─────────────
        if not (self.checkpoint and self.checkpoint.is_done(f"{target}:github")):
            log.info("  Vector 2/7: GitHub Deep Mining...")
            repos = await self.github.search_repos_smart(target)
            results["github_repos"] = repos[:30]

            # Deep-analyze top 10
            for repo in repos[:10]:
                analysis = await self.github.analyze_repo_deep(repo["name"])
                results["github_deep_analyses"].append(analysis)
                await asyncio.sleep(0.5)

            # Dependency graph mining
            gems = await self.github.mine_dependency_graph(repos)
            results["dependency_gems"] = gems
            if self.checkpoint:
                self.checkpoint.mark_done(
                    f"{target}:github", {"repos": len(repos), "gems": len(gems)}
                )
        else:
            log.info("  Vector 2/7: GitHub (cached)")

        # ─── Vector 3: Forum Intelligence ─────────────
        if not (self.checkpoint and self.checkpoint.is_done(f"{target}:forums")):
            log.info("  Vector 3/7: Forum Intelligence...")
            forums = await self._collect_forums(target)
            results["forum_insights"] = forums
            if self.checkpoint:
                self.checkpoint.mark_done(f"{target}:forums", {"count": len(forums)})
        else:
            log.info("  Vector 3/7: Forums (cached)")

        # ─── Vector 4: Awesome List Cascade ───────────
        if not (self.checkpoint and self.checkpoint.is_done(f"{target}:awesome")):
            log.info("  Vector 4/7: Awesome List Cascade...")
            awesome = await self._collect_awesome_lists(target)
            results["awesome_tools"] = awesome
            if self.checkpoint:
                self.checkpoint.mark_done(f"{target}:awesome", {"count": len(awesome)})
        else:
            log.info("  Vector 4/7: Awesome Lists (cached)")

        # ─── Vector 5: ArXiv Papers ───────────────────
        if not (self.checkpoint and self.checkpoint.is_done(f"{target}:arxiv")):
            log.info("  Vector 5/7: ArXiv Papers...")
            papers = await self._collect_arxiv(target)
            results["arxiv_papers"] = papers
            if self.checkpoint:
                self.checkpoint.mark_done(f"{target}:arxiv", {"count": len(papers)})
        else:
            log.info("  Vector 5/7: ArXiv (cached)")

        # ─── Vector 6: Package Registries ─────────────
        if not (self.checkpoint and self.checkpoint.is_done(f"{target}:packages")):
            log.info("  Vector 6/7: Package Registry Mining...")
            packages = await self._collect_packages(target)
            results["package_discoveries"] = packages
            if self.checkpoint:
                self.checkpoint.mark_done(
                    f"{target}:packages", {"count": len(packages)}
                )
        else:
            log.info("  Vector 6/7: Packages (cached)")

        # ─── Vector 7: LLM-Guided Web Crawl ──────────
        if not (self.checkpoint and self.checkpoint.is_done(f"{target}:webcrawl")):
            log.info("  Vector 7/7: LLM-Guided Web Crawl...")
            pages = await self._crawl_with_llm(target, results["dork_results"])
            results["web_pages"] = pages
            if self.checkpoint:
                self.checkpoint.mark_done(f"{target}:webcrawl", {"count": len(pages)})
        else:
            log.info("  Vector 7/7: Web Crawl (cached)")

        return results

    # ─── Forum Intelligence ──────────────────────────

    async def _collect_forums(self, target: str) -> list[dict]:
        """Scrape Reddit, HN, and Stack Overflow for real-world opinions."""
        insights = []
        core = " ".join(target.split()[:4])

        # Reddit subreddits to search
        subreddits = [
            "LocalLLaMA",
            "linux",
            "archlinux",
            "commandline",
            "selfhosted",
            "Python",
            "MachineLearning",
        ]
        for sub in subreddits[:4]:
            url = f"https://old.reddit.com/r/{sub}/search/?q={quote_plus(core)}&restrict_sr=on&sort=top&t=year"
            text = await self._scrape_url(url)
            if text and len(text) > 200:
                # LLM extracts actionable insights
                analysis = await self.llm.ask(
                    f"""Extract the top 3 actionable insights from this Reddit discussion about "{target}":

{text[:2000]}

For each insight, provide:
- Tool/library mentioned
- What users say about it (positive/negative)
- Consensus verdict

Return JSON array of objects: [{{"tool": "...", "sentiment": "positive/negative/mixed", "quote": "..."}}]""",
                    max_tokens=400,
                )
                insights.append(
                    {"source": f"reddit/r/{sub}", "url": url, "analysis": analysis}
                )
            await asyncio.sleep(1.5)

        # Hacker News
        hn_url = f"https://hn.algolia.com/api/v1/search?query={quote_plus(core)}&tags=story&hitsPerPage=10"
        try:
            async with httpx.AsyncClient(timeout=10, headers=HEADERS) as client:
                resp = await client.get(hn_url)
                if resp.status_code == 200:
                    for hit in resp.json().get("hits", [])[:5]:
                        insights.append(
                            {
                                "source": "hackernews",
                                "title": hit.get("title", ""),
                                "url": hit.get("url", ""),
                                "points": hit.get("points", 0),
                                "comments": hit.get("num_comments", 0),
                            }
                        )
        except Exception as e:
            log.debug(f"  [Forums] HN error: {e}")

        log.info(f"  [Forums] Collected {len(insights)} forum insights")
        return insights

    # ─── Awesome List Cascade ────────────────────────

    async def _collect_awesome_lists(self, target: str) -> list[dict]:
        """Find awesome-lists → parse → follow links → LLM score each tool."""
        tools = []
        core = " ".join(target.split()[:3])

        # Search for awesome lists
        queries = [f"awesome {core}", f"awesome-list {core}", f"curated {core}"]
        for q in queries:
            try:
                async with httpx.AsyncClient(
                    timeout=12,
                    headers={**HEADERS, "Accept": "application/vnd.github+json"},
                ) as client:
                    url = f"https://api.github.com/search/repositories?q={quote_plus(q)}&per_page=5"
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        for repo in resp.json().get("items", []):
                            name = repo["full_name"]
                            readme = await self.github._fetch_readme(name)
                            if readme:
                                # Extract all GitHub links from README
                                links = re.findall(
                                    r"https?://github\.com/[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+",
                                    readme,
                                )
                                for link in list(set(links))[:20]:
                                    tools.append(
                                        {
                                            "url": link,
                                            "source_list": name,
                                        }
                                    )
                            await asyncio.sleep(1)
            except Exception as e:
                log.debug(f"  [Awesome] Error: {e}")
            await asyncio.sleep(2)

        log.info(f"  [Awesome] Found {len(tools)} tools from awesome lists")
        return tools

    # ─── ArXiv Papers ────────────────────────────────

    async def _collect_arxiv(self, target: str) -> list[dict]:
        """Search ArXiv for recent papers on the topic."""
        papers = []
        core = " ".join(target.split()[:4])
        url = f"https://export.arxiv.org/api/query?search_query=all:{quote_plus(core)}&max_results=10&sortBy=submittedDate&sortOrder=descending"
        try:
            async with httpx.AsyncClient(timeout=15, headers=HEADERS) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    # Simple XML parsing for ArXiv Atom feed
                    entries = re.findall(r"<entry>(.*?)</entry>", resp.text, re.DOTALL)
                    for entry in entries[:10]:
                        title = re.search(r"<title>(.*?)</title>", entry, re.DOTALL)
                        summary = re.search(
                            r"<summary>(.*?)</summary>", entry, re.DOTALL
                        )
                        link = re.search(r"<id>(.*?)</id>", entry)
                        papers.append(
                            {
                                "title": title.group(1).strip() if title else "",
                                "summary": summary.group(1).strip()[:500]
                                if summary
                                else "",
                                "url": link.group(1).strip() if link else "",
                            }
                        )
        except Exception as e:
            log.debug(f"  [ArXiv] Error: {e}")
        log.info(f"  [ArXiv] Found {len(papers)} papers")
        return papers

    # ─── Package Registry Mining ─────────────────────

    async def _collect_packages(self, target: str) -> list[dict]:
        """Search PyPI for relevant packages."""
        packages = []
        core = " ".join(target.split()[:3])
        try:
            url = f"https://pypi.org/search/?q={quote_plus(core)}"
            text = await self._scrape_url(url)
            if text:
                # LLM extracts package names
                pkg_prompt = f"""From this PyPI search results page, extract all Python package names and their descriptions.

{text[:3000]}

Return JSON array: [{{"name": "pkg", "description": "what it does"}}]"""
                result = await self.llm.ask_json(pkg_prompt, max_tokens=600)
                if isinstance(result, list):
                    packages = result[:15]
        except Exception as e:
            log.debug(f"  [Packages] Error: {e}")
        log.info(f"  [Packages] Found {len(packages)} packages")
        return packages

    # ─── LLM-Guided Web Crawl ────────────────────────

    async def _crawl_with_llm(
        self, target: str, dork_results: list[dict], max_pages: int = 50
    ) -> list[dict]:
        """Crawl URLs from dorking results. LLM decides which links to follow."""
        pages = []
        crawled = 0

        for result in dork_results:
            if crawled >= max_pages:
                break
            url = result["url"]
            domain = urlparse(url).netloc
            if any(skip in domain for skip in SKIP_DOMAINS):
                continue
            if url in self._visited:
                continue

            text = await self._scrape_url(url)
            if not text or len(text) < 200:
                continue

            self._visited.add(url)
            crawled += 1

            # LLM scores relevance
            score = await self.llm.score_relevance(text, target)

            pages.append(
                {
                    "url": url,
                    "content": text[:5000],
                    "relevance_score": score,
                    "source_query": result.get("source_query", ""),
                }
            )

            # Multi-hop: if score > 70, follow internal links
            if score > 70:
                sub_links = self._extract_links(text, url)
                for sub_url in sub_links[:3]:
                    if crawled >= max_pages or sub_url in self._visited:
                        continue
                    # LLM decides whether to follow
                    should_follow = await self.llm.decide_follow(
                        sub_url, result.get("snippet", "")[:200], target
                    )
                    if should_follow:
                        sub_text = await self._scrape_url(sub_url)
                        if sub_text and len(sub_text) > 200:
                            self._visited.add(sub_url)
                            crawled += 1
                            sub_score = await self.llm.score_relevance(sub_text, target)
                            pages.append(
                                {
                                    "url": sub_url,
                                    "content": sub_text[:4000],
                                    "relevance_score": sub_score,
                                    "source_query": f"multi-hop from {url}",
                                }
                            )
                    await asyncio.sleep(0.3)

            await asyncio.sleep(0.5)

        # Sort by relevance
        pages.sort(key=lambda x: x.get("relevance_score", 0), reverse=True)
        log.info(
            f"  [WebCrawl] Crawled {crawled} pages, {len([p for p in pages if p['relevance_score'] > 60])} high-relevance"
        )
        return pages

    # ─── Utilities ───────────────────────────────────

    async def _scrape_url(self, url: str) -> str:
        """Extract clean text from URL using trafilatura."""
        try:
            async with httpx.AsyncClient(
                timeout=12, headers=HEADERS, follow_redirects=True
            ) as client:
                resp = await client.get(url)
                if resp.status_code == 200 and "text/html" in resp.headers.get(
                    "content-type", ""
                ):
                    text = await asyncio.to_thread(trafilatura.extract, resp.text)
                    if text and len(text) > 100:
                        return re.sub(r"\n+", "\n", text).strip()
        except Exception:
            pass
        return ""

    def _extract_links(self, text: str, base_url: str) -> list[str]:
        """Extract URLs from text content."""
        urls = re.findall(r'https?://[^\s<>"\')\]]+', text)
        return [
            u for u in urls if u != base_url and urlparse(u).netloc not in SKIP_DOMAINS
        ][:10]
