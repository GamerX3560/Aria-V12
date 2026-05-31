"""
Nexus GitHub Deep Miner — Goes far beyond basic API search.

Capabilities:
  1. LLM-crafted search queries
  2. Dependency graph traversal (requirements.txt mining)
  3. README semantic analysis with LLM
  4. Code pattern search (find files with specific imports)
  5. Issue tracker mining (unsolved problems = opportunities)
  6. Fork analysis (experimental features in forks)
  7. Stargazer overlap (people who star X also star Y)
"""

import asyncio
import re
import logging
from urllib.parse import quote_plus

import httpx

log = logging.getLogger("Nexus.GitHub")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/vnd.github+json",
}


class GitHubMiner:
    """Deep GitHub intelligence gathering."""

    def __init__(self, llm, token: str = ""):
        self.llm = llm
        self.token = token
        # Search headers: NO auth token (unauthenticated search is more reliable,
        # 10 req/min is enough with our rate limiting)
        self._search_headers = {**HEADERS}
        # Content headers: WITH auth token for higher rate limits on raw content
        self._content_headers = {**HEADERS}
        if token:
            self._content_headers["Authorization"] = f"token {token}"
        self._visited_repos = set()
        self._rate_wait = 2.0

    # ─── 1. LLM-Crafted Repo Search ─────────────────────

    async def search_repos_smart(self, target: str, max_pages: int = 3) -> list[dict]:
        """Generate multiple search queries via LLM, then search GitHub."""
        queries = await self._generate_queries(target)
        all_repos = []
        seen = set()

        for q in queries:
            repos = await self._api_search(q, max_pages=max_pages)
            for r in repos:
                if r["name"] not in seen:
                    seen.add(r["name"])
                    all_repos.append(r)
            await asyncio.sleep(self._rate_wait)

        # Sort by relevance heuristic: stars aren't everything
        all_repos.sort(key=lambda x: self._quality_score(x), reverse=True)
        log.info(f"  [GitHub] Found {len(all_repos)} unique repos")
        return all_repos

    async def _generate_queries(self, target: str) -> list[str]:
        """LLM generates targeted GitHub search queries."""
        prompt = f"""Generate 8 GitHub search queries for: "{target}"

RULES:
1. Each query MAX 6 words (GitHub search breaks with more)
2. Include specific tool/library names you know about
3. Target NICHE repos, not mega-popular generic ones
4. Include "stars:<50000" to avoid mega-repos
5. Include "language:python" where appropriate
6. One query should include "awesome" for curated lists

Return JSON array: ["query1", "query2", ...]"""
        result = await self.llm.ask_json(prompt, max_tokens=400)
        if isinstance(result, list):
            return [str(q)[:80] for q in result if isinstance(q, str)]
        # Fallback
        words = target.split()[:3]
        core = " ".join(words)
        return [f"{core} python", f"{core} tool", f"awesome {core}", f"{core} agent"]

    # ─── 2. API Search ───────────────────────────────────

    async def _api_search(self, query: str, max_pages: int = 2) -> list[dict]:
        """Search GitHub API with pagination. Uses UNAUTHENTICATED requests."""
        repos = []
        words = query.split()
        if len(words) > 8:
            query = " ".join(words[:8])

        async with httpx.AsyncClient(
            timeout=15, headers=self._search_headers, follow_redirects=True
        ) as client:
            for page in range(1, max_pages + 1):
                try:
                    full_q = f"{query} pushed:>2024-01-01"
                    url = f"https://api.github.com/search/repositories?q={quote_plus(full_q)}&per_page=30&page={page}"
                    resp = await client.get(url)
                    if resp.status_code == 403:
                        # Rate limited — wait but cap at 30s
                        wait = min(30, 10)
                        log.warning(f"  [GitHub] Rate limit, waiting {wait}s...")
                        await asyncio.sleep(wait)
                        continue
                    if resp.status_code == 422:
                        # Validation error — query too complex
                        log.debug(f"  [GitHub] Query too complex: {query}")
                        break
                    if resp.status_code != 200:
                        log.debug(
                            f"  [GitHub] Status {resp.status_code} for: {query[:50]}"
                        )
                        break
                    for r in resp.json().get("items", []):
                        repos.append(self._extract_repo(r))
                    await asyncio.sleep(self._rate_wait)
                except Exception as e:
                    log.debug(f"  [GitHub] API error: {e}")
                    break
        return repos

    def _extract_repo(self, r: dict) -> dict:
        return {
            "name": r["full_name"],
            "url": r["html_url"],
            "stars": r.get("stargazers_count", 0),
            "forks": r.get("forks_count", 0),
            "description": (r.get("description") or "")[:300],
            "language": r.get("language", "?"),
            "updated": r.get("updated_at", ""),
            "topics": r.get("topics", []),
            "license": (r.get("license") or {}).get("spdx_id", "?"),
            "open_issues": r.get("open_issues_count", 0),
            "size_kb": r.get("size", 0),
        }

    def _quality_score(self, repo: dict) -> float:
        """Heuristic quality score beyond just stars."""
        s = repo.get("stars", 0)
        f = repo.get("forks", 0)
        issues = repo.get("open_issues", 0)
        desc_len = len(repo.get("description", ""))
        topics = len(repo.get("topics", []))

        # Favor repos with good description, topics, moderate stars
        score = min(s, 5000) * 0.3  # cap star influence
        score += min(f, 500) * 0.2
        score += desc_len * 0.1
        score += topics * 50
        score += 100 if repo.get("license", "?") != "?" else 0
        # Penalty for too many open issues relative to stars
        if s > 0 and issues / max(s, 1) > 0.5:
            score *= 0.7
        return score

    # ─── 3. Deep Repo Analysis ───────────────────────────

    async def analyze_repo_deep(self, repo_name: str) -> dict:
        """Deep-dive into a single repo: README + deps + structure."""
        info = {"name": repo_name}

        # Fetch README
        readme = await self._fetch_readme(repo_name)
        info["readme"] = readme[:5000] if readme else ""

        # Parse dependencies from requirements.txt / pyproject.toml
        deps = await self._fetch_dependencies(repo_name)
        info["dependencies"] = deps

        # LLM analysis of README
        if readme:
            analysis = await self.llm.ask(
                f"""Analyze this GitHub repo README for "{repo_name}":

{readme[:2500]}

Answer in JSON:
{{
  "purpose": "one sentence what it does",
  "key_features": ["feature1", "feature2"],
  "requires_nvidia": true/false,
  "supports_linux": true/false,
  "python_compatible": true/false,
  "active_maintenance": true/false,
  "integration_difficulty": "easy/medium/hard",
  "useful_for_aria": "one sentence how ARIA could use this"
}}""",
                max_tokens=400,
            )
            info["llm_analysis"] = analysis

        return info

    async def _fetch_readme(self, repo_name: str) -> str:
        """Fetch README.md from a repo. Uses auth for higher rate limits."""
        for branch in ["main", "master"]:
            url = f"https://raw.githubusercontent.com/{repo_name}/{branch}/README.md"
            try:
                async with httpx.AsyncClient(
                    timeout=10, headers=self._content_headers
                ) as client:
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        return resp.text[:8000]
            except Exception:
                pass
        return ""

    async def _fetch_dependencies(self, repo_name: str) -> list[str]:
        """Extract dependencies from requirements.txt or pyproject.toml."""
        deps = []
        for branch in ["main", "master"]:
            for fname in ["requirements.txt", "pyproject.toml", "setup.py"]:
                url = f"https://raw.githubusercontent.com/{repo_name}/{branch}/{fname}"
                try:
                    async with httpx.AsyncClient(
                        timeout=8, headers=self._content_headers
                    ) as client:
                        resp = await client.get(url)
                        if resp.status_code == 200:
                            if fname == "requirements.txt":
                                for line in resp.text.splitlines():
                                    line = line.strip()
                                    if line and not line.startswith("#"):
                                        pkg = re.split(r"[><=~!]", line)[0].strip()
                                        if pkg:
                                            deps.append(pkg)
                            elif fname == "pyproject.toml":
                                matches = re.findall(
                                    r'"([a-zA-Z][a-zA-Z0-9_-]+)"', resp.text
                                )
                                deps.extend(matches[:30])
                            return list(set(deps))
                except Exception:
                    pass
        return deps

    # ─── 4. Dependency Graph Traversal ────────────────────

    async def mine_dependency_graph(
        self, repos: list[dict], depth: int = 2
    ) -> list[str]:
        """Find hidden gems by analyzing what top repos depend on.

        If 5 top repos all depend on 'litellm', that's a hidden gem worth investigating.
        """
        dep_counts: dict[str, int] = {}
        dep_sources: dict[str, list[str]] = {}

        for repo in repos[:15]:  # Analyze top 15
            deps = await self._fetch_dependencies(repo["name"])
            for dep in deps:
                dep_lower = dep.lower()
                dep_counts[dep_lower] = dep_counts.get(dep_lower, 0) + 1
                dep_sources.setdefault(dep_lower, []).append(repo["name"])
            await asyncio.sleep(0.5)

        # Find deps used by multiple repos (hidden gems!)
        common_deps = sorted(dep_counts.items(), key=lambda x: x[1], reverse=True)
        hidden_gems = [
            dep
            for dep, count in common_deps
            if count >= 2
            and dep
            not in {
                "requests",
                "numpy",
                "pydantic",
                "httpx",
                "aiohttp",
                "pytest",
                "setuptools",
                "click",
                "typer",
                "fastapi",
                "flask",
                "django",
                "torch",
                "tensorflow",
            }
        ]

        if hidden_gems:
            log.info(
                f"  [GitHub] Dependency graph found {len(hidden_gems)} hidden gems: {hidden_gems[:10]}"
            )
        return hidden_gems[:20]

    # ─── 5. Code Search ──────────────────────────────────

    async def search_code_patterns(self, patterns: list[str]) -> list[dict]:
        """Search GitHub for specific code patterns (e.g., import combinations)."""
        results = []
        async with httpx.AsyncClient(
            timeout=15, headers=self._search_headers
        ) as client:
            for pattern in patterns[:5]:
                try:
                    url = f"https://api.github.com/search/code?q={quote_plus(pattern)}&per_page=10"
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        for item in resp.json().get("items", [])[:5]:
                            repo = item.get("repository", {})
                            results.append(
                                {
                                    "repo": repo.get("full_name", ""),
                                    "file": item.get("path", ""),
                                    "url": item.get("html_url", ""),
                                    "pattern": pattern,
                                }
                            )
                    await asyncio.sleep(
                        self._rate_wait * 2
                    )  # Code search is heavily rate-limited
                except Exception as e:
                    log.debug(f"  [GitHub] Code search error: {e}")
        return results
