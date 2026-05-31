"""
Nexus Reflector — Self-improvement through post-run analysis.

After each research run, the LLM reviews:
  - Which search queries found the best results?
  - Which collection vectors were most productive?
  - What patterns of high-scoring content exist?
  - What should be done differently next time?

This creates a persistent learning loop — the engine gets better over time.
"""

import json
import logging
from pathlib import Path
from datetime import datetime

log = logging.getLogger("Nexus.Reflector")

DATA_DIR = Path.home() / "aria" / "nexus_data" / "research_memory"


class Reflector:
    """Post-run self-analysis and strategy improvement."""

    def __init__(self, llm):
        self.llm = llm
        self.memory_file = DATA_DIR / "reflection_memory.json"
        self.memory = self._load()

    def _load(self) -> dict:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if self.memory_file.exists():
            try:
                return json.loads(self.memory_file.read_text())
            except Exception:
                pass
        return {
            "query_effectiveness": {},
            "source_quality": {},
            "false_positives": [],
            "best_strategies": [],
            "run_history": [],
        }

    def save(self):
        self.memory_file.write_text(json.dumps(self.memory, indent=2, default=str))

    async def reflect_on_run(
        self,
        targets_researched: list[str],
        collected_data: dict,
        analysis_results: dict,
        knowledge_graph_stats: dict,
        run_duration: float,
    ) -> dict:
        """Analyze a completed run and extract lessons."""
        log.info("[Reflector] Analyzing run for self-improvement...")

        # Gather metrics
        total_urls = sum(
            len(collected_data.get(t, {}).get("dork_results", []))
            for t in targets_researched
            if isinstance(collected_data.get(t), dict)
        )
        high_relevance = 0
        low_relevance = 0

        for target in targets_researched:
            tdata = collected_data.get(target, {})
            if isinstance(tdata, dict):
                for page in tdata.get("web_pages", []):
                    score = page.get("relevance_score", 0)
                    if score > 70:
                        high_relevance += 1
                    elif score < 30:
                        low_relevance += 1

        metrics = {
            "targets_researched": len(targets_researched),
            "total_urls_found": total_urls,
            "high_relevance_pages": high_relevance,
            "low_relevance_pages": low_relevance,
            "hit_rate": round(
                high_relevance / max(high_relevance + low_relevance, 1) * 100, 1
            ),
            "duration_minutes": round(run_duration / 60, 1),
            "kg_stats": knowledge_graph_stats,
        }

        # LLM reflection
        prompt = f"""You are reviewing the performance of an AI research engine.

RUN METRICS:
{json.dumps(metrics, indent=2)}

TARGETS RESEARCHED: {targets_researched}

Based on these metrics:
1. What went well? (high hit rate areas)
2. What could be improved? (low relevance patterns)
3. What search strategies should be added or modified?
4. What sources were most/least productive?
5. Specific recommendations for next run

Return JSON:
{{
  "assessment": "one paragraph overall assessment",
  "strengths": ["strength1", "strength2"],
  "weaknesses": ["weakness1", "weakness2"],
  "strategy_changes": ["change1", "change2"],
  "new_query_patterns": ["pattern1", "pattern2"],
  "skip_next_time": ["thing to skip"],
  "overall_score": 75
}}"""

        reflection = await self.llm.ask_json(prompt, max_tokens=800)
        if not reflection:
            reflection = {"assessment": "Reflection failed", "overall_score": 50}

        # Store in memory
        run_record = {
            "timestamp": datetime.now().isoformat(),
            "metrics": metrics,
            "reflection": reflection,
        }
        self.memory["run_history"].append(run_record)

        # Update effectiveness tracking
        if isinstance(reflection, dict):
            for pattern in reflection.get("new_query_patterns", []):
                self.memory["best_strategies"].append(
                    {
                        "pattern": pattern,
                        "discovered": datetime.now().isoformat(),
                    }
                )
            for skip in reflection.get("skip_next_time", []):
                if skip not in self.memory["false_positives"]:
                    self.memory["false_positives"].append(skip)

        self.save()
        log.info(f"[Reflector] Score: {reflection.get('overall_score', '?')}/100")
        log.info(f"[Reflector] Hit rate: {metrics['hit_rate']}%")
        return run_record

    def get_learned_strategies(self) -> list[str]:
        """Return strategies learned from past runs."""
        return [s.get("pattern", "") for s in self.memory.get("best_strategies", [])]

    def get_skip_patterns(self) -> list[str]:
        """Return patterns to skip (known false positives)."""
        return self.memory.get("false_positives", [])

    @property
    def run_count(self) -> int:
        return len(self.memory.get("run_history", []))
