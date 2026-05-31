#!/usr/bin/env python3
"""
╔═══════════════════════════════════════════════════════════════╗
║  ARIA NEXUS — Intelligence Amplification Engine v2.1          ║
║                                                               ║
║  LLM-driven at EVERY step. Clones repos. Extracts patterns.  ║
║  Power-cut proof. GPU-pinned. Self-improving.                 ║
║  Running context memory — LLM knows what it found so far.    ║
║                                                               ║
║  Usage:                                                       ║
║    python3 engine.py                # Full sweep (~8-14 hrs)  ║
║    python3 engine.py --targets 5    # Medium (~3-5 hrs)       ║
║    python3 engine.py --targets 3    # Quick test (~1-2 hrs)   ║
║    python3 engine.py --resume       # Resume after power-cut  ║
╚═══════════════════════════════════════════════════════════════╝

Architecture note on LLM concurrency:
  Single GPU (RX 6600) = ONE LLM call at a time (serialized via asyncio.Lock).
  However, the PIPELINE itself is efficient:
    - HTTP scraping, git clones, file I/O → run in parallel (no GPU needed)
    - LLM calls → serialized (GPU bottleneck)
    - Network I/O overlaps with LLM processing via asyncio
  This is the optimal architecture for single-GPU systems.
"""

import asyncio
import json
import sys
import os
import re
import time
import logging
import argparse
import subprocess
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from skills.nexus.llm import NexusLLM, get_stats as get_llm_stats
from skills.nexus.checkpointer import Checkpointer
from skills.nexus.findings_cache import FindingsCache
from skills.nexus.dorking import DorkingEngine
from skills.nexus.github_miner import GitHubMiner
from skills.nexus.collector import MultiVectorCollector
from skills.nexus.analyzer import DeepAnalyzer
from skills.nexus.knowledge_graph import KnowledgeGraph
from skills.nexus.planner import StrategicPlanner
from skills.nexus.reflector import Reflector
from skills.nexus.repo_analyzer import RepoAnalyzer

log = logging.getLogger("Nexus")

# Ensure data dir exists before logging
DATA_DIR = Path.home() / "aria" / "nexus_data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(DATA_DIR / "nexus.log"),
    ],
)

ARIA_DIR = Path.home() / "aria"

# Time estimates per target (based on architecture analysis)
# Per target: ~20 dork queries + ~30 GitHub repos + ~5 deep repo clones
#             + ~50 web pages + cross-ref + blueprints
# ≈ 200-400 LLM calls/target × 0.5s/call = 100-200s LLM time
# + network I/O + clone time ≈ 25-40 min per target
MINUTES_PER_TARGET = 30  # conservative with deep repo analysis


