"""
ARIA Unified Brain v11 — Deterministic Intelligence Edition
=====================================================
All channels share ONE brain instance.

v11 upgrades (external tools integration):
  - Structured Output: Pydantic-validated intents via instructor
  - Verification Engine: Ground-truth checks after every tool execution
  - Knowledge Graph: Fact extraction from every conversation
  - Context Assembler: Token-budgeted context with memory injection

Voice path: Lightweight 3-step executor
  Step 0: Structured intent classification → ACTION / CONVERSATION
  Step 1: LLM reads dynamic prompt + exec history + device context → generates bash
  Step 2: Execute bash, capture real OBSERVATION
  Step 3: Verification engine validates observation + LLM gives spoken reply

Telegram path: Full AgentLoop (unlimited steps)
"""

import asyncio
import logging
import time
import threading
import os
import re
import sys
import subprocess
from pathlib import Path
from typing import Optional

log = logging.getLogger("ARIA.brain")

ARIA_DIR = Path.home() / "aria"

# Pull from centralized config — no more hardcoded model names
from core.config import get_ollama_url, get_model, get_num_ctx

OLLAMA_URL = get_ollama_url()
OLLAMA_MODEL = get_model()  # qwen3.5:4b (from config.yaml)
OLLAMA_MODEL_VOICE = OLLAMA_MODEL  # Same model for all channels
OLLAMA_MODEL_TELEGRAM = OLLAMA_MODEL  # Same model for all channels
OLLAMA_NUM_CTX = get_num_ctx()  # 16384 (from config.yaml)

# v10: Device resolution now handled by IntentEngine (no keyword sets)

# ─── Observation Success Signals ─────────────────────────────────────────────
_SUCCESS_SIGNALS = [
    "OK:",
    "Events injected: 1",
    "Starting:",
    "success",
    "enabled",
    "stopped",
    "removed",
    "created",
    "done",
    "active",
]
_FAIL_SIGNALS = [
    "ERROR:",
    "error:",
    "Error",
    "not found",
    "No such file",
    "Permission denied",
    "bridge not running",
    "command not found",
    "FAILED",
    "exception",
    "refused",
    "unable",
    "cannot",
    "invalid",
]


# ─── Helpers ─────────────────────────────────────────────────────────────────


def _exec_bash(code: str, timeout: int = 18) -> str:
    """Execute bash, return output. Also logs to exec_history."""
    env = {
        **os.environ,
        "HOME": str(Path.home()),
        "PATH": f"{ARIA_DIR}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",
        "DISPLAY": ":0",
        "WAYLAND_DISPLAY": "wayland-1",
    }
    try:
        r = subprocess.run(
            code, shell=True, capture_output=True, text=True, timeout=timeout, env=env
        )
        out = (r.stdout + r.stderr).strip()
        result = out[:2000] if out else "(no output)"
    except subprocess.TimeoutExpired:
        result = "ERROR: command timed out"
    except Exception as e:
        result = f"ERROR: {e}"

    # Log to execution history
    try:
        success = not any(s in result for s in _FAIL_SIGNALS)
        from core.exec_history import log_execution

        log_execution(code, result, success)
    except Exception:
        pass

    return result


def _extract_bash(text: str) -> str | None:
    m = re.search(r"```(?:bash|shell|sh)?\s*\n(.*?)```", text, re.DOTALL)
    return m.group(1).strip() if m else None


_SKILL_DISPATCH_RE = re.compile(
    r"\[SKILL\s+(?P<name>[a-z][a-z0-9_]*)(?:\s+(?P<args>[^\]\n]*))?\]"
)


def _extract_skill_dispatch(text: str) -> tuple[str, list[str]] | None:
    """Pull a ``[SKILL <name> arg1 arg2]`` directive from a brain reply.

    Returns ``(skill_name, argv_list)`` or ``None``. Args are split on
    whitespace; the brain is asked to quote args containing spaces.
    """

    m = _SKILL_DISPATCH_RE.search(text)
    if not m:
        return None
    name = m.group("name")
    raw_args = (m.group("args") or "").strip()
    args: list[str] = []
    if raw_args:
        try:
            import shlex

            args = shlex.split(raw_args)
        except ValueError:
            # Unbalanced quotes — fall back to whitespace split.
            args = raw_args.split()
    return name, args


