"""
ARIA v8.2 — Agent Loop with Self-Healing Replan

The main autonomous execution loop. Unlimited iterations with
self-healing, stuck detection, duplicate command prevention,
and automatic replanning on failure.

Upgrades from NEXUS Research Run 20260416_224902:
  - Self-Healing Replan Loop (from Agent-Field/SWE-AF)
  - Async Timeout Wrapper for all operations
  - Structured ExecutionResult tracking
  - Graceful degradation on import failures
"""

import re
import asyncio
import logging

from core.tool_executor import execute, extract_code_blocks
from core.memory import ConversationMemory
from core.planner import TaskPlanner
from core.execution_result import ExecutionTimer

log = logging.getLogger("ARIA.loop")

# Safety limits — not iteration caps, but sanity guards
MAX_CONSECUTIVE_FAILURES = 5
MAX_STUCK_ITERATIONS = 3
MAX_TOTAL_ITERATIONS = 50  # Ultimate safety net, much higher than the old 5

# Replan thresholds
REPLAN_AFTER_FAILURES = 3  # Trigger replanning after N consecutive failures
REPLAN_MAX_ATTEMPTS = 2  # Max replan attempts before giving up

# Timeout for individual LLM calls (seconds)
LLM_CALL_TIMEOUT = 90
# Timeout for individual code executions (seconds)
EXEC_TIMEOUT = 60


async def call_with_timeout(coro, timeout: int, label: str = ""):
    """
    Async timeout wrapper — prevents any operation from hanging forever.
    Pattern from: Agent-Field/SWE-AF (Async Timeout Wrapper)

    Critical for 24/7 operation — if the LLM hangs, if a download stalls,
    if a subprocess deadlocks — this ensures ARIA always recovers.
    """
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except asyncio.TimeoutError:
        log.warning(f"[TIMEOUT] '{label}' timed out after {timeout}s")
        raise TimeoutError(f"Operation '{label}' timed out after {timeout}s")


