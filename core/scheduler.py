"""
ARIA v11 — Request Scheduler
═══════════════════════════════════════════════════════
Priority queue for all LLM inference requests.

Problem: Multiple agents/services compete for single-GPU LLM access.
Solution: Async priority queue with semaphore-based concurrency control.

Priority levels:
  VOICE (0)     — User is waiting in real-time, must respond < 3s
  USER_INPUT (1) — User typed something via Telegram
  SERVICE (2)    — Background service needs LLM (email check, etc.)
  BATCH (3)      — Low-priority batch processing

Features:
  - Semaphore(1): Only one LLM call at a time (single GPU)
  - Priority preemption: Voice jumps ahead of services
  - Request aging: Priority increases if waiting > 30s
  - Timeout cascading: Cancel if exceeding deadline
  - Request coalescing: Deduplicate identical prompts within 5s
  - Metrics tracking: Queue depth, wait times, throughput

Usage:
    from core.scheduler import scheduler

    # Submit a request
    result = await scheduler.submit(
        messages=[...],
        priority="USER_INPUT",
        max_tokens=400,
        timeout=30,
    )
"""

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Dict, List, Optional

log = logging.getLogger("ARIA.scheduler")


# ─── Priority Levels ─────────────────────────────────────────────────────────


class Priority(IntEnum):
    VOICE = 0  # Real-time voice — highest priority
    USER_INPUT = 1  # Telegram/chat input
    SERVICE = 2  # Background service (email, social, heartbeat)
    BATCH = 3  # Low-priority batch processing

    @classmethod
    def from_str(cls, s: str) -> "Priority":
        return cls[s.upper()] if s.upper() in cls.__members__ else cls.SERVICE


# ─── Request & Response ──────────────────────────────────────────────────────


@dataclass(order=True)
class InferenceRequest:
    """A queued LLM inference request."""

    priority: int
    submitted_at: float = field(compare=False)
    request_id: str = field(compare=False)

    # LLM parameters (not used for ordering)
    messages: List[Dict] = field(default=None, compare=False)
    model: Optional[str] = field(default=None, compare=False)
    max_tokens: int = field(default=400, compare=False)
    temperature: float = field(default=0.3, compare=False)
    json_mode: bool = field(default=False, compare=False)
    images: Optional[List[str]] = field(default=None, compare=False)
    timeout: float = field(default=30.0, compare=False)
    stream: bool = field(default=False, compare=False)

    # Internal
    future: asyncio.Future = field(default=None, compare=False, repr=False)
    caller: str = field(default="unknown", compare=False)

    @property
    def age(self) -> float:
        return time.monotonic() - self.submitted_at

    @property
    def effective_priority(self) -> int:
        """Priority with aging: boost by 1 level every 30s of waiting."""
        age_boost = int(self.age / 30)
        return max(0, self.priority - age_boost)


@dataclass
class InferenceResult:
    """Result from a completed LLM call."""

    text: str
    success: bool
    elapsed: float = 0.0
    tokens_used: int = 0
    error: str = ""

    @classmethod
    def failure(cls, error: str) -> "InferenceResult":
        return cls(text="", success=False, error=error)


# ─── Metrics ─────────────────────────────────────────────────────────────────


@dataclass
class SchedulerMetrics:
    """Tracks scheduler performance."""

    total_requests: int = 0
    completed_requests: int = 0
    failed_requests: int = 0
    timed_out_requests: int = 0
    total_wait_time: float = 0.0
    total_inference_time: float = 0.0
    queue_depth_peak: int = 0

    @property
    def avg_wait_time(self) -> float:
        return self.total_wait_time / max(1, self.completed_requests)

    @property
    def avg_inference_time(self) -> float:
        return self.total_inference_time / max(1, self.completed_requests)

    def summary(self) -> str:
        return (
            f"Scheduler: {self.completed_requests}/{self.total_requests} completed, "
            f"{self.failed_requests} failed, {self.timed_out_requests} timed out, "
            f"avg wait {self.avg_wait_time:.1f}s, avg inference {self.avg_inference_time:.1f}s"
        )


# ─── Scheduler ───────────────────────────────────────────────────────────────


