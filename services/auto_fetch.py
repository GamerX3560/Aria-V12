"""
ARIA v12 — Auto-fetch daemon
══════════════════════════════════════════════════════════════════════
Pulls incremental deltas from connected sources on a 20-minute cadence,
compresses payloads through TokenJuice, and lands leaves in the Memory
Tree with provenance.

Trigger model (per proactiveagents.dev):
  TIME    — heartbeat every ``cadence_minutes`` (default 20)
  CHANGE  — ``run_once(source=...)`` exposes a manual trigger
  MESSAGE — none here; user-facing channels stay on the brain path

The daemon never runs the LLM on the hot path. Compression is the only
heavy work and it's all local. When a fetch produces a leaf, we fire
``Executive.on_memory_tree_leaf_added(path, domain)`` so the autonomy
loop's Change-trigger surface picks it up.

Quiet hours respected (default 02:00-06:00 local). Battery-aware on
phone (deferred — phone integration is not in v12.0).

For Phase C v12.0 we ship one built-in adapter:

  ``LocalDirectoryAdapter`` — watches ``~/aria/vault/inbox/`` for ``.txt`` /
  ``.md`` files, compresses them, ingests into Memory Tree, archives the
  source. Lets the operator and tests exercise the full loop without any
  external integration. Real Gmail / GitHub / Calendar adapters land in
  Phase F per the roadmap.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, time as dt_time, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Optional, Protocol

from pydantic import BaseModel, ConfigDict, Field

from core.memory_tree import MemoryTree, MemoryTreeError, get_tree
from core.token_juice import JuiceRules, compress

log = logging.getLogger("ARIA.auto_fetch")

DEFAULT_CADENCE_MINUTES = 20
DEFAULT_QUIET_HOURS: tuple[str, str] = ("02:00", "06:00")
DEFAULT_VAULT_INBOX = Path.home() / "aria" / "vault" / "inbox"
DEFAULT_WATERMARK_PATH = Path.home() / "aria" / "memory" / "auto_fetch_watermarks.json"


# ────────────────────────────────────────────────────────────────────────
#  Datatypes
# ────────────────────────────────────────────────────────────────────────


class FetchedItem(BaseModel):
    """One payload an adapter produces per ``fetch()`` yield."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    title: Optional[str] = None
    body: str
    kind: str = "note"
    domain: str = "general"
    account: Optional[str] = None
    confidence: float = Field(0.5, ge=0.0, le=1.0)
    tags: list[str] = Field(default_factory=list)
    evidence_links: list[str] = Field(default_factory=list)
    created_at: Optional[datetime] = None
    new_watermark: Optional[str] = (
        None  # adapter-specific; set on the item that should advance the watermark
    )


class SourceAdapter(Protocol):
    """Contract every fetch source implements."""

    name: str
    domain: str
    cadence_minutes: int
    juice_kind: str  # 'email', 'html', 'markdown', 'json', 'code'

    async def fetch(self, watermark: Optional[str]) -> Iterable[FetchedItem]:
        """Yield items newer than ``watermark``. Async or sync iterables both fine."""
        ...


@dataclass
class FetchReport:
    started_at: datetime
    elapsed_s: float
    sources_attempted: int = 0
    leaves_added: int = 0
    skipped_quiet_hours: bool = False
    failures: list[dict[str, Any]] = field(default_factory=list)
    watermarks_advanced: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "elapsed_s": round(self.elapsed_s, 3),
            "sources_attempted": self.sources_attempted,
            "leaves_added": self.leaves_added,
            "skipped_quiet_hours": self.skipped_quiet_hours,
            "failures": list(self.failures),
            "watermarks_advanced": self.watermarks_advanced,
            "notes": list(self.notes),
        }


# ────────────────────────────────────────────────────────────────────────
#  Configuration
# ────────────────────────────────────────────────────────────────────────


@dataclass
class AutoFetchConfig:
    enabled: bool = False
    default_cadence_minutes: int = DEFAULT_CADENCE_MINUTES
    quiet_hours: tuple[str, str] = DEFAULT_QUIET_HOURS
    watermark_path: Path = DEFAULT_WATERMARK_PATH

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "AutoFetchConfig":
        if not data:
            return cls()
        qh = data.get("quiet_hours") or DEFAULT_QUIET_HOURS
        if isinstance(qh, list) and len(qh) == 2:
            qh = (str(qh[0]), str(qh[1]))
        elif not isinstance(qh, tuple):
            qh = DEFAULT_QUIET_HOURS
        return cls(
            enabled=bool(data.get("enabled", False)),
            default_cadence_minutes=int(
                data.get("default_cadence_minutes", DEFAULT_CADENCE_MINUTES)
            ),
            quiet_hours=qh,
            watermark_path=Path(
                data.get("watermark_path", DEFAULT_WATERMARK_PATH)
            ).expanduser(),
        )


# ────────────────────────────────────────────────────────────────────────
#  Watermark store
# ────────────────────────────────────────────────────────────────────────