class NexusEngine:
    """Main orchestrator — 6-phase intelligence amplification pipeline.

    Key design:
      - FindingsCache gives LLM accumulated memory across all targets
      - Every discovery is recorded + written to disk immediately
      - The LLM can reference what it found in target 1 when analyzing target 5
      - Intermediate .md files written per-target during research (not just at end)
    """

    def __init__(self, num_targets: int = 15, resume: bool = False):
        self.num_targets = num_targets
        self.resume = resume

        # Core components
        self.llm = NexusLLM()
        self.dorking = DorkingEngine(self.llm)
        self.github = GitHubMiner(self.llm, token=self._get_github_token())
        self.planner = StrategicPlanner(self.llm)
        self.analyzer = DeepAnalyzer(self.llm)
        self.repo_analyzer = RepoAnalyzer(self.llm)
        self.kg = KnowledgeGraph()
        self.reflector = Reflector(self.llm)

        # Run management
        self.run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        if resume:
            self.run_id = self._find_latest_run()
        self.checkpoint = Checkpointer(self.run_id)
        self.findings = FindingsCache(self.run_id)  # Running context memory

        # Runtime data
        self._collected = {}
        self._analyses = {}
        self._collected_dir = DATA_DIR / "collected" / self.run_id
        self._collected_dir.mkdir(parents=True, exist_ok=True)

        # On resume, reload any saved collected data
        if resume:
            self._reload_collected()

    def _get_github_token(self) -> str:
        """Try to get GitHub token from environment or identity."""
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token:
            try:
                import yaml

                identity = yaml.safe_load((ARIA_DIR / "identity.yaml").read_text())
                for gh in identity.get("github", []):
                    if gh.get("token"):
                        return gh["token"]
            except Exception:
                pass
        return token

    def _get_target_key(self, target: str) -> str:
        import re

        return re.sub(r"[^a-zA-Z0-9_]", "_", target.lower())[:60]

    def _save_collected(self, target: str, data: dict):
        """Persist collected data for a target to disk."""
        safe_name = self._get_target_key(target)
        path = self._collected_dir / f"{safe_name}.json"
        # Ensure it's stored under normalized key for seamless resume
        self._collected[safe_name] = data
        try:
            # Strip large content fields to save disk (keep URLs + scores)
            slim = {
                "target": target,
                "dork_results": data.get("dork_results", []),
                "github_repos": data.get("github_repos", []),
                "github_deep_analyses": data.get("github_deep_analyses", []),
                "dependency_gems": data.get("dependency_gems", []),
                "forum_insights": data.get("forum_insights", []),
                "awesome_tools": data.get("awesome_tools", []),
                "arxiv_papers": data.get("arxiv_papers", []),
                "package_discoveries": data.get("package_discoveries", []),
                "web_pages": [
                    {
                        "url": p.get("url", ""),
                        "content": p.get("content", "")[:3000],
                        "relevance_score": p.get("relevance_score", 0),
                        "source_query": p.get("source_query", ""),
                    }
                    for p in data.get("web_pages", [])
                ],
            }
            import json as _json

            tmp = str(path) + ".tmp"
            with open(tmp, "w") as f:
                _json.dump(slim, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, str(path))
            log.info(f"  [Engine] Saved collected data: {path.name}")
        except Exception as e:
            log.warning(f"  [Engine] Failed to save collected: {e}")

    def _reload_collected(self):
        """Reload all collected data from disk on resume."""
        import json as _json

        loaded = 0
        for path in self._collected_dir.glob("*.json"):
            try:
                with open(path) as f:
                    data = _json.load(f)
                # Map using the rigorous file stem logic to match our runtime lookups
                self._collected[path.stem] = data
                loaded += 1
            except Exception:
                pass
        if loaded:
            log.info(f"  [Engine] Reloaded collected data for {loaded} targets")

    def _find_latest_run(self) -> str:
        cp_dir = DATA_DIR / "checkpoints"
        if cp_dir.exists():
            runs = sorted([r for r in cp_dir.iterdir() if r.is_dir()], reverse=True)
            for r in runs:
                if (r / "state.json").exists():
                    log.info(f"[Engine] Resuming: {r.name}")
                    return r.name
        return datetime.now().strftime("%Y%m%d_%H%M%S")

    async def run(self):
        """Execute the full 6-phase pipeline."""
        start_time = time.time()
        self._print_banner()

        targets = []

        try:
            # ─── Pre-flight: Ensure LLM is GPU-loaded ────
            print("\n  🔧 Pre-flight checks...")
            loaded = await self.llm.ensure_loaded()
            if not loaded:
                print("  ❌ LLM failed to load! Check Ollama.")
                return
            await self.llm.start_keepalive()
            print("  ✅ LLM loaded on GPU, keepalive active\n")

            # Generate auto-resume service for power-cut recovery
            self.checkpoint.generate_autostart_service()
            self.findings.append_log(f"=== NEXUS RUN STARTED: {self.run_id} ===")

            # ═══ PHASE 1: Strategic Planning ═════════════
            if not self.checkpoint.phase_done("planning"):
                targets = await self._phase1_planning()
                self.checkpoint.set_data("targets", targets)
                self.checkpoint.mark_phase("planning")
                self.findings.append_log(
                    f"Phase 1: {len(targets)} research targets generated"
                )
            else:
                targets = self.checkpoint.get_data("targets", [])
                log.info(f"Phase 1 cached: {len(targets)} targets")

            if not targets:
                log.error("No research targets. Aborting.")
                return

            # ═══ PHASE 2: Multi-Vector Collection ════════
            print(f"\n{'=' * 60}")
            print("  PHASE 2: Multi-Vector Intelligence Collection")
            print(f"  Targets: {len(targets)}")
            print(f"{'=' * 60}")

            for i, target_info in enumerate(targets):
                target = target_info["name"]
                tkey = f"collected:{target}"

                if self.checkpoint.is_done(tkey):
                    log.info(f"  [{i + 1}/{len(targets)}] {target} (cached)")
                    continue

                print(f"\n  ┌─ [{i + 1}/{len(targets)}] {target}")
                print(f"  │  Priority: {target_info.get('priority', '?')}")
                print(f"  │  Focus: {target_info.get('search_focus', '')[:60]}")

                # Give the collector accumulated context so it knows what we already found
                existing_context = self.findings.get_context_for_llm(1000)

                collector = MultiVectorCollector(
                    self.llm, self.dorking, self.github, self.checkpoint
                )
                collected = await collector.collect_all(
                    target_info.get("search_focus", target)
                )
                self._collected[self._get_target_key(target)] = collected

                # Record all found repos/tools into findings cache
                for repo in collected.get("github_repos", []):
                    self.findings.record_tool(
                        name=repo.get("name", ""),
                        score=repo.get("score", 50),
                        source="github",
                        target=target,
                        description=repo.get("description", ""),
                    )
                for page in collected.get("web_pages", []):
                    tools = await self.llm.extract_tools(
                        page.get("content", "")[:500], target
                    )
                    for tool_name in tools:
                        self.findings.record_tool(
                            name=tool_name,
                            score=page.get("relevance_score", 50),
                            source="web",
                            target=target,
                        )

                # Save summary to checkpoint
                summary = {
                    "dork_count": len(collected.get("dork_results", [])),
                    "repo_count": len(collected.get("github_repos", [])),
                    "page_count": len(collected.get("web_pages", [])),
                }
                self.checkpoint.mark_done(tkey, summary)
                self.checkpoint.save()
                self.findings.save_all()

                # Persist collected data to disk for resume
                self._save_collected(target, collected)

                # Write intermediate findings file for this target
                self.findings.append_log(
                    f"Phase 2 [{i + 1}/{len(targets)}] {target}: "
                    f"{summary['repo_count']} repos, {summary['page_count']} pages"
                )

                print(f"  │  Results: {summary}")
                print(
                    f"  │  Total tools discovered so far: {self.findings.stats['tools_discovered']}"
                )
                print("  └─ Done\n")

            # ═══ PHASE 3: Deep Repo Analysis ═════════════
            print(f"\n{'=' * 60}")
            print("  PHASE 3: Deep Repo Analysis (Clone → Analyze → Extract)")
            print("  This is where we CLONE repos and extract reusable code")
            print(f"{'=' * 60}")

            for i, target_info in enumerate(targets):
                target = target_info["name"]
                akey = f"repo_analyzed:{target}"

                if self.checkpoint.is_done(akey):
                    log.info(f"  [{i + 1}/{len(targets)}] {target} repos (cached)")
                    continue

                tk = self._get_target_key(target)
                collected = self._collected.get(tk) or {}
                repos = collected.get("github_repos", [])

                # FALLBACK: If no repos from API, extract from dork/web crawl URLs
                if not repos:
                    extracted = self._extract_repos_from_urls(collected)
                    if extracted:
                        repos = extracted
                        log.info(
                            f"  [Phase3] Extracted {len(repos)} repos from web crawl URLs"
                        )

                print(
                    f"\n  Cloning & analyzing top repos for: {target} ({len(repos)} repos)"
                )
                repo_analyses = []
                for j, repo in enumerate(repos[:5]):
                    name = repo.get("name", "")
                    url = repo.get("url", "")
                    if not url:
                        url = f"https://github.com/{name}.git"
                    if not name:
                        continue

                    print(f"    [{j + 1}/{min(len(repos), 5)}] Cloning {name}...")
                    try:
                        ra = await self.repo_analyzer.analyze_repo(url, name, target)
                        repo_analyses.append(ra)

                        # Record patterns found
                        for pattern in ra.get("reusable_patterns", []):
                            if isinstance(pattern, dict):
                                self.findings.record_finding(
                                    f"Pattern in {name}: {pattern.get('name', '')} — "
                                    f"{pattern.get('how_aria_uses', '')[:80]}"
                                )

                        # Record integration assessment
                        integration = ra.get("integration_plan", {})
                        if isinstance(integration, dict):
                            verdict = integration.get("verdict", "unknown")
                            priority = integration.get("priority", 0)
                            self.findings.record_tool(
                                name=name,
                                score=priority * 10,
                                source="deep_analysis",
                                target=target,
                                description=f"Verdict: {verdict}",
                                extra={"verdict": verdict, "integration": integration},
                            )
                    except Exception as e:
                        log.warning(f"    [Phase3] Failed to analyze {name}: {e}")

                    self.checkpoint.save()

                self.checkpoint.mark_done(akey, {"repos_analyzed": len(repo_analyses)})
                self.checkpoint.save()
                self.findings.save_all()

                # Save to collected data
                tk = self._get_target_key(target)
                if tk in self._collected:
                    self._collected[tk]["repo_deep_analyses"] = repo_analyses

                # Write intermediate target findings
                self.findings.record_target_complete(
                    target,
                    f"Collected {len(repos)} repos, deep-analyzed {len(repo_analyses)}. "
                    f"Found {sum(len(r.get('reusable_patterns', [])) for r in repo_analyses)} patterns.",
                )
                self.findings.append_log(
                    f"Phase 3 [{i + 1}/{len(targets)}] {target}: "
                    f"{len(repo_analyses)} repos cloned & analyzed"
                )

            # ═══ PHASE 4: LLM Deep Analysis ═════════════
            print(f"\n{'=' * 60}")
            print("  PHASE 4: LLM Deep Analysis (Score → Reason → Cross-ref)")
            print(
                f"  LLM has context of {self.findings.stats['tools_discovered']} tools found so far"
            )
            print(f"{'=' * 60}")

            for i, target_info in enumerate(targets):
                target = target_info["name"]
                anlkey = f"analyzed:{target}"

                if self.checkpoint.is_done(anlkey):
                    log.info(f"  [{i + 1}/{len(targets)}] {target} (cached)")
                    continue

                tk = self._get_target_key(target)
                collected = self._collected.get(tk, {})
                if not collected:
                    continue

                # Give analyzer the accumulated findings context
                print(f"\n  Deep-analyzing: {target}")
                print(
                    f"  (LLM has context of {self.findings.stats['tools_discovered']} discoveries)"
                )

                analysis = await self.analyzer.analyze_all(target, collected)
                self._analyses[target] = analysis

                # Record top tools and synthesis into findings
                for tool in analysis.get("top_tools", []):
                    if isinstance(tool, dict):
                        self.findings.record_tool(
                            name=tool.get("name", ""),
                            score=tool.get("compatibility", {}).get("score", 70),
                            source="analyzed_compatible",
                            target=target,
                            description=tool.get("description", ""),
                        )

                synthesis = analysis.get("final_synthesis", "")
                if synthesis:
                    self.findings.record_finding(
                        f"[{target}] SYNTHESIS: {synthesis[:200]}"
                    )

                self.checkpoint.mark_done(
                    anlkey,
                    {
                        "top_tools": len(analysis.get("top_tools", [])),
                        "blueprints": len(analysis.get("integration_blueprints", [])),
                    },
                )
                self.checkpoint.save()
                self.findings.save_all()

                self.findings.append_log(
                    f"Phase 4 [{i + 1}/{len(targets)}] {target}: "
                    f"{len(analysis.get('top_tools', []))} compatible tools, "
                    f"{len(analysis.get('integration_blueprints', []))} blueprints"
                )

            # ═══ PHASE 5: Knowledge Graph ════════════════
            print(f"\n{'=' * 60}")
            print("  PHASE 5: Knowledge Graph Construction")
            print(f"{'=' * 60}")

            for target, analysis in self._analyses.items():
                self.kg.ingest_analysis(target, analysis)
            self.kg.save()
            print(f"  KG Stats: {json.dumps(self.kg.stats)}")
            self.findings.append_log(f"Phase 5: KG built — {json.dumps(self.kg.stats)}")

            # ═══ PHASE 6: Reports + Reflection ═══════════
            print(f"\n{'=' * 60}")
            print("  PHASE 6: Reports & Self-Reflection")
            print(f"{'=' * 60}")

            await self._generate_reports(targets)
            self.findings.save_all()

            run_duration = time.time() - start_time
            await self.reflector.reflect_on_run(
                [t["name"] for t in targets],
                self._collected,
                self._analyses,
                self.kg.stats,
                run_duration,
            )

            # ═══ COMPLETE ════════════════════════════════
            await self.llm.stop_keepalive()
            self.findings.append_log(
                f"=== NEXUS COMPLETE: {self.findings.stats} in "
                f"{int(run_duration // 3600)}h{int((run_duration % 3600) // 60)}m ==="
            )
            self.findings.save_all()
            self._print_completion(start_time, targets)
            self._notify_complete(start_time)

        except KeyboardInterrupt:
            print(
                "\n\n  ⚠ Interrupted! State saved. Resume: python3 engine.py --resume"
            )
            self.checkpoint.save()
            self.kg.save()
            self.findings.save_all()
        except Exception as e:
            log.error(f"Fatal error: {e}", exc_info=True)
            self.checkpoint.save()
            self.kg.save()
            self.findings.save_all()
            raise

    # ─── Phase 1 ─────────────────────────────────────

    async def _phase1_planning(self) -> list[dict]:
        print(f"\n{'=' * 60}")
        print("  PHASE 1: Strategic Planning (LLM audits ARIA)")
        print(f"{'=' * 60}")

        targets = await self.planner.create_research_plan(self.num_targets)

        print(f"\n  📋 Research Plan ({len(targets)} targets):")
        for i, t in enumerate(targets):
            print(f"    {i + 1:2d}. [P{t.get('priority', '?'):>2}] {t['name']}")
            print(f"        └─ {t.get('description', '')[:70]}")
        print()
        return targets

    def _extract_repos_from_urls(self, collected: dict) -> list[dict]:
        """Fallback to find github repos in crawled URLs when the API fails."""
        repos = {}
        for p in collected.get("web_pages", []):
            url = p.get("url", "")
            match = re.search(r"github\.com/([^/]+/[^/]+)", url)
            if match:
                name = match.group(1).split("#")[0].split("?")[0].rstrip("/")
                if name not in repos:
                    repos[name] = {
                        "name": name,
                        "url": f"https://github.com/{name}",
                        "score": p.get("relevance_score", 50),
                    }

        for p in collected.get("awesome_tools", []):
            url = p.get("url", "")
            match = re.search(r"github\.com/([^/]+/[^/]+)", url)
            if match:
                name = match.group(1).split("#")[0].split("?")[0].rstrip("/")
                if name not in repos:
                    repos[name] = {
                        "name": name,
                        "url": f"https://github.com/{name}",
                        "score": 60,
                    }

        for d in collected.get("dork_results", []):
            url = d.get("url", "")
            match = re.search(r"github\.com/([^/]+/[^/]+)", url)
            if match:
                name = match.group(1).split("#")[0].split("?")[0].rstrip("/")
                if name not in repos:
                    repos[name] = {
                        "name": name,
                        "url": f"https://github.com/{name}",
                        "score": 50,
                    }

        sorted_repos = sorted(repos.values(), key=lambda x: x["score"], reverse=True)
        return sorted_repos[:15]

    # ─── Reports ─────────────────────────────────────

    async def _generate_reports(self, targets: list[dict]):
        """Write detailed markdown reports with ALL findings."""
        report_dir = DATA_DIR / "reports" / self.run_id
        report_dir.mkdir(parents=True, exist_ok=True)

        # Per-target reports
        for t in targets:
            target = t["name"]
            tk = self._get_target_key(target)
            analysis = self._analyses.get(target, {})
            collected = self._collected.get(tk, {})
            if not analysis:
                continue

            report = f"# NEXUS Deep Research: {target}\n\n"
            report += f"**Priority:** {t.get('priority', '?')} | "
            report += f"**Date:** {datetime.now().isoformat()}\n\n"

            # Top repos with scores
            report += "## Top Repositories (Scored by LLM)\n\n"
            for r in analysis.get("scored_repos", [])[:10]:
                report += f"- **{r.get('name', '')}** ★{r.get('stars', 0)} "
                report += f"(Relevance: {r.get('score', 0)}/100)\n"
                report += f"  {r.get('description', '')[:100]}\n\n"

            # Cross-validated
            report += "## Cross-Validated Tools (confirmed by 2+ sources)\n\n"
            for x in analysis.get("cross_references", [])[:10]:
                report += f"- **{x['tool']}** — {len(x['mentioned_in'])} sources: "
                report += f"{', '.join(x['mentioned_in'][:3])}\n"

            # Deep repo analyses — THE KEY PART
            report += "\n## Deep Repo Analyses (Cloned & Code-Analyzed)\n\n"
            for ra in collected.get("repo_deep_analyses", []):
                if ra.get("llm_analysis"):
                    report += f"### {ra.get('repo_name', '')}\n"
                    report += f"**Structure:** {ra.get('structure', {}).get('python_files', '?')} "
                    report += f"Python files, {ra.get('structure', {}).get('total_py_lines', '?')} lines\n\n"
                    report += f"**LLM Analysis:**\n{ra['llm_analysis'][:800]}\n\n"

                    # Reusable patterns — what ARIA can actually USE
                    patterns = ra.get("reusable_patterns", [])
                    if patterns:
                        report += "**Reusable Patterns for ARIA:**\n\n"
                        for p in patterns[:5]:
                            if isinstance(p, dict):
                                report += f"#### Pattern: {p.get('name', '')} ({p.get('difficulty', '?')})\n"
                                report += f"- **What:** {p.get('what', '')}\n"
                                report += (
                                    f"- **ARIA Use:** {p.get('how_aria_uses', '')}\n"
                                )
                                if p.get("code_snippet"):
                                    report += (
                                        f"```python\n{p['code_snippet'][:300]}\n```\n"
                                    )
                                report += "\n"

                    # Integration verdict
                    integration = ra.get("integration_plan", {})
                    if isinstance(integration, dict) and integration.get("verdict"):
                        report += (
                            f"**Integration Verdict:** `{integration['verdict']}`\n"
                        )
                        report += f"- Reason: {integration.get('reason', '')}\n"
                        report += (
                            f"- Effort: {integration.get('effort_hours', '?')} hours\n"
                        )
                        report += f"- Risk: {integration.get('risk', '?')}\n"
                        report += f"- Priority: {integration.get('priority', '?')}/10\n"
                        actions = integration.get("specific_actions", [])
                        if actions:
                            report += (
                                f"- Actions: {'; '.join(str(a) for a in actions[:5])}\n"
                            )
                        report += "\n"

            # Integration blueprints
            report += "## Integration Blueprints (Ready to implement)\n\n"
            for bp in analysis.get("integration_blueprints", []):
                report += f"### {bp.get('skill_name', '?')}\n"
                report += f"- Install: `{bp.get('install_cmd', '?')}`\n"
                report += f"- Test: `{bp.get('test_command', '?')}`\n"
                if bp.get("code_skeleton"):
                    report += f"```python\n{bp['code_skeleton'][:500]}\n```\n"
                report += "\n"

            # Multi-hop discoveries
            hops = analysis.get("multi_hop_discoveries", [])
            if hops:
                report += "## Multi-Hop Discoveries\n\n"
                for h in hops[:10]:
                    report += f"- From **{h.get('source_tool', '')}**: {h.get('question', '')}\n"
                    report += f"  → Search: `{h.get('search_query', '')}`\n"

            # Executive summary
            report += "\n## Executive Summary\n\n"
            report += analysis.get("final_synthesis", "") + "\n"

            safe_name = "".join([c if c.isalnum() else "_" for c in target.lower()])
            safe_name = re.sub(r"_+", "_", safe_name).strip("_")[:40]
            fname = safe_name + ".md"
            (report_dir / fname).write_text(report)

        # ─── Master Report ───────────────────────────
        master = f"# NEXUS Master Report — {self.run_id}\n\n"
        master += f"**Generated:** {datetime.now().isoformat()}\n\n"
        master += f"**Targets:** {len(targets)} | "
        master += f"**Tools Discovered:** {self.findings.stats['tools_discovered']} | "
        master += f"**High-Score (>70):** {self.findings.stats['high_score_tools']} | "
        master += f"**LLM Calls:** {get_llm_stats()['calls']}\n\n"
        master += f"**KG:** {json.dumps(self.kg.stats)}\n\n"

        master += "## Targets Summary\n\n"
        master += "| # | Target | Priority | Top Tool | Score | Patterns | Verdict |\n"
        master += "|---|--------|----------|----------|-------|----------|--------|\n"
        for i, t in enumerate(targets):
            target = t["name"]
            tk = self._get_target_key(target)
            a = self._analyses.get(target, {})
            top = a.get("scored_repos", [{}])[0] if a.get("scored_repos") else {}
            deep = self._collected.get(tk, {}).get("repo_deep_analyses", [])
            patterns = sum(len(ra.get("reusable_patterns", [])) for ra in deep)
            verdicts = [
                ra.get("integration_plan", {}).get("verdict", "")
                for ra in deep
                if isinstance(ra.get("integration_plan"), dict)
            ]
            verdict_str = verdicts[0] if verdicts else "-"
            master += f"| {i + 1} | {target} | {t.get('priority', '?')} | "
            master += f"{top.get('name', 'N/A')[:25]} | {top.get('score', '-')} | "
            master += f"{patterns} | {verdict_str} |\n"

        master += "\n## Findings Cache Stats\n\n"
        master += f"```json\n{json.dumps(self.findings.stats, indent=2)}\n```\n"

        master += "\n## Files Generated\n\n"
        master += f"- Reports: `{report_dir}`\n"
        master += f"- Findings: `{DATA_DIR / 'findings' / self.run_id}`\n"
        master += f"- Analysis Cache: `{DATA_DIR / 'analysis_cache'}`\n"
        master += f"- Knowledge Graph: `{DATA_DIR / 'knowledge_graph.json'}`\n"
        master += f"- Checkpoint: `{DATA_DIR / 'checkpoints' / self.run_id}`\n"

        (report_dir / "MASTER_REPORT.md").write_text(master)
        log.info(f"Reports saved: {report_dir}")

    # ─── Output ──────────────────────────────────────

    def _print_completion(self, start: float, targets: list):
        duration = time.time() - start
        h = int(duration // 3600)
        m = int((duration % 3600) // 60)
        llm = get_llm_stats()
        fs = self.findings.stats

        total_patterns = 0
        for t in targets:
            tk = self._get_target_key(t["name"])
            for ra in self._collected.get(tk, {}).get("repo_deep_analyses", []):
                total_patterns += len(ra.get("reusable_patterns", []))

        print(f"\n{'=' * 60}")
        print("  🎉 NEXUS RESEARCH COMPLETE!")
        print(f"{'=' * 60}")
        print(f"  ⏱  Duration:       {h}h {m}m")
        print(f"  🎯 Targets:        {len(targets)}")
        print(f"  🧠 LLM Calls:      {llm['calls']} ({llm['avg_seconds']}s avg)")
        print(
            f"  🔍 Tools Found:    {fs['tools_discovered']} ({fs['high_score_tools']} high-score)"
        )
        print(f"  📊 KG Entities:    {self.kg.stats['entities']}")
        print(f"  🔗 KG Relations:   {self.kg.stats['relationships']}")
        print(f"  🧬 Patterns:       {total_patterns} reusable code patterns")
        print(f"  📁 Reports:        {DATA_DIR / 'reports' / self.run_id}")
        print(f"  📝 Findings Log:   {DATA_DIR / 'findings' / self.run_id}")
        print(f"  💾 Checkpoint:     {self.checkpoint.items_done} items saved")
        print(f"{'=' * 60}\n")
        print("  Next: Feed reports to Antigravity for ARIA integration.\n")

    def _notify_complete(self, start: float):
        duration = time.time() - start
        h = int(duration // 3600)
        m = int((duration % 3600) // 60)
        fs = self.findings.stats
        title = "🧠 NEXUS Complete!"
        body = (
            f"{h}h{m}m | {fs['tools_discovered']} tools | "
            f"{fs['high_score_tools']} high-score | "
            f"{get_llm_stats()['calls']} LLM calls"
        )

        try:
            subprocess.run(
                ["notify-send", "-u", "critical", "-t", "0", title, body],
                timeout=5,
                capture_output=True,
            )
        except Exception:
            pass

        try:
            subprocess.run(
                [
                    "espeak",
                    "-s",
                    "140",
                    f"Nexus research complete. Found {fs['tools_discovered']} tools "
                    f"in {h} hours {m} minutes.",
                ],
                timeout=10,
                capture_output=True,
            )
        except Exception:
            pass

    def _print_banner(self):
        est_min = self.num_targets * MINUTES_PER_TARGET
        est_h = est_min // 60
        est_m = est_min % 60

        print(r"""
╔═══════════════════════════════════════════════════════════════╗
║                                                               ║
║     ███╗   ██╗███████╗██╗  ██╗██╗   ██╗███████╗             ║
║     ████╗  ██║██╔════╝╚██╗██╔╝██║   ██║██╔════╝             ║
║     ██╔██╗ ██║█████╗   ╚███╔╝ ██║   ██║███████╗             ║
║     ██║╚██╗██║██╔══╝   ██╔██╗ ██║   ██║╚════██║             ║
║     ██║ ╚████║███████╗██╔╝ ██╗╚██████╔╝███████║             ║
║     ╚═╝  ╚═══╝╚══════╝╚═╝  ╚═╝ ╚═════╝ ╚══════╝             ║
║                                                               ║
║     ARIA Intelligence Amplification Engine v2.1               ║
║     Brain: Qwen 3.5 4B (GPU, think=off, ctx=4096)           ║
║     6 Phases | 7 Vectors | Deep Repo Cloning                 ║
║     Running Context Memory | Power-cut proof                  ║
║                                                               ║
╚═══════════════════════════════════════════════════════════════╝
""")
        if self.resume:
            print(f"  📂 RESUMING: {self.checkpoint.resume_info}")
            print(f"     Findings: {self.findings.stats}")
        print(f"  🎯 Targets:     {self.num_targets}")
        print(f"  ⏱  Est. Time:   ~{est_h}h {est_m}m ({MINUTES_PER_TARGET} min/target)")
        print(f"  💾 Data Dir:    {DATA_DIR}")
        print(f"  🆔 Run ID:      {self.run_id}")
        print(f"  📝 Log:         {DATA_DIR / 'nexus.log'}")
        print()
        print("  ⚡ Power-cut safe: checkpoints every 10 items + fsync")
        print("  🔄 Resume: python3 engine.py --resume")
        print("  🧠 LLM: Serialized (1 GPU) | Network I/O: Parallel")
        print()


async def main():
    parser = argparse.ArgumentParser(
        description="ARIA NEXUS — Intelligence Amplification Engine"
    )
    parser.add_argument(
        "--targets",
        type=int,
        default=15,
        help="Number of capability targets (default 15, ~8-10 hrs)",
    )
    parser.add_argument(
        "--resume", action="store_true", help="Resume from last checkpoint"
    )
    args = parser.parse_args()

    engine = NexusEngine(num_targets=args.targets, resume=args.resume)
    await engine.run()


if __name__ == "__main__":
    asyncio.run(main())