async def _dispatch_skill(
    skill_name: str,
    args: list[str],
    *,
    channel: str,
    timeout: int = 60,
    confirmed: bool = False,
) -> str:
    """Run a SKILL.md skill through the verifier-aware executor.

    Returns the ``summary`` string the brain quotes verbatim. Falls
    back to a structured ``[BLOCKED] / [CONFIRM] / [UNVERIFIED]`` line
    that downstream channels can render as-is.
    """

    try:
        from core.skill_executor import invoke as skill_invoke
    except Exception as exc:
        log.warning("[BRAIN] skill executor unavailable: %s", exc)
        return f"[ERROR] skill executor unavailable: {exc}"

    log.info(
        "[BRAIN] dispatching skill %s args=%s channel=%s", skill_name, args, channel
    )
    try:
        result = await skill_invoke(
            skill_name,
            args=args,
            channel=channel,
            timeout=timeout,
            confirmed=confirmed,
        )
    except Exception as exc:
        log.exception("[BRAIN] skill %s raised", skill_name)
        return f"[ERROR] skill {skill_name} raised: {exc}"

    return result.quotable()


def _strip_codeblocks(text: str) -> str:
    text = re.sub(r"```[^\n]*\n.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]+`", "", text)
    text = re.sub(r"[*#_]{1,3}", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _estimate_tokens(messages: list) -> int:
    """Cheap token estimate: chars / 4. Good enough for budgeting decisions.

    The Qwen3.5 tokenizer averages ~3.7 chars per token on English text and
    a bit higher on code, so chars/4 is a reasonable conservative proxy
    that avoids loading any tokenizer at runtime.
    """
    total = 0
    for m in messages:
        content = m.get("content", "") if isinstance(m, dict) else str(m)
        total += len(content) // 4
    return total


def compress_if_over_budget(messages: list, budget_tokens: int = 10_000) -> list:
    """Compress conversation history in place when about to exceed budget.

    Estimates the prompt token count; if it exceeds ``budget_tokens``, runs
    ``ContextCompressor`` over non-system messages with a target ratio that
    aims to bring the total back under budget. The system prompt is never
    compressed.

    The compressor itself is lazy and CPU-only (LLMLingua-2 BERT). If it
    is unavailable, this function returns ``messages`` unchanged.
    """
    estimated = _estimate_tokens(messages)
    if estimated <= budget_tokens:
        return messages

    try:
        from core.context_compressor import compressor
    except Exception as e:
        log.debug(f"compressor unavailable: {e}")
        return messages

    if not compressor.is_available:
        return messages

    # Target a ratio that brings us comfortably under budget. Floor at 0.25
    # so we don't shred messages too aggressively.
    target_ratio = max(0.25, (budget_tokens * 0.85) / estimated)
    log.info(
        f"[BRAIN] Compressing context: ~{estimated} tok > {budget_tokens} budget "
        f"(target_ratio={target_ratio:.2f})"
    )
    try:
        compressed = compressor.compress_messages(
            messages, target_ratio=target_ratio, skip_recent=2
        )
        new_estimate = _estimate_tokens(compressed)
        log.info(f"[BRAIN] Compressed: ~{estimated} → ~{new_estimate} tok")
        return compressed
    except Exception as e:
        log.warning(f"[BRAIN] Compression failed, using original: {e}")
        return messages


def _resolve_device(text: str) -> str:
    """Resolve which device the user is talking about.
    v10: Uses IntentEngine for semantic device resolution instead of keywords."""
    try:
        from core.intent_engine import get_engine

        intent = get_engine().classify(text)
        return intent.get("device", "pc")
    except Exception:
        return "pc"  # Safe fallback


def _parse_observation(observation: str) -> tuple[bool, str]:
    """Parse observation output. Returns (success, short_summary)."""
    if not observation or observation == "(no output)":
        return True, "command completed"  # empty = success for destructive commands

    obs_lower = observation.lower()
    for fail in _FAIL_SIGNALS:
        if fail.lower() in obs_lower:
            return False, observation[:120]
    for succ in _SUCCESS_SIGNALS:
        if succ.lower() in obs_lower:
            return True, observation[:80]

    # Has output but no clear signal — return it
    return True, observation[:80]


async def _llm_call(
    messages: list,
    max_tokens: int = 400,
    temperature: float = 0.2,
    *,
    priority: str = "VOICE",
    caller: str = "voice_process",
    timeout: float = 60.0,
) -> str:
    """
    Async LLM call routed through the priority scheduler (v11).

    All LLM calls in ARIA must funnel through ``core/scheduler.py`` so that the
    single-GPU semaphore is honored and background daemons cannot starve the
    user-facing voice path. The scheduler will lazily start itself if needed.

    Voice-tuned defaults:
        * priority="VOICE" — preempts SERVICE/BATCH callers.
        * timeout=60s     — generous enough for the 3-step pipeline.
    """
    # v11 Task 3: Token-budget compression hook. Estimate the prompt size
    # and compress conversation history in place if we are about to blow
    # past the 10K-token budget. The system prompt is always preserved.
    messages = compress_if_over_budget(messages, budget_tokens=10_000)

    try:
        from core.scheduler import ensure_scheduler_started

        scheduler = await ensure_scheduler_started()

        result = await scheduler.submit(
            messages,
            priority=priority,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout,
            caller=caller,
        )
        if not result.success:
            log.error(f"LLM call failed via scheduler: {result.error}")
            return ""
        return (result.text or "").strip()
    except Exception as e:
        log.error(f"LLM call failed: {e}", exc_info=True)
        return ""


# ─── 3-Step Voice Executor ────────────────────────────────────────────────────


async def _voice_process(
    text: str, shared_memory: list, skill_context: str = None
) -> str:
    """
    Smart voice executor with fast-path for conversation:
      - Conversational queries → single fast LLM call (1-3s)
      - Action queries → 3-step bash pipeline (5-10s)
    """
    text_lower = text.lower()

    # ── Shortcut: reminders ───────
    if "remind me" in text_lower or "set a reminder" in text_lower:
        try:
            from core.heartbeat import parse_and_add_reminder

            return parse_and_add_reminder(text)
        except Exception:
            pass

    # ── FAST PATH: Keyword-first intent classification ────────────────
    # v11: Try instant keyword matching first; use expensive LLM intent
    # only for ambiguous inputs. Saves 10-12s per clear request.
    _CONVO_SIGNALS = [
        "how are you",
        "what's up",
        "hello",
        "hi ",
        "hey ",
        "good morning",
        "good night",
        "thank",
        "thanks",
        "tell me about",
        "explain",
        "what is",
        "what are",
        "who is",
        "why ",
        "how does",
        "meaning of",
        "define ",
        "joke",
        "story",
    ]
    _ACTION_SIGNALS = [
        "open ",
        "close ",
        "run ",
        "start ",
        "stop ",
        "play ",
        "pause ",
        "install ",
        "delete ",
        "create ",
        "make ",
        "set ",
        "change ",
        "turn on",
        "turn off",
        "launch ",
        "kill ",
        "restart",
        "search ",
        "download",
        "send ",
        "screenshot",
        "brightness",
        "volume",
    ]
    is_conversational = any(sig in text_lower for sig in _CONVO_SIGNALS)
    has_action = any(sig in text_lower for sig in _ACTION_SIGNALS)

    # If keywords are ambiguous (both or neither matched), use structured intent
    if (is_conversational and has_action) or (not is_conversational and not has_action):
        try:
            from core.structured_output import structured, IntentAction

            intent = structured.classify_intent(text)
            if intent:
                is_conversational = intent.action in (
                    IntentAction.CONVERSATION,
                    IntentAction.INFORMATION,
                )
                has_action = intent.action not in (
                    IntentAction.CONVERSATION,
                    IntentAction.INFORMATION,
                    IntentAction.UNKNOWN,
                )
                log.info(
                    f"[BRAIN] Intent (LLM): {intent.action.value} → {intent.target} "
                    f"(conf={intent.confidence:.2f})"
                )
            else:
                # v11 Task 5: Final-retry failure on structured output.
                # Log to exec_history and fall back to the legacy keyword
                # intent engine so we never block the user on a bad parse.
                try:
                    from core.exec_history import log_execution

                    log_execution(
                        f"[STRUCTURED_INTENT] input={text[:200]}",
                        "instructor returned None after retries",
                        success=False,
                        context="structured_output_fallback",
                    )
                except Exception:
                    pass
                try:
                    from core.intent_engine import get_engine

                    legacy = get_engine().classify(text)
                    legacy_intent = (legacy.get("intent") or "").lower()
                    if legacy_intent in ("conversation", "information", "chat"):
                        is_conversational, has_action = True, False
                    elif legacy_intent and legacy_intent != "unknown":
                        is_conversational, has_action = False, True
                    log.info(
                        f"[BRAIN] Intent (legacy fallback): {legacy_intent or 'unknown'}"
                    )
                except Exception as le:
                    log.debug(f"[BRAIN] Legacy intent fallback failed: {le}")
        except Exception as e:
            log.debug(f"[BRAIN] Structured intent failed ({e}), using keyword result")
            try:
                from core.exec_history import log_execution

                log_execution(
                    f"[STRUCTURED_INTENT] input={text[:200]}",
                    f"exception: {e}",
                    success=False,
                    context="structured_output_fallback",
                )
            except Exception:
                pass
    else:
        mode = "conversation" if is_conversational else "action"
        log.info(f"[BRAIN] Intent (keyword): {mode} — skipped LLM call")

    if is_conversational and not has_action:
        # Single fast LLM call — no bash, no verification
        try:
            from core.context_builder import build_prompt

            sys_prompt = build_prompt(channel="voice", skill_context=skill_context)
        except Exception:
            sys_prompt = "You are ARIA, a personal AI assistant. Reply concisely in 1-2 sentences."

        msgs = [{"role": "system", "content": sys_prompt}]
        msgs.extend(shared_memory[-4:])
        msgs.append({"role": "user", "content": text})
        reply = await _llm_call(msgs, max_tokens=200, temperature=0.4)
        return _strip_codeblocks(reply) if reply else "I'm not sure how to answer that."

    # ── FULL PATH: action queries need bash execution ───────────────
    device = _resolve_device(text)
    device_note = ""
    if device == "phone":
        device_note = (
            "[DEVICE: user means PHONE → use ~/aria/phone_skill or ~/aria/phone]"
        )
    elif device == "pc":
        device_note = "[DEVICE: user means PC → use bash commands for Linux/Hyprland]"
    elif device == "ambiguous":
        device_note = (
            "[DEVICE: ambiguous — ask user 'do you mean phone or PC?', use [ASK]]"
        )

    history_ctx = ""
    try:
        from core.exec_history import build_history_context

        history_ctx = build_history_context(text)
    except Exception:
        pass

    try:
        from core.context_builder import build_prompt

        system_prompt = build_prompt(
            channel="voice",
            skill_context=skill_context,
            user_message=text,
        )
    except Exception as e:
        log.warning(f"context_builder failed, using fallback: {e}")
        system_prompt = "You are ARIA, a personal AI assistant. Reply concisely."

    if device_note:
        system_prompt += f"\n\n{device_note}"
    if history_ctx:
        system_prompt += f"\n\n{history_ctx}"

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(shared_memory[-6:])
    messages.append({"role": "user", "content": text})

    reply1 = await _llm_call(messages, max_tokens=400, temperature=0.2)
    if not reply1:
        return "I could not process that. Please try again."

    # ── Step 2a: Multi-intent decomposition (Phase G) ──────────────
    # Cheap pre-check: only ask for a DAG if the prompt looks compound
    # AND the brain didn't already produce a single [SKILL …] dispatch.
    skill_dispatch_early = _extract_skill_dispatch(reply1)
    if skill_dispatch_early is None:
        try:
            from core.multi_intent import decompose, looks_compound, run_dag

            if looks_compound(text):
                ilist = await decompose(text)
                if ilist is not None and len(ilist.intents) > 1:
                    log.info(
                        "[BRAIN] [MULTI] decomposed into %d intents",
                        len(ilist.intents),
                    )
                    dag_report = await run_dag(ilist, channel=source)
                    return dag_report.render_envelope()
        except Exception as exc:
            log.debug("[BRAIN] multi-intent path skipped: %s", exc)

    # ── Step 2b: Skill dispatch (verifier-aware path) ──────────────
    skill_dispatch = skill_dispatch_early
    if skill_dispatch is not None:
        name, args = skill_dispatch
        log.info(f"[BRAIN] [SKILL] dispatch: {name} {args}")
        return await _dispatch_skill(name, args, channel=source, timeout=60)

    bash = _extract_bash(reply1)

    if not bash:
        # Pure conversation — no tool needed
        return _strip_codeblocks(reply1) or reply1.strip()

    # ── Step 2: Execute ──────────────────────────────────────────────
    log.info(f"[BRAIN] Executing: {bash[:80]}")
    observation = _exec_bash(bash, timeout=18)
    log.info(f"[BRAIN] Observation: {observation[:100]}")

    # v11: Use verification engine for ground-truth validation
    ok = True
    obs_summary = observation[:80]
    try:
        from core.verification import verifier

        vresult = verifier.verify_command(bash, observation, exit_code=0)
        ok = vresult.verified
        obs_summary = vresult.verification_detail
        observation = vresult.observation  # Use grounded observation for LLM
        log.info(f"[BRAIN] Verification: {'✅' if ok else '❌'} — {obs_summary}")
    except Exception as ve:
        log.debug(f"Verification engine unavailable: {ve}")
        ok, obs_summary = _parse_observation(observation)

    # For screenshots and visual actions, trigger THINK_AND_ACT
    is_visual = any(
        kw in text_lower for kw in ["screenshot", "screen shot", "screen capture"]
    )

    verify_prompt = (
        f"OBSERVATION (actual result):\n{observation}\n\n"
        f"Status: {'SUCCESS' if ok else 'FAILED'} — {obs_summary}\n\n"
    )

    if is_visual and ok:
        verify_prompt += (
            "This was a visual action (screenshot). Reply with:\n"
            "1. Briefly confirm the action was done.\n"
            "2. If you can tell what's on screen, describe it briefly.\n"
            "3. Ask what the user would like to do next.\n"
            "Keep it to 2 sentences max."
        )
    else:
        verify_prompt += (
            "Reply in ONE short spoken sentence:\n"
            "- If SUCCESS: briefly confirm what happened using the actual output.\n"
            "- If FAILED: say exactly what failed. Do not say 'done' if it failed."
        )

    verify_messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": text},
        {"role": "assistant", "content": reply1},
        {"role": "user", "content": verify_prompt},
    ]

    reply2 = await _llm_call(verify_messages, max_tokens=120, temperature=0.2)
    result = _strip_codeblocks(reply2) if reply2 else _strip_codeblocks(reply1)
    return result if result else ("Done." if ok else f"That failed: {obs_summary}")