class WatermarkStore:
    """Tiny JSON-on-disk store. Keeps `{source: {watermark, last_run, last_error}}`."""

    def __init__(self, path: Path = DEFAULT_WATERMARK_PATH) -> None:
        self.path = Path(path).expanduser()

    def load(self) -> dict[str, dict[str, Any]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except json.JSONDecodeError:
            log.warning("[FETCH] watermark file corrupted; starting fresh")
            return {}

    def save(self, data: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, source: str) -> Optional[str]:
        return (self.load().get(source) or {}).get("watermark")

    def set(self, source: str, *, watermark: str, error: Optional[str] = None) -> None:
        data = self.load()
        data[source] = {
            "watermark": watermark,
            "last_run": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "last_error": error,
        }
        self.save(data)

    def record_error(self, source: str, error: str) -> None:
        data = self.load()
        existing = data.get(source) or {}
        existing.update(
            {
                "last_run": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "last_error": error,
            }
        )
        existing.setdefault("watermark", "")
        data[source] = existing
        self.save(data)


# ────────────────────────────────────────────────────────────────────────
#  AutoFetcher
# ────────────────────────────────────────────────────────────────────────


LeafCallback = Callable[[Path, str], Awaitable[None] | None]


class AutoFetcher:
    """The 20-minute daemon. Iterates registered adapters."""

    def __init__(
        self,
        *,
        config: Optional[AutoFetchConfig] = None,
        tree: Optional[MemoryTree] = None,
        leaf_callback: Optional[LeafCallback] = None,
        clock_now: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.config = config or AutoFetchConfig()
        self.tree = tree or get_tree()
        self._adapters: dict[str, SourceAdapter] = {}
        self._watermarks = WatermarkStore(self.config.watermark_path)
        self._leaf_callback = leaf_callback
        self._clock_now = clock_now or (lambda: datetime.now())

        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._last_report: Optional[FetchReport] = None

    # ── lifecycle ────────────────────────────────────────────────────

    def register(self, adapter: SourceAdapter) -> None:
        if not adapter.name:
            raise ValueError("adapter name is required")
        self._adapters[adapter.name] = adapter

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        if not self.config.enabled:
            log.info("[FETCH] disabled in config; not starting")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="aria-auto-fetch")
        log.info("[FETCH] started; cadence=%dm", self.config.default_cadence_minutes)

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        log.info("[FETCH] stopped")

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("[FETCH] loop tick raised; continuing")
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.config.default_cadence_minutes * 60,
                )
            except asyncio.TimeoutError:
                continue

    # ── public API ───────────────────────────────────────────────────

    async def run_once(self, *, source: Optional[str] = None) -> FetchReport:
        report = FetchReport(
            started_at=datetime.now(timezone.utc),
            elapsed_s=0.0,
        )
        started_perf = time.perf_counter()

        if self._in_quiet_hours():
            report.skipped_quiet_hours = True
            report.elapsed_s = time.perf_counter() - started_perf
            self._last_report = report
            return report

        targets = (
            [self._adapters[source]]
            if source is not None and source in self._adapters
            else list(self._adapters.values())
        )

        for adapter in targets:
            report.sources_attempted += 1
            try:
                added, advanced = await self._run_adapter(adapter)
                report.leaves_added += added
                if advanced:
                    report.watermarks_advanced += 1
            except Exception as exc:
                log.warning("[FETCH] adapter %s failed: %s", adapter.name, exc)
                self._watermarks.record_error(
                    adapter.name, f"{type(exc).__name__}: {exc}"
                )
                report.failures.append(
                    {
                        "source": adapter.name,
                        "failure_tag": _classify_failure(exc),
                        "error": str(exc),
                    }
                )

        report.elapsed_s = time.perf_counter() - started_perf
        self._last_report = report
        return report

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "running": self._task is not None and not self._task.done(),
            "registered_sources": [
                {
                    "name": a.name,
                    "domain": a.domain,
                    "cadence_minutes": a.cadence_minutes,
                    "watermark": self._watermarks.get(a.name),
                }
                for a in self._adapters.values()
            ],
            "last_report": self._last_report.as_dict() if self._last_report else None,
        }

    # ── adapter execution ───────────────────────────────────────────

    async def _run_adapter(self, adapter: SourceAdapter) -> tuple[int, bool]:
        watermark = self._watermarks.get(adapter.name)
        items_iterable = await _await_or_pass(adapter.fetch(watermark))

        latest_watermark: Optional[str] = None
        added = 0

        for item in items_iterable:
            try:
                payload = compress(
                    item.body,
                    kind=getattr(adapter, "juice_kind", "html"),
                    rules=JuiceRules(),
                )
            except Exception as exc:
                log.warning(
                    "[FETCH] juice failed for %s: %s; using raw body",
                    adapter.name,
                    exc,
                )
                payload = type(
                    "FakeCompressed",
                    (),
                    {"markdown": item.body, "notes": [f"juice failed: {exc}"]},
                )()

            try:
                path = self.tree.add_leaf(
                    payload.markdown,
                    source=adapter.name,
                    kind=item.kind,
                    domain=item.domain or adapter.domain,
                    account=item.account,
                    confidence=item.confidence,
                    tags=item.tags,
                    evidence_links=item.evidence_links,
                    created_at=item.created_at,
                )
            except MemoryTreeError as exc:
                log.warning("[FETCH] tree write failed for %s: %s", adapter.name, exc)
                continue

            added += 1
            if item.new_watermark:
                latest_watermark = item.new_watermark

            if self._leaf_callback is not None:
                try:
                    res = self._leaf_callback(path, item.domain or adapter.domain)
                    if asyncio.iscoroutine(res):
                        await res
                except Exception as exc:  # pragma: no cover — defensive
                    log.debug("[FETCH] leaf_callback raised: %s", exc)

        if latest_watermark is not None:
            self._watermarks.set(adapter.name, watermark=latest_watermark)
            return added, True
        # Touch last_run even if no advance
        self._watermarks.set(adapter.name, watermark=watermark or "", error=None)
        return added, False

    # ── helpers ─────────────────────────────────────────────────────

    def _in_quiet_hours(self) -> bool:
        try:
            start_str, end_str = self.config.quiet_hours
            start = _parse_hhmm(start_str)
            end = _parse_hhmm(end_str)
        except Exception:
            return False
        now = self._clock_now().time()
        if start <= end:
            return start <= now < end
        # spans midnight
        return now >= start or now < end


