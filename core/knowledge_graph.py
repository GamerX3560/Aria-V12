"""
ARIA v11 — Knowledge Graph
═══════════════════════════════════════════════════════
SQLite-based entity-relationship store for persistent knowledge.

Stores structured facts about the user, their world, and relationships:
  - Entities: people, devices, services, preferences, locations
  - Edges: relationships between entities (owns, uses, interested_in)
  - Temporal: facts have valid_from/valid_until for freshness

This replaces flat JSON memory with queryable, relationship-aware storage.
The LLM can extract entities from conversations and store them here.
Context assembly pulls relevant facts based on message entities.

Usage:
    from core.knowledge_graph import knowledge

    # Store facts
    knowledge.add_entity("Gmail", "service", {"email": "user@gmail.com"})
    knowledge.add_entity("Mangesh", "person", {"role": "owner"})
    knowledge.add_edge("Mangesh", "uses", "Gmail")

    # Query
    facts = knowledge.query_relevant("check my email")
    # Returns: [("Mangesh", "uses", "Gmail"), ("Gmail", {email: ...})]
"""

import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger("ARIA.knowledge")


@dataclass
class Entity:
    id: int
    name: str
    entity_type: str
    properties: Dict[str, Any]
    created_at: float
    updated_at: float


@dataclass
class Edge:
    id: int
    source: str
    target: str
    relation: str
    properties: Dict[str, Any]
    valid_from: float
    valid_until: Optional[float]