class AgentLoop:
    """
    The main autonomous execution loop for ARIA.

    Runs continuously until:
    1. The LLM responds without code blocks (task complete)
    2. The LLM uses the [ASK] tag (needs human input)
    3. User sends 'stop'/'cancel'
    4. Safety limits are hit (stuck detection, not hard iteration caps)

    Self-Healing (NEW):
    When the agent hits consecutive failures, instead of giving up,
    it triggers a replanning cycle: it feeds the error context back
    to the LLM with explicit instructions to generate a NEW strategy.
    This mimics the SWE-AF pattern of "detect failure → replan → resume".
    """

    def __init__(self, llm_client, model_name: str, memory: ConversationMemory):
        self.llm = llm_client
        self.model_name = model_name
        self.temperature = 0.4
        self.max_tokens = 2048
        self.memory = memory
        self.planner = TaskPlanner()

        # State tracking for loop safety
        self._executed_commands: set = set()
        self._consecutive_failures: int = 0
        self._no_progress_count: int = 0
        self._cancel_requested: bool = False
        self._is_running: bool = False
        self._replan_count: int = 0

        # Execution history for self-healing context
        self._error_history: list = []

    @property
    def is_running(self) -> bool:
        return self._is_running

    def request_cancel(self):
        """Request the loop to stop gracefully."""
        self._cancel_requested = True

    async def ask_llm(self) -> str:
        """Call the LLM for the current conversation, routed through the priority scheduler.

        v11: All LLM calls go through ``core/scheduler.py`` (Semaphore(1)) so the
        Telegram path can never preempt voice and background services cannot
        starve user input. Same timeout protection as before via the scheduler's
        per-request deadline.
        """
        try:
            from core.scheduler import ensure_scheduler_started
            from core.aria_brain import compress_if_over_budget

            scheduler = await ensure_scheduler_started()

            # v11 Task 3: Token-budget compression. The agent loop accumulates
            # OBSERVATION blocks and can blow past the 16K context fast.
            messages = compress_if_over_budget(
                self.memory.messages, budget_tokens=10_000
            )

            result = await scheduler.submit(
                messages,
                priority="USER_INPUT",
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                timeout=LLM_CALL_TIMEOUT,
                caller="agent_loop",
            )
            if not result.success:
                log.error(f"AgentLoop LLM call failed via scheduler: {result.error}")
                if "timed out" in (result.error or "").lower():
                    return "ERROR: LLM call timed out. I'll try a simpler approach."
                return f"ERROR: Failed to contact the AI brain. {result.error}"
            return result.text or "I received an empty response."
        except Exception as e:
            log.error(f"LLM API Error: {e}")
            return f"ERROR: Failed to contact the AI brain. {e}"

    async def _trigger_replan(self, original_task: str, errors: list) -> str:
        """
        Self-Healing Replan — when stuck, generate a new strategy.

        Pattern from: Agent-Field/SWE-AF (Self-Healing Replanning Loop)

        Instead of giving up after N failures, we:
        1. Summarize what went wrong
        2. Ask the LLM for a completely new approach
        3. Clear the failure counters and resume
        """
        self._replan_count += 1
        log.info(f"[REPLAN] Attempt {self._replan_count}/{REPLAN_MAX_ATTEMPTS}")

        error_summary = "\n".join(f"  - Step failed: {e[:200]}" for e in errors[-5:])

        replan_prompt = (
            f"⚠️ SELF-HEALING: My previous approach hit {len(errors)} errors.\n\n"
            f"**Original task:** {original_task}\n\n"
            f"**Errors encountered:**\n{error_summary}\n\n"
            f"**Instructions:** The previous approach clearly isn't working. "
            f"I need to try a COMPLETELY DIFFERENT strategy:\n"
            f"  1. Do NOT repeat any commands that already failed\n"
            f"  2. Use simpler, more reliable alternatives\n"
            f"  3. If a tool is missing, install it first or use a different one\n"
            f"  4. If a path doesn't exist, check what does exist first\n"
            f"  5. Break the task into smaller, testable steps\n\n"
            f"Generate a new approach now."
        )

        self.memory.push("user", replan_prompt)

        # Reset failure counters to give the new plan a fresh chance
        self._consecutive_failures = 0
        self._error_history.clear()

        reply = await self.ask_llm()
        return reply

    async def run(self, status_callback=None, action_callback=None) -> str:
        """
        Run the agentic loop until task completion.

        Args:
            status_callback: async func(text) to report status updates
            action_callback: async func(text) to report action steps

        Returns:
            Final response text from the agent.
        """
        self._is_running = True
        self._cancel_requested = False
        self._executed_commands.clear()
        self._consecutive_failures = 0
        self._no_progress_count = 0
        self._replan_count = 0
        self._error_history.clear()

        # Capture the original task for replan context
        original_task = ""
        for msg in reversed(self.memory.messages):
            if msg.get("role") == "user" and not msg["content"].startswith(
                "OBSERVATION"
            ):
                original_task = msg["content"][:500]
                break

        iteration = 0
        final_response = ""

        try:
            while iteration < MAX_TOTAL_ITERATIONS:
                iteration += 1

                # Check for cancellation
                if self._cancel_requested:
                    final_response = "🛑 Task interrupted by user."
                    break

                # Get LLM response — skip "Thinking" on step 1 to avoid
                # blink for simple chat (response → "Thinking..." → response)
                if status_callback and iteration > 1:
                    await status_callback(f"🧠 Thinking... (step {iteration})")

                reply = await self.ask_llm()
                log.info(f"[LOOP] iter={iteration} reply: {reply[:200]!r}")
                self.memory.push("assistant", reply)

                # ─── Check for [ASK] tag — LLM needs human help ───
                if "[ASK]" in reply:
                    final_response = reply.replace("[ASK]", "❓").strip()
                    break

                # ─── Extract code blocks ────────────────────────
                code_blocks = extract_code_blocks(reply)

                # No code blocks = task is complete, agent is just talking
                if not code_blocks:
                    clean = re.sub(
                        r"```(?:bash|shell|sh|python|python3|js|javascript|node)?\s*\n.*?```",
                        "",
                        reply,
                        flags=re.DOTALL,
                    ).strip()
                    final_response = clean if clean else "Task completed ✓"
                    break

                # ─── Execute code blocks ────────────────────────
                outputs = []
                had_duplicate = False

                for code in code_blocks:
                    code_stripped = code.strip()

                    # Duplicate command detection — non-fatal: let the LLM try
                    # a different approach instead of stopping dead
                    if code_stripped in self._executed_commands:
                        note = (
                            "OBSERVATION (duplicate skipped):\n"
                            "You already ran this exact command. "
                            "Please use a simpler/different command to get the same info "
                            "(e.g. use `free -h`, `top -bn1`, `date` instead of complex scripts)."
                        )
                        self.memory.push("user", note)
                        outputs = [note]
                        had_duplicate = True
                        break

                    self._executed_commands.add(code_stripped)
                    log.info(
                        f"[LOOP] iter={iteration} executing: {code_stripped[:120]}"
                    )

                    # Report the action
                    if action_callback:
                        await action_callback(
                            f"⚙️ Step {iteration}:\n```bash\n{code_stripped[:300]}\n```"
                        )

                    # Execute with timeout protection
                    with ExecutionTimer() as timer:
                        try:
                            output = await call_with_timeout(
                                asyncio.to_thread(execute, code_stripped),
                                EXEC_TIMEOUT,
                                f"exec step {iteration}",
                            )
                        except TimeoutError:
                            output = f"ERROR: Command timed out after {EXEC_TIMEOUT}s. Try a simpler approach or run in background with '&'."

                    log.info(f"[LOOP] iter={iteration} obs: {output[:200]}")
                    outputs.append(f"$ {code_stripped}\n{output}")

                    # Track failures
                    if "ERROR" in output:
                        self._consecutive_failures += 1
                        self._error_history.append(
                            f"{code_stripped[:100]} → {output[:200]}"
                        )
                    else:
                        self._consecutive_failures = 0

                if had_duplicate:
                    # Non-fatal: the note was pushed to memory above.
                    # Skip feeding results again and let the loop continue
                    # so the LLM can try a different command.
                    continue

                # ─── Feed results back to the LLM ──────────────
                combined = "OBSERVATION:\n" + "\n---\n".join(outputs)
                self.memory.push("user", combined)

                # ─── Self-Healing Replan Check ──────────────────
                if (
                    self._consecutive_failures >= REPLAN_AFTER_FAILURES
                    and self._replan_count < REPLAN_MAX_ATTEMPTS
                ):
                    if status_callback:
                        await status_callback(
                            f"🔄 Self-healing: replanning after {self._consecutive_failures} failures..."
                        )
                    reply = await self._trigger_replan(
                        original_task, self._error_history
                    )
                    self.memory.push("assistant", reply)
                    # Continue the loop — the LLM now has a new strategy
                    continue

                # ─── Hard stuck detection ───────────────────────
                if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    final_response = (
                        f"⚠️ I've hit {MAX_CONSECUTIVE_FAILURES} consecutive errors "
                        f"even after replanning. Something seems fundamentally wrong "
                        f"with my approach. Please review and tell me how to proceed."
                    )
                    break

            else:
                # Hit MAX_TOTAL_ITERATIONS
                final_response = (
                    f"⚠️ Reached the safety limit of {MAX_TOTAL_ITERATIONS} steps. "
                    f"The task might need human guidance to continue."
                )

        finally:
            log.info(
                f"[LOOP] finally: setting _is_running=False (final={final_response[:60]!r})"
            )
            self._is_running = False
            # Auto-save session after each task
            log.info("[LOOP] finally: about to save_session()")
            try:
                self.memory.save_session()
            except Exception as _e:
                log.error(f"[LOOP] save_session failed: {_e}")
            log.info("[LOOP] finally: save_session() done")

        return final_response