# ────────────────────────────────────────────────────────────────────────
#  Built-in LocalDirectoryAdapter
# ────────────────────────────────────────────────────────────────────────


class LocalDirectoryAdapter:
    """Watches ``vault/inbox/`` for new files; ingests them into the tree.

    Operator drops a ``.txt`` / ``.md`` / ``.html`` file in the inbox;
    the next ``run_once`` ingests it and archives the source under
    ``vault/inbox/_archived/<yyyy>/<mm>/<dd>/``.
    """

    name = "local_inbox"
    domain = "communications/inbox"
    juice_kind = "html"

    def __init__(
        self,
        *,
        inbox: Path = DEFAULT_VAULT_INBOX,
        cadence_minutes: int = DEFAULT_CADENCE_MINUTES,
    ) -> None:
        self.inbox = Path(inbox).expanduser()
        self.cadence_minutes = cadence_minutes
        self._archive = self.inbox / "_archived"

    async def fetch(self, watermark: Optional[str]) -> list[FetchedItem]:
        if not self.inbox.exists():
            return []
        items: list[FetchedItem] = []
        for path in sorted(self.inbox.iterdir()):
            if path.is_dir():
                continue
            if path.suffix.lower() not in {".txt", ".md", ".html", ".htm"}:
                continue
            try:
                body = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                log.warning("[FETCH] cannot read %s: %s", path, exc)
                continue
            if not body.strip():
                self._archive_file(path)
                continue

            kind = "html" if path.suffix.lower() in {".html", ".htm"} else "markdown"
            items.append(
                FetchedItem(
                    title=path.stem,
                    body=body,
                    kind=kind,
                    domain=self.domain,
                    new_watermark=path.name,
                )
            )
            self._archive_file(path)
        return items

    def _archive_file(self, path: Path) -> None:
        ts = datetime.now()
        target_dir = (
            self._archive / f"{ts.year:04d}" / f"{ts.month:02d}" / f"{ts.day:02d}"
        )
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / path.name
        try:
            shutil.move(str(path), str(target))
        except OSError as exc:
            log.warning("[FETCH] could not archive %s: %s", path, exc)


# ────────────────────────────────────────────────────────────────────────
#  Helpers
# ────────────────────────────────────────────────────────────────────────


async def _await_or_pass(maybe_coro: Any) -> Iterable[FetchedItem]:
    """Some adapters return iterables, some return coroutines yielding them."""
    if asyncio.iscoroutine(maybe_coro):
        return await maybe_coro
    return maybe_coro


def _parse_hhmm(value: str) -> dt_time:
    h, m = value.split(":")
    return dt_time(int(h), int(m))


def _classify_failure(exc: Exception) -> str:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if "timeout" in name or "timeout" in msg:
        return "timeout"
    if "auth" in name or "auth" in msg or "401" in msg or "403" in msg:
        return "auth"
    if "network" in name or "connection" in msg:
        return "network"
    return "runtime_error"


# ────────────────────────────────────────────────────────────────────────
#  Singleton
# ────────────────────────────────────────────────────────────────────────


import threading as _threading

_singleton_lock = _threading.Lock()
_fetcher: Optional[AutoFetcher] = None


def get_fetcher(**overrides: Any) -> AutoFetcher:
    global _fetcher
    with _singleton_lock:
        if _fetcher is None:
            _fetcher = AutoFetcher(**overrides)
        return _fetcher


def reset_fetcher() -> None:
    """Test helper."""
    global _fetcher
    with _singleton_lock:
        _fetcher = None


__all__ = [
    "AutoFetchConfig",
    "AutoFetcher",
    "DEFAULT_CADENCE_MINUTES",
    "DEFAULT_QUIET_HOURS",
    "DEFAULT_VAULT_INBOX",
    "FetchReport",
    "FetchedItem",
    "LocalDirectoryAdapter",
    "SourceAdapter",
    "WatermarkStore",
    "get_fetcher",
    "reset_fetcher",
]
