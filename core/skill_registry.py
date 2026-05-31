"""
ARIA v12 — Skill Registry
══════════════════════════════════════════════════════════════════════
In-memory cache of every ``skills/<name>/SKILL.md`` on disk, keyed by
skill name. The brain queries this at intent time instead of globbing
the filesystem on every turn.

Vector search (Task 3) is layered in but stays optional — when Qdrant
or the embedding model isn't reachable, ``search()`` falls back to a
substring-and-tag match so the rest of the system keeps working.

Used by:
  - ``core/aria_brain.py``         (intent-time skill lookup)
  - ``core/skill_executor.py``      (resolves names → manifests)
  - ``bin/aria skills …``          (list / show / search CLI)
  - ``services/mcp_server.py``     (aria.skills.list / aria.skills.run)

Singletons:
  - ``get_registry()``  — process-wide ``SkillRegistry`` instance.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from core.skill_schema import (
    SkillManifest,
    SkillParseError,
    parse_skill_md,
)

log = logging.getLogger("ARIA.skill_registry")

# ────────────────────────────────────────────────────────────────────────
#  Filesystem layout
# ────────────────────────────────────────────────────────────────────────

_HOME = Path.home()
DEFAULT_SKILLS_DIR = _HOME / "aria" / "skills"
DEFAULT_CACHE_PATH = _HOME / "aria" / "memory" / "skill_registry_cache.json"
DEFAULT_EMBED_CACHE_PATH = _HOME / "aria" / "memory" / "skill_embeddings.json"
QDRANT_COLLECTION = "aria_skills"
EMBEDDING_MODEL = "nomic-embed-text"
EMBEDDING_DIM = 768


# ────────────────────────────────────────────────────────────────────────
#  Registry
# ────────────────────────────────────────────────────────────────────────


class SkillRegistry:
    """Walks ``skills/`` once, caches manifests, supports incremental reload.

    The registry is **lazy on Qdrant**: vector search is built on first
    ``search()`` call, and gracefully degrades to BM25-style substring
    + tag matching when the embedding stack isn't reachable.
    """

    def __init__(
        self,
        skills_dir: Path = DEFAULT_SKILLS_DIR,
        *,
        cache_path: Path = DEFAULT_CACHE_PATH,
        embed_cache_path: Path = DEFAULT_EMBED_CACHE_PATH,
        enable_vector: bool = True,
    ) -> None:
        self.skills_dir = Path(skills_dir).expanduser()
        self.cache_path = Path(cache_path).expanduser()
        self.embed_cache_path = Path(embed_cache_path).expanduser()
        self.enable_vector = enable_vector

        self._lock = threading.RLock()
        self._manifests: dict[str, SkillManifest] = {}
        self._mtimes: dict[str, float] = {}  # skill_name → SKILL.md mtime
        self._parse_errors: dict[str, str] = {}  # path → error message
        self._embeddings: dict[str, list[float]] = {}  # description_hash → vec
        self._embeddings_loaded = False
        self._qdrant = None  # lazy
        self._embedder_failed = False

    # ── public API ────────────────────────────────────────────────────

    def walk(self) -> int:
        """Full disk scan. Returns number of skills loaded."""

        with self._lock:
            self._manifests.clear()
            self._mtimes.clear()
            self._parse_errors.clear()
            count = 0
            if not self.skills_dir.exists():
                log.warning("skills dir %s does not exist", self.skills_dir)
                return 0

            for skill_md in self._iter_skill_md_files():
                manifest = self._load_one(skill_md)
                if manifest is not None:
                    count += 1

            self._save_cache()
            log.info(
                "registry walk complete: %d skills loaded, %d parse errors",
                count,
                len(self._parse_errors),
            )
        return count

    def reload(self, name: Optional[str] = None) -> int:
        """Incremental reload.

        If ``name`` is given, reload just that skill. Otherwise rescan
        the directory and pick up additions/removals/edits since the
        last walk.
        """

        with self._lock:
            if name is not None:
                manifest = self._manifests.get(name)
                target = (
                    manifest.skill_md_path
                    if manifest is not None
                    else self.skills_dir / name / "SKILL.md"
                )
                if not target.exists():
                    self._manifests.pop(name, None)
                    self._mtimes.pop(name, None)
                    return 0
                self._load_one(target)
                return 1

            seen: set[str] = set()
            count = 0
            for skill_md in self._iter_skill_md_files():
                # Skip unchanged files.
                folder_name = skill_md.parent.name
                seen.add(folder_name)
                mtime = skill_md.stat().st_mtime
                if self._mtimes.get(folder_name) == mtime:
                    # still valid; manifest already cached
                    if folder_name in self._manifests:
                        count += 1
                        continue
                manifest = self._load_one(skill_md)
                if manifest is not None:
                    count += 1

            # Drop manifests whose folder vanished.
            for stale in list(self._manifests):
                # ``folder_name`` is the on-disk directory; manifest.name
                # may differ (we use folder_name as the dict key by
                # default).  Compare by folder.
                folder = self._manifests[stale].folder.name
                if folder not in seen:
                    self._manifests.pop(stale, None)
                    self._mtimes.pop(stale, None)

            self._save_cache()
        return count

    def list(self, *, enabled_only: bool = True) -> list[SkillManifest]:
        with self._lock:
            mans = list(self._manifests.values())
        if enabled_only:
            mans = [m for m in mans if m.enabled]
        mans.sort(key=lambda m: m.name)
        return mans

    def get(self, name: str) -> Optional[SkillManifest]:
        with self._lock:
            return self._manifests.get(name)

    def parse_errors(self) -> dict[str, str]:
        return dict(self._parse_errors)

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        persona_only: bool = False,
        include_disabled: bool = False,
    ) -> list[SkillManifest]:
        """Top-N skills matching ``query``.

        Tries vector search first (Qdrant + nomic-embed-text). On any
        failure, falls back to a deterministic keyword match so the
        brain always gets *some* answer.
        """

        candidates = self.list(enabled_only=not include_disabled)
        if persona_only:
            candidates = [m for m in candidates if m.is_persona]
        if not candidates or not query.strip():
            return candidates[:limit]

        if self.enable_vector and not self._embedder_failed:
            try:
                ranked = self._vector_search(query, candidates)
                if ranked:
                    return ranked[:limit]
            except Exception as exc:  # pragma: no cover — defensive
                log.warning("vector search failed, falling back to keyword: %s", exc)
                self._embedder_failed = True

        return self._keyword_search(query, candidates)[:limit]

    # ── filesystem walk ───────────────────────────────────────────────

    def _iter_skill_md_files(self) -> Iterable[Path]:
        if not self.skills_dir.exists():
            return
        for entry in sorted(self.skills_dir.iterdir()):
            if not entry.is_dir():
                continue
            if entry.name.startswith((".", "_")):
                continue
            # Special namespaces with nested skills.
            if entry.name == "evolved":
                yield from _iter_one_level(entry)
                continue
            if entry.name == "personas":
                # personas live at skills/personas/<name>/SKILL.md
                yield from _iter_one_level(entry)
                continue
            skill_md = entry / "SKILL.md"
            if skill_md.exists():
                yield skill_md

    def _load_one(self, skill_md: Path) -> Optional[SkillManifest]:
        try:
            manifest = parse_skill_md(skill_md)
        except SkillParseError as exc:
            log.error("skipping %s: %s", skill_md, exc)
            self._parse_errors[str(skill_md)] = str(exc)
            return None

        # Use folder name as the registry key; keep it equal to manifest
        # name for consistency. If they diverge, prefer the folder name
        # so the on-disk layout is the source of truth.
        key = skill_md.parent.name
        if manifest.frontmatter.name != key:
            log.warning(
                "skill folder name %s differs from frontmatter name %s; using folder name",
                key,
                manifest.frontmatter.name,
            )
        self._manifests[manifest.frontmatter.name] = manifest
        self._mtimes[manifest.frontmatter.name] = skill_md.stat().st_mtime
        return manifest

    # ── cache snapshot ────────────────────────────────────────────────

    def _save_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "saved_at": datetime.now().isoformat(timespec="seconds"),
                "skills_dir": str(self.skills_dir),
                "skills": [
                    {
                        "name": m.frontmatter.name,
                        "description": m.frontmatter.description,
                        "folder": str(m.folder),
                        "skill_md_path": str(m.skill_md_path),
                        "tags": list(m.frontmatter.tags),
                        "priority": m.frontmatter.priority,
                        "trust_tier": int(m.frontmatter.trust_tier),
                        "enabled": m.enabled,
                        "persona": m.frontmatter.persona,
                    }
                    for m in self._manifests.values()
                ],
                "parse_errors": self._parse_errors,
            }
            self.cache_path.write_text(json.dumps(payload, indent=2))
        except Exception as exc:  # pragma: no cover — non-fatal
            log.debug("could not write registry cache: %s", exc)

    # ── search backends ───────────────────────────────────────────────

    def _keyword_search(
        self, query: str, candidates: list[SkillManifest]
    ) -> list[SkillManifest]:
        q = query.lower()
        scored: list[tuple[float, SkillManifest]] = []
        for m in candidates:
            text_blob = " ".join(
                [
                    m.frontmatter.name,
                    m.frontmatter.description,
                    " ".join(m.frontmatter.tags),
                    " ".join(m.frontmatter.examples),
                ]
            ).lower()
            score = 0.0
            for token in q.split():
                if not token:
                    continue
                if token in m.frontmatter.name.lower():
                    score += 3.0
                if token in m.frontmatter.tags:
                    score += 2.0
                if token in text_blob:
                    score += 1.0
            if score > 0:
                scored.append((score, m))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [m for _, m in scored]

    def _vector_search(
        self, query: str, candidates: list[SkillManifest]
    ) -> list[SkillManifest]:
        # Lazy import so the registry module loads cleanly even when the
        # vector stack isn't installed.
        try:
            from core.ollama_client import ollama  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise RuntimeError(f"ollama_client unavailable: {exc}") from exc

        self._ensure_embeddings_loaded()

        # Build any missing description embeddings.
        for m in candidates:
            digest = _description_digest(m.frontmatter.description)
            if digest in self._embeddings:
                continue
            try:
                vec = _embed_via_ollama(ollama, m.frontmatter.description)
            except Exception as exc:
                log.debug(
                    "embedding skill %s failed: %s — keyword fallback active",
                    m.name,
                    exc,
                )
                self._embedder_failed = True
                raise
            self._embeddings[digest] = vec

        try:
            qvec = _embed_via_ollama(ollama, query)
        except Exception as exc:
            log.debug("query embedding failed: %s", exc)
            self._embedder_failed = True
            raise

        scored: list[tuple[float, SkillManifest]] = []
        for m in candidates:
            digest = _description_digest(m.frontmatter.description)
            vec = self._embeddings.get(digest)
            if vec is None:
                continue
            scored.append((_cosine(qvec, vec), m))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        self._save_embeddings()
        return [m for _, m in scored if _ > 0.2]

    def _ensure_embeddings_loaded(self) -> None:
        if self._embeddings_loaded:
            return
        try:
            if self.embed_cache_path.exists():
                payload = json.loads(self.embed_cache_path.read_text())
                self._embeddings = {
                    k: list(map(float, v))
                    for k, v in payload.get("embeddings", {}).items()
                }
        except Exception as exc:  # pragma: no cover — corrupted cache
            log.debug("could not load embedding cache: %s", exc)
            self._embeddings = {}
        self._embeddings_loaded = True

    def _save_embeddings(self) -> None:
        try:
            self.embed_cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "model": EMBEDDING_MODEL,
                "embeddings": self._embeddings,
            }
            self.embed_cache_path.write_text(json.dumps(payload))
        except Exception as exc:  # pragma: no cover
            log.debug("could not write embedding cache: %s", exc)


# ────────────────────────────────────────────────────────────────────────
#  Helpers
# ────────────────────────────────────────────────────────────────────────


def _iter_one_level(folder: Path) -> Iterable[Path]:
    """Walk one directory deep for nested SKILL.md files (used for evolved/, personas/)."""
    for entry in sorted(folder.iterdir()):
        if not entry.is_dir():
            continue
        skill_md = entry / "SKILL.md"
        if skill_md.exists():
            yield skill_md


def _description_digest(description: str) -> str:
    return hashlib.sha256(description.strip().encode("utf-8")).hexdigest()[:24]


def _embed_via_ollama(ollama_module: Any, text: str) -> list[float]:
    """Hit Ollama's embeddings endpoint via whichever client we have."""

    # Newer client: ``ollama_module.embed(model=..., input=...)`` returns a
    # dict with an ``embeddings`` list. Older client: ``embeddings(model=,
    # prompt=)`` returns ``{'embedding': [...]}``. Try both.
    if hasattr(ollama_module, "embed"):
        result = ollama_module.embed(model=EMBEDDING_MODEL, input=text)
        if isinstance(result, dict):
            embeds = result.get("embeddings") or [result.get("embedding")]
            if embeds and embeds[0]:
                return list(map(float, embeds[0]))

    if hasattr(ollama_module, "embeddings"):
        result = ollama_module.embeddings(model=EMBEDDING_MODEL, prompt=text)
        if isinstance(result, dict):
            vec = result.get("embedding")
            if vec:
                return list(map(float, vec))

    raise RuntimeError("no usable embed/embeddings method on ollama client")


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


# ────────────────────────────────────────────────────────────────────────
#  Singleton accessor
# ────────────────────────────────────────────────────────────────────────


_registry_lock = threading.Lock()
_registry: Optional[SkillRegistry] = None


def get_registry(
    *,
    refresh: bool = False,
    skills_dir: Optional[Path] = None,
) -> SkillRegistry:
    """Process-wide ``SkillRegistry`` instance.

    Pass ``refresh=True`` to force a re-walk on the existing instance.
    Tests override ``skills_dir`` to point at a fixture tree.
    """

    global _registry
    with _registry_lock:
        if _registry is None:
            target = Path(
                skills_dir or os.environ.get("ARIA_SKILLS_DIR", DEFAULT_SKILLS_DIR)
            ).expanduser()
            _registry = SkillRegistry(target)
            _registry.walk()
        elif refresh:
            _registry.reload()
        return _registry


__all__ = [
    "DEFAULT_SKILLS_DIR",
    "EMBEDDING_DIM",
    "EMBEDDING_MODEL",
    "QDRANT_COLLECTION",
    "SkillRegistry",
    "get_registry",
]