# ─── Brain Singleton ──────────────────────────────────────────────────────────


class ARIABrain:
    _instance: Optional["ARIABrain"] = None
    _lock = threading.Lock()

    def __init__(self):
        self._last_activity: float = 0.0
        self._agent = None
        self._memory = None
        self._llm = None
        self._shared_history: list = []
        self._initialized = False
        self._init_lock = threading.Lock()
        # Skill context: augments prompt, doesn't replace it
        self._skill_context: str | None = None
        self._skill_context_expires: float = 0.0

    @classmethod
    def get(cls) -> "ARIABrain":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def set_skill_context(self, context: str, ttl: int = 1800):
        """Set a temporary skill context that augments (not replaces) the system prompt.
        Used by tutor mode, research mode, etc. Auto-expires after ttl seconds."""
        self._skill_context = context
        self._skill_context_expires = time.time() + ttl
        log.info(f"[BRAIN] Skill context set (TTL: {ttl}s, {len(context)} chars)")

    def clear_skill_context(self):
        """Clear any active skill context."""
        self._skill_context = None
        self._skill_context_expires = 0.0
        log.info("[BRAIN] Skill context cleared")

    def get_active_skill_context(self) -> str | None:
        """Get current skill context, or None if expired."""
        if self._skill_context and time.time() < self._skill_context_expires:
            return self._skill_context
        if self._skill_context:
            log.info("[BRAIN] Skill context expired, clearing")
            self._skill_context = None
        return None

    def _ensure_init(self):
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            sys.path.insert(0, str(ARIA_DIR))
            try:
                from openai import AsyncOpenAI
                from core.memory import ConversationMemory
                from core.agent_loop import AgentLoop
                from core.context_builder import build_prompt

                # Build dynamic telegram prompt
                telegram_prompt = build_prompt(channel="telegram")

                self._llm = AsyncOpenAI(api_key="ollama", base_url=f"{OLLAMA_URL}/v1")
                self._memory = ConversationMemory(
                    system_prompt=telegram_prompt, max_messages=60, max_message_len=4000
                )
                self._agent = AgentLoop(self._llm, OLLAMA_MODEL_TELEGRAM, self._memory)
                self._initialized = True
                log.info(f"✅ ARIABrain ready (Telegram={OLLAMA_MODEL_TELEGRAM})")
            except Exception as e:
                log.error(f"Brain init failed: {e}")
                raise

    def touch_activity(self):
        self._last_activity = time.time()

    def is_recently_active(self, window_seconds: int = 1800) -> bool:
        return (time.time() - self._last_activity) < window_seconds

    def _push_history(self, role: str, content: str):
        self._shared_history.append({"role": role, "content": content})
        if len(self._shared_history) > 40:
            self._shared_history = self._shared_history[-30:]

    async def process(self, text: str, source: str = "voice") -> str:
        if source in ("voice", "telegram"):
            self.touch_activity()

        # ─── Tutor commands (natural language) ─────────────────────
        text_lower = text.lower().strip()

        TEACH_TRIGGERS = [
            "teach me",
            "each me",
            "start teaching",
            "padha",
            "padhai",
            "sikha",
            "study karte",
            "tutor on",
            "teaching mode",
            "start tutor",
            "teach unit",
            "each unit",
        ]
        VIVA_TRIGGERS = ["viva", "quiz me", "test me", "drill me", "viva time"]
        STOP_TRIGGERS = [
            "stop teaching",
            "stop tutor",
            "exit tutor",
            "tutor stop",
            "bas kar",
            "ruk ja",
            "padhai band",
            "enough teaching",
        ]
        LIST_TRIGGERS = ["what files", "kaunsi files", "list files", "study files"]

        if any(s in text_lower for s in STOP_TRIGGERS):
            self.clear_skill_context()
            try:
                os.remove("/tmp/aria_tutor_mode.txt")
            except OSError:
                pass
            return "Teaching mode off. Back to normal! 👍"

        if any(s in text_lower for s in LIST_TRIGGERS):
            try:
                from skills.tutor_agent import handle_tutor_tool

                return handle_tutor_tool({"action": "list"})
            except Exception as e:
                return f"Could not list files: {e}"

        if any(s in text_lower for s in VIVA_TRIGGERS):
            try:
                from skills.tutor_agent import handle_tutor_tool

                return handle_tutor_tool({"action": "start", "mode": "viva"})
            except Exception as e:
                return f"Could not start viva: {e}"

        if any(s in text_lower for s in TEACH_TRIGGERS):
            try:
                from skills.tutor_agent import handle_tutor_tool, find_file
                import re

                # Extract what comes after "teach me" / "padha" etc
                remainder = text_lower
                for trigger in TEACH_TRIGGERS:
                    if trigger in remainder:
                        remainder = remainder.split(trigger, 1)[1].strip()
                        break

                # Try to find a file from the remainder
                source = None
                if remainder:
                    # "unit 1" → "unit1", "unit 2" → "unit2" etc
                    normalized = re.sub(r"(\w+)\s+(\d+)", r"\1\2", remainder).strip()
                    # Try exact match first, then fuzzy
                    for attempt in [normalized, remainder]:
                        found = find_file(attempt)
                        if found:
                            source = str(found)
                            break
                        # Try with common extensions
                        for ext in [".docx", ".pdf", ".pptx", ".txt", ".md"]:
                            found = find_file(attempt + ext)
                            if found:
                                source = str(found)
                                break
                        if source:
                            break

                if source:
                    return handle_tutor_tool({"action": "start", "source": source})
                else:
                    return handle_tutor_tool({"action": "start"})
            except Exception as e:
                return f"Could not start teaching: {e}"

        if source == "voice":
            try:
                skill_ctx = self.get_active_skill_context()
                reply = await asyncio.wait_for(
                    _voice_process(text, self._shared_history, skill_context=skill_ctx),
                    timeout=50,
                )
                self._push_history("user", text)
                self._push_history("assistant", reply)

                # v11: Extract facts from conversation (async, best-effort).
                # Hard 8s cap because the instructor-backed extractor can hang
                # on qwen3.5 when the model emits a thinking-only response.
                try:
                    from core.structured_output import structured

                    facts = await asyncio.wait_for(
                        asyncio.to_thread(
                            structured.extract_facts,
                            f"User: {text}\nAssistant: {reply}",
                        ),
                        timeout=18.0,
                    )
                    if facts and facts.facts:
                        from core.knowledge_graph import knowledge

                        for f in facts.facts:
                            knowledge.add_edge(f.subject, f.relation, f.object)
                        log.debug(f"[BRAIN] Extracted {len(facts.facts)} facts")
                except asyncio.TimeoutError:
                    log.debug("[BRAIN] (voice) fact extractor timed out — skipped")
                except Exception:
                    pass  # Non-critical

                # v12 Phase V — fire-and-forget Mem0 harvest (best-effort)
                try:
                    from core.mem0_memory import harvest_turn

                    harvest_turn(text, reply)
                except Exception:
                    pass

                return reply
            except asyncio.TimeoutError:
                return "That took too long. Please try again."
            except Exception as e:
                log.error(f"Voice error: {e}", exc_info=True)
                return "I ran into an error."

        elif source == "heartbeat":
            try:
                return await asyncio.wait_for(_voice_process(text, []), timeout=25)
            except Exception:
                return "SILENT"

        else:  # telegram
            self._ensure_init()
            self._agent.memory.push("user", text)
            try:
                log.info("[BRAIN] (telegram) entering agent.run() ...")
                result = await asyncio.wait_for(self._agent.run(), timeout=120)
                log.info(f"[BRAIN] (telegram) agent.run() returned: {result[:120]!r}")
                if result:
                    self._agent.memory.push("assistant", result)
                    self._push_history("user", text)
                    self._push_history("assistant", result)
                    log.info("[BRAIN] (telegram) loop done; entering fact extractor")

                    # v11 Task 6: Per-turn fact harvester for telegram path.
                    # Idempotent — knowledge_graph.add_edge upserts on conflict.
                    # The instructor-backed extractor can hang on qwen3.5 when
                    # the model emits a thinking-only response, so we cap it
                    # hard at 8s and fail open.
                    try:
                        from core.structured_output import structured
                        from core.knowledge_graph import knowledge

                        facts = await asyncio.wait_for(
                            asyncio.to_thread(
                                structured.extract_facts,
                                f"User: {text}\nAssistant: {result}",
                            ),
                            timeout=18.0,
                        )
                        log.info(
                            f"[BRAIN] (telegram) fact extractor returned: {facts!r}"
                        )
                        if facts and facts.facts:
                            for f in facts.facts:
                                knowledge.add_edge(f.subject, f.relation, f.object)
                            log.debug(
                                f"[BRAIN] (telegram) Extracted {len(facts.facts)} facts"
                            )
                    except asyncio.TimeoutError:
                        log.info(
                            "[BRAIN] (telegram) fact extractor timed out — skipped"
                        )
                    except Exception as e:
                        log.info(f"[BRAIN] (telegram) fact extractor exc: {e!r}")

                    # v12 Phase V — fire-and-forget Mem0 harvest
                    try:
                        from core.mem0_memory import harvest_turn

                        harvest_turn(text, result)
                    except Exception:
                        pass
                return result or ""
            except asyncio.TimeoutError:
                self._agent._is_running = False
                return "Request timed out."
            except Exception as e:
                log.error(f"Telegram error: {e}")
                return f"Error: {e}"

    def process_sync(self, text: str, source: str = "voice") -> str:
        try:
            asyncio.get_running_loop()
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(
                    lambda: asyncio.run(self.process(text, source))
                ).result(timeout=55)
        except RuntimeError:
            return asyncio.run(self.process(text, source))


# ─── LLM Keepalive Pinger ─────────────────────────────────────────────────────


async def _keepalive_loop():
    """Ping Ollama periodically so the runner never unloads from VRAM.

    Routes the ping through ``core/ollama_client.ollama.chat`` so it uses
    the canonical ``num_ctx`` / ``num_gpu`` / ``keep_alive`` set. A ping
    with mismatched options would itself trigger a runner reload — the
    very thing this loop is meant to prevent.
    """
    while True:
        await asyncio.sleep(15 * 60)
        try:
            from core.ollama_client import ollama as _ollama

            await asyncio.to_thread(
                _ollama.chat,
                "ping",
                max_tokens=1,
                temperature=0.0,
                timeout=15,
                keep_alive="24h",
            )
            log.debug("🔥 LLM keepalive ping sent")
        except Exception as e:
            log.warning(f"Keepalive ping failed: {e}")


def start_keepalive():
    """Start keepalive loop in current event loop."""
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_keepalive_loop())
        log.info("🔥 LLM keepalive started")
    except RuntimeError:
        pass