class KnowledgeGraph:
    """
    SQLite-backed knowledge graph for persistent entity storage.

    Designed for:
    - Fast entity lookup by name or type
    - Relationship traversal (who uses what, what depends on what)
    - Temporal validity (facts can expire)
    - Context assembly (pull relevant facts for LLM input)
    """

    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            db_path = str(Path.home() / "aria" / "memory" / "knowledge.db")
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._db_path = db_path
        self._init_db()
        log.info(f"📊 Knowledge Graph initialized ({db_path})")

    def _init_db(self):
        with self._conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS entities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    type TEXT NOT NULL,
                    properties TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(name, type)
                );

                CREATE TABLE IF NOT EXISTS edges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_name TEXT NOT NULL,
                    target_name TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    properties TEXT DEFAULT '{}',
                    valid_from REAL NOT NULL,
                    valid_until REAL,
                    UNIQUE(source_name, target_name, relation)
                );

                CREATE INDEX IF NOT EXISTS idx_entity_name ON entities(name);
                CREATE INDEX IF NOT EXISTS idx_entity_type ON entities(type);
                CREATE INDEX IF NOT EXISTS idx_edge_source ON edges(source_name);
                CREATE INDEX IF NOT EXISTS idx_edge_target ON edges(target_name);
                CREATE INDEX IF NOT EXISTS idx_edge_relation ON edges(relation);
            """)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    # ─── Entity Operations ───────────────────────────────────────────

    def add_entity(self, name: str, entity_type: str, properties: Dict = None) -> int:
        """Add or update an entity. Returns entity ID."""
        now = time.time()
        props = json.dumps(properties or {})
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO entities (name, type, properties, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name, type) DO UPDATE SET
                    properties = json_patch(properties, excluded.properties),
                    updated_at = excluded.updated_at
            """,
                (name, entity_type, props, now, now),
            )
            cursor = conn.execute(
                "SELECT id FROM entities WHERE name = ? AND type = ?",
                (name, entity_type),
            )
            return cursor.fetchone()[0]

    def get_entity(self, name: str) -> Optional[Entity]:
        """Get entity by name."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, name, type, properties, created_at, updated_at "
                "FROM entities WHERE name = ? COLLATE NOCASE",
                (name,),
            ).fetchone()
            if row:
                return Entity(
                    id=row[0],
                    name=row[1],
                    entity_type=row[2],
                    properties=json.loads(row[3]),
                    created_at=row[4],
                    updated_at=row[5],
                )
        return None

    def get_entities_by_type(self, entity_type: str) -> List[Entity]:
        """Get all entities of a given type."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, name, type, properties, created_at, updated_at "
                "FROM entities WHERE type = ? ORDER BY updated_at DESC",
                (entity_type,),
            ).fetchall()
            return [
                Entity(
                    id=r[0],
                    name=r[1],
                    entity_type=r[2],
                    properties=json.loads(r[3]),
                    created_at=r[4],
                    updated_at=r[5],
                )
                for r in rows
            ]

    def search_entities(self, query: str, limit: int = 10) -> List[Entity]:
        """Search entities by name (fuzzy)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, name, type, properties, created_at, updated_at "
                "FROM entities WHERE name LIKE ? COLLATE NOCASE "
                "ORDER BY updated_at DESC LIMIT ?",
                (f"%{query}%", limit),
            ).fetchall()
            return [
                Entity(
                    id=r[0],
                    name=r[1],
                    entity_type=r[2],
                    properties=json.loads(r[3]),
                    created_at=r[4],
                    updated_at=r[5],
                )
                for r in rows
            ]

    # ─── Edge Operations ─────────────────────────────────────────────

    def add_edge(
        self,
        source: str,
        relation: str,
        target: str,
        properties: Dict = None,
        valid_until: float = None,
    ):
        """Add or update a relationship between entities."""
        now = time.time()
        props = json.dumps(properties or {})
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO edges (source_name, target_name, relation, properties, valid_from, valid_until)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_name, target_name, relation) DO UPDATE SET
                    properties = excluded.properties,
                    valid_from = excluded.valid_from,
                    valid_until = excluded.valid_until
            """,
                (source, target, relation, props, now, valid_until),
            )

    def get_edges(self, entity_name: str, direction: str = "both") -> List[Edge]:
        """Get all relationships for an entity."""
        now = time.time()
        with self._conn() as conn:
            edges = []
            if direction in ("out", "both"):
                rows = conn.execute(
                    "SELECT id, source_name, target_name, relation, properties, valid_from, valid_until "
                    "FROM edges WHERE source_name = ? COLLATE NOCASE "
                    "AND (valid_until IS NULL OR valid_until > ?)",
                    (entity_name, now),
                ).fetchall()
                edges.extend(
                    [
                        Edge(
                            id=r[0],
                            source=r[1],
                            target=r[2],
                            relation=r[3],
                            properties=json.loads(r[4]),
                            valid_from=r[5],
                            valid_until=r[6],
                        )
                        for r in rows
                    ]
                )
            if direction in ("in", "both"):
                rows = conn.execute(
                    "SELECT id, source_name, target_name, relation, properties, valid_from, valid_until "
                    "FROM edges WHERE target_name = ? COLLATE NOCASE "
                    "AND (valid_until IS NULL OR valid_until > ?)",
                    (entity_name, now),
                ).fetchall()
                edges.extend(
                    [
                        Edge(
                            id=r[0],
                            source=r[1],
                            target=r[2],
                            relation=r[3],
                            properties=json.loads(r[4]),
                            valid_from=r[5],
                            valid_until=r[6],
                        )
                        for r in rows
                    ]
                )
            return edges

    # ─── Context Assembly ────────────────────────────────────────────

    def query_relevant(self, message: str, max_facts: int = 15) -> str:
        """
        Query relevant facts for LLM context assembly.

        Extracts likely entity names from the message,
        then pulls their properties and relationships.
        Returns a compact string for inclusion in LLM prompt.
        """
        words = set(message.lower().split())

        with self._conn() as conn:
            # Find entities whose names appear in the message
            all_entities = conn.execute(
                "SELECT DISTINCT name, type, properties FROM entities"
            ).fetchall()

            matched = []
            for name, etype, props in all_entities:
                name_words = set(name.lower().split())
                if name_words & words:
                    matched.append((name, etype, props))

            if not matched:
                return ""

            # Build context string
            lines = ["[KNOWN FACTS]"]
            now = time.time()

            for name, etype, props_json in matched[:max_facts]:
                props = json.loads(props_json) if props_json else {}
                props_str = (
                    ", ".join(f"{k}={v}" for k, v in props.items()) if props else ""
                )
                lines.append(
                    f"• {name} ({etype}){': ' + props_str if props_str else ''}"
                )

                # Get relationships
                edges = conn.execute(
                    "SELECT source_name, relation, target_name FROM edges "
                    "WHERE (source_name = ? OR target_name = ?) COLLATE NOCASE "
                    "AND (valid_until IS NULL OR valid_until > ?) "
                    "LIMIT 5",
                    (name, name, now),
                ).fetchall()

                for src, rel, tgt in edges:
                    lines.append(f"  → {src} --[{rel}]--> {tgt}")

            return "\n".join(lines)

    # ─── Bulk Operations ─────────────────────────────────────────────

    def ingest_identity(self, identity_path: str = None):
        """
        Seed the knowledge graph from identity.yaml.
        Called once at startup to populate initial user facts.
        """
        if identity_path is None:
            identity_path = str(Path.home() / "aria" / "identity.yaml")

        try:
            import yaml

            with open(identity_path, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except Exception as e:
            log.warning(f"Could not load identity: {e}")
            return

        # Extract user entity
        name = data.get("name", "User")
        self.add_entity(
            name,
            "person",
            {
                k: v
                for k, v in data.items()
                if isinstance(v, (str, int, float, bool)) and k != "name"
            },
        )

        # Extract nested entities (emails, accounts, etc.)
        for key, value in data.items():
            if isinstance(value, dict):
                entity_name = key.replace("_", " ").title()
                self.add_entity(entity_name, "service", value)
                self.add_edge(name, "has", entity_name)
            elif isinstance(value, list) and value:
                for item in value:
                    if isinstance(item, str):
                        self.add_entity(item, key.rstrip("s"), {})
                        self.add_edge(name, key.rstrip("s") + "_of", item)

        log.info(f"📊 Ingested identity for {name}")

    def get_stats(self) -> Dict[str, int]:
        """Get graph statistics."""
        with self._conn() as conn:
            entities = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
            edges = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
            types = conn.execute(
                "SELECT COUNT(DISTINCT type) FROM entities"
            ).fetchone()[0]
            return {"entities": entities, "edges": edges, "entity_types": types}


# ─── Singleton ───────────────────────────────────────────────────────────────

knowledge = KnowledgeGraph()
