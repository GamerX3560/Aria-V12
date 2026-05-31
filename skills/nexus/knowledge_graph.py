"""
Nexus Knowledge Graph — Structured entity-relationship store.

Not flat text dumps — a graph of tools, techniques, relationships,
and evidence that grows richer with each research run.
"""

import json
import logging
from pathlib import Path
from datetime import datetime

log = logging.getLogger("Nexus.KnowledgeGraph")

DATA_DIR = Path.home() / "aria" / "nexus_data"


class KnowledgeGraph:
    """Persistent knowledge graph with entity-relationship storage."""

    def __init__(self):
        self.path = DATA_DIR / "knowledge_graph.json"
        self.graph = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except Exception:
                pass
        return {
            "entities": {},
            "relationships": [],
            "capability_map": {},
            "research_runs": [],
            "meta": {"created": datetime.now().isoformat(), "version": 1},
        }

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.graph, indent=2, default=str))
        log.info(
            f"  [KG] Saved: {len(self.graph['entities'])} entities, "
            f"{len(self.graph['relationships'])} relationships"
        )

    # ─── Entity Management ───────────────────────────

    def add_entity(self, name: str, entity_type: str, data: dict):
        """Add or update an entity."""
        key = name.lower().replace("/", "_")
        existing = self.graph["entities"].get(key, {})
        self.graph["entities"][key] = {
            **existing,
            "name": name,
            "type": entity_type,
            "updated": datetime.now().isoformat(),
            **data,
        }

    def get_entity(self, name: str) -> dict:
        key = name.lower().replace("/", "_")
        return self.graph["entities"].get(key, {})

    def find_entities(self, entity_type: str = None, min_score: int = 0) -> list[dict]:
        """Query entities by type and minimum score."""
        results = []
        for key, entity in self.graph["entities"].items():
            if entity_type and entity.get("type") != entity_type:
                continue
            if entity.get("relevance_score", 0) < min_score:
                continue
            results.append(entity)
        return sorted(results, key=lambda x: x.get("relevance_score", 0), reverse=True)

    # ─── Relationships ───────────────────────────────

    def add_relationship(
        self, source: str, relation: str, target: str, evidence: str = ""
    ):
        """Add a relationship between entities."""
        rel = {
            "source": source.lower(),
            "relation": relation,
            "target": target.lower(),
            "evidence": evidence,
            "added": datetime.now().isoformat(),
        }
        # Avoid exact duplicates
        for existing in self.graph["relationships"]:
            if (
                existing["source"] == rel["source"]
                and existing["relation"] == rel["relation"]
                and existing["target"] == rel["target"]
            ):
                return
        self.graph["relationships"].append(rel)

    def get_relationships(self, entity: str) -> list[dict]:
        """Get all relationships involving an entity."""
        key = entity.lower()
        return [
            r
            for r in self.graph["relationships"]
            if r["source"] == key or r["target"] == key
        ]

    def find_alternatives(self, tool: str) -> list[str]:
        """Find tools that are alternatives to the given one."""
        rels = self.get_relationships(tool)
        alts = []
        for r in rels:
            if r["relation"] in ("alternative_to", "replaces", "replaced_by"):
                other = r["target"] if r["source"] == tool.lower() else r["source"]
                alts.append(other)
        return alts

    # ─── Capability Mapping ──────────────────────────

    def map_capability(self, capability: str, tools: list[dict]):
        """Map a capability to its best tools."""
        self.graph["capability_map"][capability] = {
            "tools": [
                {"name": t.get("name", ""), "score": t.get("score", 0)}
                for t in tools[:5]
            ],
            "updated": datetime.now().isoformat(),
        }

    def get_capabilities(self) -> dict:
        return self.graph.get("capability_map", {})

    # ─── Research Run Tracking ───────────────────────

    def record_run(self, run_data: dict):
        """Record metadata about a research run."""
        self.graph["research_runs"].append(
            {
                **run_data,
                "timestamp": datetime.now().isoformat(),
            }
        )

    # ─── Ingestion from Analysis ─────────────────────

    def ingest_analysis(self, target: str, analysis: dict):
        """Ingest all findings from a deep analysis into the graph."""
        # Add top repos as entities
        for repo in analysis.get("scored_repos", [])[:20]:
            self.add_entity(
                repo.get("name", ""),
                "tool",
                {
                    "repo_url": repo.get("url", ""),
                    "stars": repo.get("stars", 0),
                    "language": repo.get("language", "?"),
                    "description": repo.get("description", ""),
                    "relevance_score": repo.get("score", 0),
                    "capability": target,
                },
            )

        # Add cross-references as relationships
        for xref in analysis.get("cross_references", []):
            tool = xref.get("tool", "")
            for source in xref.get("mentioned_in", []):
                self.add_relationship(
                    tool,
                    "confirmed_by",
                    source,
                    f"Cross-validated in {len(xref['mentioned_in'])} sources",
                )

        # Add dependency gems
        for gem in analysis.get("multi_hop_discoveries", []):
            source = gem.get("source_tool", "")
            if source:
                self.add_relationship(
                    source,
                    "leads_to",
                    gem.get("search_query", ""),
                    gem.get("question", ""),
                )

        # Map capability
        top_tools = analysis.get("top_tools", [])
        if top_tools:
            self.map_capability(target, top_tools)

        # Add blueprints
        for bp in analysis.get("integration_blueprints", []):
            name = bp.get("source_repo", "")
            if name:
                entity = self.get_entity(name)
                entity["blueprint"] = bp
                self.add_entity(name, "tool", entity)

    # ─── Statistics ──────────────────────────────────

    @property
    def stats(self) -> dict:
        return {
            "entities": len(self.graph["entities"]),
            "relationships": len(self.graph["relationships"]),
            "capabilities_mapped": len(self.graph.get("capability_map", {})),
            "research_runs": len(self.graph.get("research_runs", [])),
        }