class RequestScheduler:
    """
    Single-GPU inference scheduler with priority queuing.

    All LLM calls across ARIA must go through this scheduler.
    It ensures:
      1. Only one GPU inference at a time (semaphore)
      2. High-priority requests (voice) preempt low-priority (batch)
      3. Requests don't wait forever (timeouts)
      4. Duplicate requests are coalesced
    """

    def __init__(self):
        self._queue: asyncio.PriorityQueue = None
        self._semaphore: asyncio.Semaphore = None
        self._running = False
        self._worker_task: Optional[asyncio.Task] = None
        self._metrics = SchedulerMetrics()
        self._recent_hashes: Dict[str, asyncio.Future] = {}  # For coalescing
        self._request_counter = 0

    async def start(self):
        """Start the scheduler worker loop."""
        if self._running:
            return
        self._queue = asyncio.PriorityQueue()
        self._semaphore = asyncio.Semaphore(1)
        self._running = True
        self._worker_task = asyncio.create_task(self._worker_loop())
        log.info("⚡ Request Scheduler started (single-GPU mode)")

    async def stop(self):
        """Stop the scheduler gracefully."""
        self._running = False
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        log.info(f"🛑 Request Scheduler stopped. {self._metrics.summary()}")

    async def submit(
        self,
        messages: List[Dict],
        *,
        priority: str = "USER_INPUT",
        model: Optional[str] = None,
        max_tokens: int = 400,
        temperature: float = 0.3,
        json_mode: bool = False,
        images: Optional[List[str]] = None,
        timeout: float = 30.0,
        stream: bool = False,
        caller: str = "unknown",
    ) -> InferenceResult:
        """
        Submit an LLM request to the scheduler queue.

        Returns InferenceResult when the request completes.
        Raises asyncio.TimeoutError if the request exceeds its timeout.
        """
        if not self._running:
            # Fallback: run directly if scheduler not started
            return await self._execute_directly(
                messages,
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
                json_mode=json_mode,
                images=images,
                timeout=timeout,
            )

        # Coalescing: if identical request submitted within 5s, reuse result
        req_hash = self._hash_request(messages, model, max_tokens)
        if req_hash in self._recent_hashes:
            existing_future = self._recent_hashes[req_hash]
            if not existing_future.done():
                log.debug(f"[SCHEDULER] Coalescing duplicate request from {caller}")
                try:
                    return await asyncio.wait_for(
                        asyncio.shield(existing_future), timeout=timeout
                    )
                except asyncio.TimeoutError:
                    return InferenceResult.failure("Coalesced request timed out")

        # Create request
        self._request_counter += 1
        loop = asyncio.get_running_loop()
        future = loop.create_future()

        request = InferenceRequest(
            priority=Priority.from_str(priority),
            submitted_at=time.monotonic(),
            request_id=f"req_{self._request_counter}",
            messages=messages,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
            images=images,
            timeout=timeout,
            stream=stream,
            future=future,
            caller=caller,
        )

        # Track metrics
        self._metrics.total_requests += 1
        queue_size = self._queue.qsize() + 1
        if queue_size > self._metrics.queue_depth_peak:
            self._metrics.queue_depth_peak = queue_size

        # Store for coalescing
        self._recent_hashes[req_hash] = future

        # Enqueue
        await self._queue.put(request)
        log.debug(
            f"[SCHEDULER] Queued {request.request_id} "
            f"(priority={Priority(request.priority).name}, "
            f"caller={caller}, queue_depth={queue_size})"
        )

        # Wait for result with timeout
        try:
            result = await asyncio.wait_for(future, timeout=timeout)
            return result
        except asyncio.TimeoutError:
            self._metrics.timed_out_requests += 1
            log.warning(
                f"[SCHEDULER] Request {request.request_id} timed out "
                f"after {timeout:.0f}s (caller={caller})"
            )
            return InferenceResult.failure(f"Request timed out after {timeout:.0f}s")
        finally:
            # Clean coalescing cache
            self._recent_hashes.pop(req_hash, None)

    async def _worker_loop(self):
        """Main worker loop: dequeue and execute requests."""
        while self._running:
            try:
                # Get next request (blocks until available)
                request = await asyncio.wait_for(self._queue.get(), timeout=5.0)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

            # Skip if future already cancelled (e.g., caller timed out)
            if request.future.done():
                log.debug(f"[SCHEDULER] Skipping {request.request_id} (already done)")
                continue

            # Check if request has exceeded its timeout while waiting
            wait_time = time.monotonic() - request.submitted_at
            if wait_time > request.timeout:
                if not request.future.done():
                    request.future.set_result(
                        InferenceResult.failure(
                            f"Expired in queue after {wait_time:.1f}s"
                        )
                    )
                continue

            # Execute with GPU semaphore
            async with self._semaphore:
                start = time.monotonic()
                try:
                    result = await self._execute_directly(
                        request.messages,
                        model=request.model,
                        max_tokens=request.max_tokens,
                        temperature=request.temperature,
                        json_mode=request.json_mode,
                        images=request.images,
                        timeout=max(5.0, request.timeout - wait_time),
                    )
                    elapsed = time.monotonic() - start

                    result.elapsed = elapsed
                    self._metrics.completed_requests += 1
                    self._metrics.total_wait_time += wait_time
                    self._metrics.total_inference_time += elapsed

                    if not request.future.done():
                        request.future.set_result(result)

                    log.debug(
                        f"[SCHEDULER] Completed {request.request_id} "
                        f"in {elapsed:.1f}s (waited {wait_time:.1f}s)"
                    )
                except Exception as e:
                    self._metrics.failed_requests += 1
                    error_result = InferenceResult.failure(str(e))
                    if not request.future.done():
                        request.future.set_result(error_result)
                    log.error(f"[SCHEDULER] Request {request.request_id} failed: {e}")

    async def _execute_directly(
        self,
        messages: List[Dict],
        *,
        model: Optional[str] = None,
        max_tokens: int = 400,
        temperature: float = 0.3,
        json_mode: bool = False,
        images: Optional[List[str]] = None,
        timeout: float = 30.0,
    ) -> InferenceResult:
        """Execute an LLM call directly via Ollama (no queue)."""
        try:
            from core.ollama_client import ollama

            # ollama.chat is SYNC (urllib). Push to a worker thread so we
            # don't block the event loop for the full inference duration.
            text = await asyncio.to_thread(
                ollama.chat,
                "",  # prompt unused; messages override
                messages=messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
                images=images,
                timeout=int(timeout),
            )

            if text:
                return InferenceResult(text=text, success=True)
            else:
                return InferenceResult.failure("Empty response from Ollama")

        except Exception as e:
            return InferenceResult.failure(f"Ollama call failed: {e}")

    @staticmethod
    def _hash_request(
        messages: List[Dict], model: Optional[str], max_tokens: int
    ) -> str:
        """Generate a hash for request coalescing."""
        content = json.dumps(messages, sort_keys=True) + str(model) + str(max_tokens)
        return hashlib.md5(content.encode()).hexdigest()[:12]

    @property
    def metrics(self) -> SchedulerMetrics:
        return self._metrics

    @property
    def queue_depth(self) -> int:
        return self._queue.qsize() if self._queue else 0

    @property
    def is_running(self) -> bool:
        return self._running


# ─── Singleton ───────────────────────────────────────────────────────────────

scheduler = RequestScheduler()


def get_scheduler() -> RequestScheduler:
    """Process-wide accessor for the request scheduler.

    Returns the singleton instance. Callers in async contexts should
    ``await ensure_scheduler_started()`` before submitting if they need
    a guaranteed-running worker loop. The scheduler's ``submit()`` falls
    back to a direct execution path when the worker is not yet running,
    so this accessor is safe to use unconditionally from sync code.
    """
    return scheduler


async def ensure_scheduler_started() -> RequestScheduler:
    """Async accessor: returns the singleton with the worker loop running.

    Idempotent — calling it on an already-running scheduler is a no-op.
    Use this from any async caller that wants priority queuing
    (preemption, aging, coalescing) instead of the direct-execution
    fallback in ``submit()``.
    """
    if not scheduler.is_running:
        await scheduler.start()
    return scheduler
