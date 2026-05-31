"""
Nexus Deep Analyzer — 5-stage LLM analysis pipeline.

UPGRADED: Now analyzes ALL collected data, not just GitHub repos.
Works with: web pages, forum insights, awesome tools, arxiv papers,
package discoveries, AND github repos.

Stages:
  1. Relevance Scoring (score web pages, repos, forums, arxiv — everything)
  2. Multi-Hop Reasoning (top discoveries trigger follow-up investigation)
  3. Cross-Reference Engine (find connections across ALL sources)
  4. Compatibility Verification (AMD/Arch/Wayland check on top tools)
  5. Integration Blueprint (how to plug into ARIA)
"""

import asyncio
import logging
import re

log = logging.getLogger("Nexus.Analyzer")

from skills.nexus.aria_context import SYSTEM_SPECS, ARIA_VISION, RESEARCH_DIRECTIVE

FULL_CONTEXT = f"{SYSTEM_SPECS}\n\n{ARIA_VISION}\n\n{RESEARCH_DIRECTIVE}"


class DeepAnalyzer:
    """5-stage LLM-powered analysis pipeline — works on ALL data types."""

    def __init__(self, llm):
        self.llm = llm

    async def analyze_all(self, target: str, collected: dict) -> dict:
        """Run the full 5-stage analysis pipeline on ALL collected data."""
        analysis = {
            "target": target,
            "scored_repos": [],
            "scored_pages": [],
            "scored_items": [],  # NEW: unified scored items from ALL sources
            "cross_references": [],
            "top_tools": [],
            "integration_blueprints": [],
            "multi_hop_discoveries": [],
            "final_synthesis": "",
        }

        # ─── Stage 1: Score EVERYTHING ────────────────
        log.info("  Stage 1/5: Scoring all discoveries...")

        # Score GitHub repos (if any)
        scored_repos = await self._score_repos(
            target, collected.get("github_repos", [])
        )
        analysis["scored_repos"] = scored_repos

        # Score web pages (most already scored during collection)
        scored_pages = await self._score_pages(target, collected.get("web_pages", []))
        analysis["scored_pages"] = scored_pages

        # Build unified items list from ALL sources
        all_items = []

        # Add repos
        for r in scored_repos:
            all_items.append(
                {
                    "name": r.get("name", ""),
                    "description": r.get("description", ""),
                    "url": r.get("url", ""),
                    "score": r.get("score", 0),
                    "source_type": "github_repo",
                    "stars": r.get("stars", 0),
                    "extra": r,
                }
            )

        # Add high-relevance web pages
        for p in scored_pages:
            if p.get("relevance_score", 0) >= 50:
                all_items.append(
                    {
                        "name": self._extract_name_from_url(p.get("url", "")),
                        "description": p.get("content", "")[:200],
                        "url": p.get("url", ""),
                        "score": p.get("relevance_score", 0),
                        "source_type": "web_page",
                        "extra": {"content": p.get("content", "")[:1000]},
                    }
                )

        # Add forum insights
        for f in collected.get("forum_insights", []):
            forum_analysis = f.get("analysis", "")
            if isinstance(forum_analysis, str) and len(forum_analysis) > 20:
                all_items.append(
                    {
                        "name": f"Forum: {f.get('source', 'unknown')}",
                        "description": forum_analysis[:200],
                        "url": f.get("url", ""),
                        "score": 70,  # Forum insights are pre-filtered
                        "source_type": "forum",
                        "extra": {"analysis": forum_analysis[:500]},
                    }
                )

        # Add awesome list tools
        for t in collected.get("awesome_tools", []):
            url = t.get("url", "")
            all_items.append(
                {
                    "name": self._extract_name_from_url(url),
                    "description": f"From awesome list: {t.get('source_list', '')}",
                    "url": url,
                    "score": 75,  # Curated = quality signal
                    "source_type": "awesome_list",
                    "extra": t,
                }
            )

        # Add arxiv papers
        for p in collected.get("arxiv_papers", []):
            all_items.append(
                {
                    "name": p.get("title", "")[:80],
                    "description": p.get("summary", "")[:200],
                    "url": p.get("url", ""),
                    "score": 65,
                    "source_type": "arxiv",
                    "extra": p,
                }
            )

        # Add package discoveries
        for pkg in collected.get("package_discoveries", []):
            if isinstance(pkg, dict):
                all_items.append(
                    {
                        "name": pkg.get("name", ""),
                        "description": pkg.get("description", ""),
                        "url": f"https://pypi.org/project/{pkg.get('name', '')}/",
                        "score": 60,
                        "source_type": "pypi",
                        "extra": pkg,
                    }
                )

        # Sort all items by score
        all_items.sort(key=lambda x: x.get("score", 0), reverse=True)
        analysis["scored_items"] = all_items

        total = len(all_items)
        high = len([i for i in all_items if i.get("score", 0) > 70])
        log.info(f"  [Scoring] {total} total items unified, {high} scored >70")

        # ─── Stage 2: Multi-Hop from Top Finds ───────
        log.info("  Stage 2/5: Multi-Hop Reasoning...")
        top_finds = [i for i in all_items if i.get("score", 0) > 70][:8]
        new_leads = await self._multi_hop(target, top_finds)
        analysis["multi_hop_discoveries"] = new_leads

        # ─── Stage 3: Cross-Reference ALL sources ────
        log.info("  Stage 3/5: Cross-Reference Engine...")
        xrefs = await self._cross_reference(target, collected, all_items)
        analysis["cross_references"] = xrefs

        # ─── Stage 4: Compatibility Check on top items ─
        log.info("  Stage 4/5: Compatibility Verification...")
        top_tools = await self._check_compatibility(
            target, all_items[:20], collected.get("github_deep_analyses", [])
        )
        analysis["top_tools"] = top_tools

        # ─── Stage 5: Integration Blueprints ─────────
        log.info("  Stage 5/5: Integration Blueprints...")
        blueprints = await self._generate_blueprints(target, top_tools[:5])
        analysis["integration_blueprints"] = blueprints

        # Final synthesis
        analysis["final_synthesis"] = await self._synthesize(target, analysis)

        return analysis

    # ─── Stage 1: Scoring ────────────────────────────

    async def _score_repos(self, target: str, repos: list[dict]) -> list[dict]:
        """Score each repo for relevance + quality."""
        scored = []
        for repo in repos[:25]:
            desc = repo.get("description", "")
            name = repo.get("name", "")
            content = f"{name}: {desc}"
            score = await self.llm.score_relevance(content, target)
            repo["score"] = score
            scored.append(repo)
        scored.sort(key=lambda x: x["score"], reverse=True)
        high = len([r for r in scored if r["score"] > 70])
        log.info(f"  [Scoring] {high}/{len(scored)} repos scored >70")
        return scored

    async def _score_pages(self, target: str, pages: list[dict]) -> list[dict]:
        """Score web pages (most already scored during collection)."""
        unscored = [p for p in pages if "relevance_score" not in p]
        for page in unscored:
            score = await self.llm.score_relevance(
                page.get("content", "")[:500], target
            )
            page["relevance_score"] = score
        pages.sort(key=lambda x: x.get("relevance_score", 0), reverse=True)
        return pages

    # ─── Stage 2: Multi-Hop Reasoning ────────────────

    async def _multi_hop(self, target: str, top_finds: list[dict]) -> list[dict]:
        """Each high-scoring finding triggers deeper investigation."""
        discoveries = []
        for find in top_finds:
            name = find.get("name", "")
            desc = find.get("description", "")
            source = find.get("source_type", "unknown")

            prompt = f"""A high-relevance {source} was found for "{target}": 
Name: {name}
Description: {desc}

Generate 3 FOLLOW-UP research questions that would help us:
1. Find ALTERNATIVES to this tool
2. Find tools that COMPLEMENT this one
3. Find DEEPER implementation details

Return JSON: [{{"question": "...", "search_query": "..."}}]"""

            result = await self.llm.ask_json(prompt, max_tokens=400)
            if isinstance(result, list):
                for item in result:
                    if isinstance(item, dict):
                        discoveries.append(
                            {
                                "source_tool": name,
                                "source_type": source,
                                "question": item.get("question", ""),
                                "search_query": item.get("search_query", ""),
                            }
                        )
            await asyncio.sleep(0.3)

        log.info(f"  [MultiHop] Generated {len(discoveries)} follow-up leads")
        return discoveries

    # ─── Stage 3: Cross-Reference ALL sources ─────────

    async def _cross_reference(
        self, target: str, collected: dict, all_items: list[dict]
    ) -> list[dict]:
        """Find connections between different sources mentioning the same tools."""
        all_mentions = {}

        # From repos
        for repo in collected.get("github_repos", []):
            name = repo.get("name", "").split("/")[-1].lower()
            if name:
                all_mentions.setdefault(name, []).append(
                    f"github:{repo.get('name', '')}"
                )

        # From dependency gems
        for gem in collected.get("dependency_gems", []):
            all_mentions.setdefault(gem.lower(), []).append("dependency-graph")

        # From awesome lists
        for tool in collected.get("awesome_tools", []):
            url = tool.get("url", "")
            name_match = re.search(r"github\.com/[^/]+/([^/]+)", url)
            if name_match:
                name = name_match.group(1).lower()
                all_mentions.setdefault(name, []).append(
                    f"awesome:{tool.get('source_list', '')}"
                )

        # From web pages — extract tool/project names from URLs
        for page in collected.get("web_pages", []):
            url = page.get("url", "")
            name_match = re.search(r"github\.com/[^/]+/([^/]+)", url)
            if name_match:
                name = name_match.group(1).lower()
                all_mentions.setdefault(name, []).append(f"web:{url[:60]}")

        # From forum insights — parse tool names from analysis text
        for forum in collected.get("forum_insights", []):
            analysis = forum.get("analysis", "")
            if isinstance(analysis, str):
                # Extract quoted tool names
                tools_mentioned = re.findall(r'"tool":\s*"([^"]+)"', analysis)
                for tool_name in tools_mentioned:
                    all_mentions.setdefault(tool_name.lower(), []).append(
                        f"forum:{forum.get('source', '')}"
                    )

        # From arxiv — extract key terms from titles
        for paper in collected.get("arxiv_papers", []):
            title = paper.get("title", "").lower()
            # Look for known tool names in paper titles
            for item in all_items:
                iname = item.get("name", "").lower()
                if iname and len(iname) > 3 and iname in title:
                    all_mentions.setdefault(iname, []).append(
                        f"arxiv:{paper.get('url', '')[:60]}"
                    )

        # Find tools mentioned in 2+ sources (cross-validated)
        cross_refs = []
        for tool, sources in all_mentions.items():
            unique_sources = list(set(sources))
            if len(unique_sources) >= 2:
                cross_refs.append(
                    {
                        "tool": tool,
                        "mentioned_in": unique_sources,
                        "confidence": min(len(unique_sources) * 25, 100),
                    }
                )

        cross_refs.sort(key=lambda x: x["confidence"], reverse=True)
        log.info(f"  [CrossRef] {len(cross_refs)} tools found in 2+ sources")
        return cross_refs

    # ─── Stage 4: Compatibility Check ────────────────

    async def _check_compatibility(
        self, target: str, items: list[dict], deep_analyses: list[dict]
    ) -> list[dict]:
        """LLM verifies each top tool works on our system.

        Works with ANY item type: repos, web pages, awesome tools, etc.
        """
        verified = []
        deep_map = {a.get("name", ""): a for a in deep_analyses}

        for item in items[:15]:
            name = item.get("name", "")
            desc = item.get("description", "")
            url = item.get("url", "")
            source_type = item.get("source_type", "unknown")

            # Try to get deep analysis data if available
            deep = deep_map.get(name, {})
            readme_excerpt = deep.get("readme", "")[:600]
            deps = deep.get("dependencies", [])

            # Get extra context from the item
            extra = item.get("extra", {})
            extra_content = ""
            if isinstance(extra, dict):
                extra_content = extra.get("content", extra.get("analysis", ""))
                if isinstance(extra_content, str):
                    extra_content = extra_content[:500]
                else:
                    extra_content = ""

            prompt = f"""Check if this tool/resource is compatible with our system:
SYSTEM: AMD RX 6600 (8GB VRAM), Arch Linux, Wayland, Python 3.14, Ollama

Tool: {name}
Source: {source_type}
URL: {url}
Description: {desc[:300]}
{f"README: {readme_excerpt}" if readme_excerpt else ""}
{f"Context: {extra_content}" if extra_content else ""}
{f"Dependencies: {", ".join(deps[:15])}" if deps else ""}

Check:
1. Does it need CUDA/NVIDIA? (instant disqualify)
2. Wayland support?
3. Python 3.14 compatible?
4. RAM/VRAM requirement?
5. Active maintenance?

Return JSON:
{{"compatible": true/false, "score": 0-100, "issues": ["issue1"], "install_cmd": "exact install command", "reason": "why compatible or not"}}"""

            result = await self.llm.ask_json(prompt, max_tokens=400)
            if result and isinstance(result, dict):
                item["compatibility"] = result
                if result.get("compatible", False):
                    verified.append(item)
            await asyncio.sleep(0.3)

        log.info(
            f"  [Compat] {len(verified)}/{min(len(items), 15)} tools passed compatibility"
        )
        return verified

    # ─── Stage 5: Integration Blueprints ─────────────

    async def _generate_blueprints(self, target: str, tools: list[dict]) -> list[dict]:
        """For each compatible tool, generate integration code blueprint."""
        blueprints = []
        for tool in tools:
            name = tool.get("name", "")
            desc = tool.get("description", "")
            url = tool.get("url", "")
            compat = tool.get("compatibility", {})

            prompt = f"""Generate a Python integration blueprint for ARIA to use "{name}":
URL: {url}
Description: {desc[:200]}
Install: {compat.get("install_cmd", "pip install ???")}

Create a minimal ARIA skill wrapper that:
1. Imports and initializes the tool
2. Exposes a simple API function
3. Handles errors gracefully
4. Works on Arch Linux / AMD GPU

Return JSON:
{{"skill_name": "...", "install_cmd": "...", "code_skeleton": "python code here", "test_command": "how to test it", "integration_notes": "any special considerations"}}"""

            result = await self.llm.ask_json(prompt, max_tokens=800)
            if result and isinstance(result, dict):
                result["source_name"] = name
                result["source_url"] = url
                result["target_capability"] = target
                blueprints.append(result)
            await asyncio.sleep(0.3)

        log.info(f"  [Blueprints] Generated {len(blueprints)} integration blueprints")
        return blueprints

    # ─── Final Synthesis ─────────────────────────────

    async def _synthesize(self, target: str, analysis: dict) -> str:
        """LLM synthesizes all findings into a final comprehensive report."""
        scored_items = analysis.get("scored_items", [])[:10]
        xrefs = analysis.get("cross_references", [])[:10]
        blueprints = analysis.get("integration_blueprints", [])[:3]
        top_tools = analysis.get("top_tools", [])[:5]

        items_summary = "\n".join(
            [
                f"- [{i.get('source_type', '')}] {i['name']} (score:{i.get('score', 0)}): {i.get('description', '')[:60]}"
                for i in scored_items
            ]
        )
        xref_summary = "\n".join(
            [
                f"- {x['tool']} (confirmed by {len(x['mentioned_in'])} sources: {', '.join(x['mentioned_in'][:3])})"
                for x in xrefs
            ]
        )
        compat_summary = "\n".join(
            [
                f"- {t['name']} — {t.get('compatibility', {}).get('reason', 'compatible')}"
                for t in top_tools
            ]
        )

        prompt = f"""Create a final research synthesis for "{target}":

TOP ITEMS FOUND (from {len(analysis.get("scored_items", []))} total):
{items_summary or "None"}

CROSS-VALIDATED (multiple sources agree):
{xref_summary or "None"}

COMPATIBLE WITH OUR SYSTEM (AMD/Arch/Wayland):
{compat_summary or "None"}

INTEGRATION BLUEPRINTS READY: {len(blueprints)}

Write a concise (300 words max) executive summary covering:
1. Best tool(s) to integrate immediately
2. Key findings from cross-referencing
3. Recommended integration order
4. Potential risks or limitations
5. What specific ARIA skill file should be created"""

        return await self.llm.ask(prompt, max_tokens=600)

    # ─── Utilities ───────────────────────────────────

    @staticmethod
    def _extract_name_from_url(url: str) -> str:
        """Extract a meaningful name from a URL."""
        # GitHub: extract repo name
        match = re.search(r"github\.com/([^/]+/[^/]+)", url)
        if match:
            return match.group(1)
        # PyPI: extract package name
        match = re.search(r"pypi\.org/project/([^/]+)", url)
        if match:
            return match.group(1)
        # Generic: use domain + path
        from urllib.parse import urlparse

        parsed = urlparse(url)
        path = parsed.path.strip("/")
        if path:
            return f"{parsed.netloc}/{path.split('/')[0]}"
        return parsed.netloc or url[:50]
