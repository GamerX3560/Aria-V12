"""
ARIA v11 — Playwright trace capture
═══════════════════════════════════════════════════════
Phase 1.6 (post-spec).

Records a full Playwright trace.zip per browser-agent run. The zip contains
frame-by-frame screenshots, network logs, console output, and DOM snapshots —
much richer GEPA reflection signal than a per-step screenshot + DOM hash
alone.

Traces land at ``~/aria/memory/browser_traces/trace_<ts>_<hash>.zip``. The
file path is added to ``exec_history`` (context=``browser_trace``) so the
GEPA loop can pull it next time it reflects on a browser failure.

Usage:
    from core.browser.tracing import TraceRecorder

    rec = TraceRecorder(label="search task")
    await rec.start(browser_context)
    ...
    path = await rec.stop()           # Path to trace.zip
    rec.attach_to_history()           # Logs path into exec_history

Or as an async context manager:
    async with TraceRecorder(label="search task") as rec:
        rec.attach(browser_context)
        ... agent steps ...
    # trace.zip auto-saved + auto-logged on exit
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("ARIA.browser.tracing")

ARIA_DIR = Path.home() / "aria"
TRACE_DIR = ARIA_DIR / "memory" / "browser_traces"
TRACE_DIR.mkdir(parents=True, exist_ok=True)


class TraceRecorder:
    """Records a single Playwright tracing session.

    Args:
        label: A short human-readable label for this run; used in the trace
               filename and in the exec_history context.
        screenshots: Capture screenshots in the trace (default True).
        snapshots: Capture DOM snapshots (default True).
        sources: Capture client-side source code (default False — heavy).
    """

    def __init__(
        self,
        label: str = "browser_run",
        *,
        screenshots: bool = True,
        snapshots: bool = True,
        sources: bool = False,
    ):
        self.label = label
        self._screenshots = screenshots
        self._snapshots = snapshots
        self._sources = sources
        self._context: Any = None
        self._path: Optional[Path] = None
        self._started_at: Optional[float] = None
        self._stopped_at: Optional[float] = None
        self._error: Optional[str] = None

    # ─── Lifecycle ───────────────────────────────────────────────────

    async def start(self, browser_context: Any) -> bool:
        """Begin tracing on a Playwright BrowserContext.

        Returns True on success, False if Playwright tracing isn't available
        (for example when running in a CDP-attached session that doesn't own
        the context). The agent should not stop on tracing failures — the
        recorder fails open and just doesn't produce a trace.
        """
        if browser_context is None:
            self._error = "no browser_context"
            return False
        self._context = browser_context
        try:
            tracing = getattr(browser_context, "tracing", None)
            if tracing is None or not hasattr(tracing, "start"):
                self._error = "tracing API not available"
                log.debug(f"trace.start skipped: {self._error}")
                return False
            await tracing.start(
                title=self.label[:80],
                screenshots=self._screenshots,
                snapshots=self._snapshots,
                sources=self._sources,
            )
            self._started_at = time.time()
            return True
        except Exception as e:
            self._error = str(e)[:200]
            log.warning(f"trace.start failed: {self._error}")
            return False

    async def stop(self) -> Optional[Path]:
        """Stop tracing and write the trace.zip to disk.

        Returns the path to trace.zip or None if tracing wasn't running.
        """
        if self._context is None or self._started_at is None:
            return None
        try:
            tracing = getattr(self._context, "tracing", None)
            if tracing is None:
                return None
            digest = hashlib.sha256(
                f"{self.label}-{self._started_at}".encode()
            ).hexdigest()[:8]
            stamp = int(self._started_at)
            path = TRACE_DIR / f"trace_{stamp}_{digest}.zip"
            await tracing.stop(path=str(path))
            self._stopped_at = time.time()
            self._path = path if path.is_file() else None
            return self._path
        except Exception as e:
            self._error = str(e)[:200]
            log.warning(f"trace.stop failed: {self._error}")
            return None

    # ─── Async context manager ───────────────────────────────────────

    async def __aenter__(self) -> "TraceRecorder":
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        path = await self.stop()
        if path:
            self.attach_to_history()

    def attach(self, browser_context: Any) -> Any:
        """Convenience helper: store the context for later ``stop()``.

        Use this when you want to ``await rec.start(ctx)`` separately from
        creating the context, e.g. inside the ``BrowserAgent.browse()`` loop.
        """
        self._context = browser_context
        return self

    # ─── Persistence ─────────────────────────────────────────────────

    def attach_to_history(self) -> None:
        """Log the trace path to exec_history so GEPA can find it later."""
        try:
            from core.exec_history import log_execution

            elapsed = (
                self._stopped_at - self._started_at
                if (self._started_at and self._stopped_at)
                else 0.0
            )
            ok = self._path is not None
            obs = (
                f"trace={self._path} elapsed={elapsed:.2f}s"
                if ok
                else f"trace failed: {self._error or 'unknown'}"
            )
            log_execution(
                command=f"[BROWSER_TRACE] {self.label}",
                observation=obs[:300],
                success=ok,
                context="browser_trace",
            )
        except Exception as e:
            log.debug(f"trace history log failed: {e}")

    @property
    def path(self) -> Optional[Path]:
        return self._path

    @property
    def error(self) -> Optional[str]:
        return self._error
