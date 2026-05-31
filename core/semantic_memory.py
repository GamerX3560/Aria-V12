"""
ARIA — Semantic Memory Engine (Vector Search)
═══════════════════════════════════════════════════════
Persistent long-term memory using ChromaDB.
Replaces the flat memory.json with real semantic similarity search.

Usage:
    from core.semantic_memory import semantic_mem

    semantic_mem.remember("user prefers dark mode", category="preferences")
    results = semantic_mem.recall("what does user like?", top_k=5)
    semantic_mem.log_episode("Ran git push for aria repo", outcome="success")
    context = semantic_mem.get_context_for_prompt("fix python bug")
"""

import json
import time
import logging
import threading
from pathlib import Path
from typing import Optional, List, Dict
from datetime import datetime

log = logging.getLogger("ARIA.semantic_memory")

ARIA_DIR = Path.home() / "aria"
MEMORY_DIR = ARIA_DIR / "memory"
CHROMA_DIR = MEMORY_DIR / "chroma_db"
EPISODES_FILE = MEMORY_DIR / "episodes.json"
FACTS_FILE = MEMORY_DIR / "facts_v2.json"


class SemanticMemory:
    """
    Vector-backed semantic memory for ARIA.
    ChromaDB for similarity search + JSON for structured facts.
    """

    def __init__(self):
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        CHROMA_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._collection = None
        self._ready = False
        # Try quick sync init (usually <1s); fall back to background thread
        t = threading.Thread(target=self._init_chroma, daemon=True, name="chroma-init")
        t.start()
        t.join(timeout=3.0)  # Wait up to 3s for init at startup

    def _init_chroma(self):
        try:
            import chromadb
            from chromadb.utils import embedding_functions

            client = chromadb.PersistentClient(path=str(CHROMA_DIR))
            try:
                ef = embedding_functions.SentenceTransformerEmbeddingFunction(
                    model_name="all-MiniLM-L6-v2"
                )
            except Exception:
                ef = embedding_functions.DefaultEmbeddingFunction()

            self._collection = client.get_or_create_collection(
                name="aria_long_term",
                embedding_function=ef,
                metadata={"hnsw:space": "cosine"},
            )
            self._ready = True
            log.info(f"✅ ChromaDB ready — {self._collection.count()} memories")
        except Exception as e:
            log.warning(f"ChromaDB unavailable: {e}")

    # ─── Public API ──────────────────────────────────────────────────────────

    def remember(
        self, content: str, category: str = "general", metadata: Optional[Dict] = None
    ) -> str:
        """Store a new memory. Returns memory ID."""
        import hashlib

        mem_id = hashlib.md5(f"{content}{time.time()}".encode()).hexdigest()[:12]
        ts = time.time()
        date_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")

        if self._ready and self._collection:
            try:
                meta = {"category": category, "timestamp": str(ts), "date": date_str}
                if metadata:
                    meta.update({k: str(v) for k, v in metadata.items()})
                self._collection.add(
                    ids=[mem_id], documents=[content], metadatas=[meta]
                )
            except Exception as e:
                log.debug(f"ChromaDB store error: {e}")

        # JSON backup
        with self._lock:
            facts = self._load_json(FACTS_FILE, {})
            facts[mem_id] = {
                "content": content,
                "category": category,
                "timestamp": ts,
                "date": date_str,
                "metadata": metadata or {},
            }
            if len(facts) > 3000:
                oldest = sorted(facts, key=lambda k: facts[k]["timestamp"])[:500]
                for k in oldest:
                    del facts[k]
            self._save_json(FACTS_FILE, facts)
        return mem_id

    def recall(
        self, query: str, top_k: int = 5, category: Optional[str] = None
    ) -> List[Dict]:
        """Semantic similarity search. Returns ranked list of memories."""
        if self._ready and self._collection and self._collection.count() > 0:
            try:
                where = {"category": category} if category else None
                n = min(top_k, self._collection.count())
                res = self._collection.query(
                    query_texts=[query], n_results=n, where=where
                )
                out = []
                for doc, meta, dist, mid in zip(
                    res["documents"][0],
                    res["metadatas"][0],
                    res["distances"][0],
                    res["ids"][0],
                ):
                    out.append(
                        {
                            "id": mid,
                            "content": doc,
                            "category": meta.get("category", "general"),
                            "score": round(1 - dist, 3),
                            "date": meta.get("date", ""),
                        }
                    )
                return out
            except Exception as e:
                log.debug(f"ChromaDB recall error: {e}")

        # Keyword fallback
        facts = self._load_json(FACTS_FILE, {})
        q = query.lower()
        results = [
            {
                "id": mid,
                "content": f["content"],
                "category": f.get("category", ""),
                "score": 0.5,
                "date": f.get("date", ""),
            }
            for mid, f in facts.items()
            if q in f.get("content", "").lower()
            and (not category or f.get("category") == category)
        ]
        return results[:top_k]

    def get_context_for_prompt(self, query: str, top_k: int = 4) -> str:
        """Format top memories as a context block for LLM injection."""
        results = self.recall(query, top_k=top_k)
        if not results:
            return ""
        lines = ["[Relevant memories]"]
        for r in results:
            lines.append(f"• [{r['category']}] {r['content'][:150]} ({r['date']})")
        return "\n".join(lines)

    def log_episode(
        self, action: str, outcome: str = "", tool: str = "", tier: str = "auto"
    ):
        """Log what ARIA did and what happened — builds experiential memory."""
        text = f"Action: {action}"
        if outcome:
            text += f" | Result: {outcome}"
        if tool:
            text += f" | Tool: {tool}"
        self.remember(
            text,
            category="episodes",
            metadata={"tool": tool, "tier": tier, "outcome": outcome},
        )

        with self._lock:
            eps = self._load_json(EPISODES_FILE, [])
            eps.append(
                {
                    "action": action,
                    "outcome": outcome,
                    "tool": tool,
                    "tier": tier,
                    "ts": datetime.now().isoformat(),
                }
            )
            self._save_json(EPISODES_FILE, eps[-1000:])

    def get_recent_episodes(self, n: int = 10) -> List[Dict]:
        return self._load_json(EPISODES_FILE, [])[-n:]

    def bulk_remember(self, items: List[Dict]):
        """Bulk store memories efficiently. Each item: {content, category, metadata}"""
        for item in items:
            self.remember(
                item.get("content", ""),
                category=item.get("category", "general"),
                metadata=item.get("metadata"),
            )

    def stats(self) -> Dict:
        return {
            "chroma_ready": self._ready,
            "chroma_count": self._collection.count()
            if self._ready and self._collection
            else 0,
            "json_facts": len(self._load_json(FACTS_FILE, {})),
            "episodes": len(self._load_json(EPISODES_FILE, [])),
        }

    # ─── Helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _load_json(path: Path, default):
        try:
            return json.loads(path.read_text()) if path.exists() else default
        except Exception:
            return default

    @staticmethod
    def _save_json(path: Path, data):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        tmp.rename(path)

    def __repr__(self):
        s = self.stats()
        return (
            f"SemanticMemory(chroma={'✅' if s['chroma_ready'] else '❌'}, "
            f"memories={s['chroma_count']}, episodes={s['episodes']})"
        )


# ─── Singleton ───────────────────────────────────────────────────────────────
semantic_mem = SemanticMemory()
