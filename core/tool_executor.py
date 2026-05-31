"""
ARIA v8.1 — Tool Executor with Concurrent Orchestration
Safe, multi-language code execution engine with:
- Read/write batching (Claude Code pattern: toolOrchestration.ts)
- Concurrent execution of read-only tools
- Serial execution of write tools
- Destructive command safety gates
- Escalating timeouts
- Background process tracking

Architecture:
  1. Command arrives → safety check (BLOCK/WARN/SAFE)
  2. Classify as read-only or write
  3. Read-only batch → asyncio.gather() for parallel execution
  4. Write commands → serial execution with safety warnings
"""

import os
import re
import asyncio
import subprocess
import logging
from typing import List, Tuple

from core.safety import (
    check_command_safety,
    is_read_only,
    format_safety_warning,
    BLOCK,
    WARN,
)

log = logging.getLogger("ARIA.executor")

# GUI apps that must run in background
BG_APPS = frozenset(
    [
        "firefox",
        "brave",
        "code",
        "spotify",
        "missioncenter",
        "vlc",
        "mpv",
        "discord",
        "telegram-desktop",
        "obs",
        "gimp",
        "blender",
        "libreoffice",
        "thunar",
        "nautilus",
        "kitty",
        "alacritty",
        "wezterm",
        "scrcpy",
    ]
)

# Timeout tiers (seconds) based on command characteristics
TIMEOUT_FAST = 30
TIMEOUT_MEDIUM = 60
TIMEOUT_LONG = 120

# Max concurrent read-only commands
MAX_READ_CONCURRENCY = 8


def classify_timeout(code: str) -> int:
    """Determine appropriate timeout based on command type."""
    code_lower = code.lower()
    if any(
        kw in code_lower
        for kw in [
            "pip install",
            "npm install",
            "cargo build",
            "make",
            "cmake",
            "git clone",
            "wget",
            "curl -o",
            "apt",
            "pacman",
            "yay",
        ]
    ):
        return TIMEOUT_LONG
    if any(
        kw in code_lower
        for kw in ["python3", "node", "find /", "grep -r", "rg ", "du -"]
    ):
        return TIMEOUT_MEDIUM
    return TIMEOUT_FAST


def get_wayland_env() -> dict:
    """Build environment dict with display server variables."""
    uid = os.getuid()
    env = {
        **os.environ,
        "DISPLAY": ":0",
        "WAYLAND_DISPLAY": "wayland-1",
        "XDG_RUNTIME_DIR": f"/run/user/{uid}",
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{uid}/bus",
    }
    try:
        hypr_dir = f"/run/user/{uid}/hypr"
        if os.path.exists(hypr_dir):
            instances = os.listdir(hypr_dir)
            if instances:
                env["HYPRLAND_INSTANCE_SIGNATURE"] = instances[0]
    except Exception:
        pass
    return env


def extract_code_blocks(text: str) -> list:
    """Extract all fenced code blocks (```bash, ```python, etc.)."""
    pattern = r"```(?:bash|shell|sh|python|python3|js|javascript|node)?\s*\n(.*?)```"
    return re.findall(pattern, text, re.DOTALL)


def detect_language(text: str) -> str:
    """Detect the language tag from a code block header."""
    match = re.search(
        r"```(bash|shell|sh|python|python3|js|javascript|node)\s*\n", text
    )
    if match:
        lang = match.group(1).lower()
        if lang in ("python", "python3"):
            return "python"
        if lang in ("js", "javascript", "node"):
            return "node"
    return "bash"


# ─── Single Command Execution ────────────────────────────


def execute(
    code: str, timeout: int = None, truncate: int = 2000, verify: bool = True
) -> str:
    """
    Execute a single code block safely with safety checks and post-execution verification.

    Args:
        code: The code string to execute.
        timeout: Override timeout in seconds.
        truncate: Max output characters to return.
        verify: If True, run post-execution verification (anti-hallucination).

    Returns:
        Execution output string (verified observation if verify=True).
    """
    code = code.strip()
    if not code:
        return ""

    # Safety gate check
    severity, safety_msg = check_command_safety(code)
    if severity == BLOCK:
        return format_safety_warning(BLOCK, safety_msg, code)

    warning_prefix = ""
    if severity == WARN:
        warning_prefix = format_safety_warning(WARN, safety_msg, code) + "\n\n"
        log.warning(f"[SAFETY] Executing with warning: {code[:80]}")

    if timeout is None:
        timeout = classify_timeout(code)

    # Auto-background GUI apps
    original_code = code
    first_word = code.split()[0].lower() if code.split() else ""
    if first_word in BG_APPS and not code.rstrip().endswith("&"):
        code = f"{code} &"

    env = get_wayland_env()
    exec_start = __import__("time").monotonic()

    try:
        result = subprocess.run(
            code,
            shell=True,
            executable="/bin/bash",
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        exec_time = __import__("time").monotonic() - exec_start
        stdout = result.stdout.strip()
        stderr = result.stderr.strip()

        if result.returncode != 0:
            output = (
                stdout + f"\nERROR (exit {result.returncode}): {stderr}"
                if stderr
                else stdout
            )
        elif stderr and (
            "command not found" in stderr.lower() or "no such" in stderr.lower()
        ):
            output = stdout + f"\nWARNING: {stderr}"
        else:
            output = stdout

        if not output:
            output = "(executed successfully, no output)"

        # ── POST-EXECUTION VERIFICATION (Anti-Hallucination) ──────────
        verified_ok = result.returncode == 0
        verification_detail = ""
        if verify:
            try:
                from core.verification import verifier

                verified = verifier.verify_command(
                    original_code,
                    output,
                    exit_code=result.returncode,
                    execution_time=exec_time,
                )
                # Use the verified observation instead of raw output
                output = verified.observation
                verified_ok = bool(verified.verified)
                verification_detail = (verified.verification_detail or "")[:200]
                if not verified.verified and verified.status.value == "failed":
                    log.warning(
                        f"[VERIFY] Command NOT verified: {original_code[:60]} — "
                        f"{verified.verification_detail[:100]}"
                    )
            except Exception as ve:
                log.debug(f"[VERIFY] Verification skipped: {ve}")

        # v11 Task 24: capture every tool failure into exec_history with the
        # full grounding context so DSPy / GEPA / diagnostics can mine it.
        try:
            from core.exec_history import log_execution

            log_execution(
                command=original_code,
                observation=(output or "")[:300],
                success=verified_ok,
                context=(
                    f"tool_executor exit={result.returncode} "
                    f"elapsed_s={exec_time:.2f} verify={verification_detail}"
                )[:200],
            )
        except Exception as he:
            log.debug(f"[HISTORY] log skipped: {he}")

        if len(output) > truncate:
            output = output[:truncate] + f"\n... (truncated, {len(output)} total chars)"

        return warning_prefix + output

    except subprocess.TimeoutExpired:
        msg = (
            f"ERROR: Command timed out after {timeout}s. "
            "Try running in background with '&'."
        )
        try:
            from core.exec_history import log_execution

            log_execution(
                command=original_code,
                observation=msg[:300],
                success=False,
                context=f"tool_executor timeout={timeout}s",
            )
        except Exception:
            pass
        return msg
    except Exception as e:
        msg = f"ERROR: Execution failed: {e}"
        try:
            from core.exec_history import log_execution

            log_execution(
                command=original_code,
                observation=msg[:300],
                success=False,
                context=f"tool_executor exception={type(e).__name__}",
            )
        except Exception:
            pass
        return msg


# ─── Concurrent Batch Execution ──────────────────────────


async def execute_async(code: str, timeout: int = None, truncate: int = 2000) -> str:
    """Async wrapper around execute() for concurrent scheduling."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, lambda: execute(code, timeout, truncate))


async def execute_batch(
    commands: List[str], truncate: int = 2000
) -> List[Tuple[str, str]]:
    """
    Execute a batch of commands with intelligent concurrency.

    Partitions commands into read-only and write batches:
    - Read-only commands run concurrently (up to MAX_READ_CONCURRENCY)
    - Write commands run serially (order preserved)

    This is the Claude Code toolOrchestration pattern adapted for ARIA.

    Args:
        commands: List of command strings to execute.
        truncate: Max output chars per command.

    Returns:
        List of (command, output) tuples in order.
    """
    if not commands:
        return []

    # Partition into batches
    batches = _partition_commands(commands)
    results = []

    for batch_type, batch_cmds in batches:
        if batch_type == "read":
            # Run read-only batch concurrently
            log.info(
                f"[BATCH] Running {len(batch_cmds)} read-only commands concurrently"
            )
            sem = asyncio.Semaphore(MAX_READ_CONCURRENCY)

            async def run_with_sem(cmd):
                async with sem:
                    return cmd, await execute_async(cmd, truncate=truncate)

            batch_results = await asyncio.gather(
                *(run_with_sem(cmd) for cmd in batch_cmds)
            )
            results.extend(batch_results)
        else:
            # Run write batch serially
            log.info(f"[BATCH] Running {len(batch_cmds)} write commands serially")
            for cmd in batch_cmds:
                output = await execute_async(cmd, truncate=truncate)
                results.append((cmd, output))

    return results


def _partition_commands(commands: List[str]) -> List[Tuple[str, List[str]]]:
    """
    Partition commands into read-only and write batches.

    Groups consecutive read-only commands together for concurrent execution.
    Write commands form their own single-item batches.

    Example:
      [ls, cat, echo, mkdir, ls, cat]
      → [("read", [ls, cat, echo]), ("write", [mkdir]), ("read", [ls, cat])]
    """
    batches = []
    current_type = None
    current_batch = []

    for cmd in commands:
        cmd_type = "read" if is_read_only(cmd) else "write"

        if cmd_type != current_type:
            if current_batch:
                batches.append((current_type, current_batch))
            current_type = cmd_type
            current_batch = [cmd]
        else:
            if cmd_type == "write":
                # Each write command is its own batch (serial)
                if current_batch:
                    batches.append((current_type, current_batch))
                current_batch = [cmd]
            else:
                current_batch.append(cmd)

    if current_batch:
        batches.append((current_type, current_batch))

    return batches


# ─── Legacy compatibility ────────────────────────────────
# These match the old API so router.py doesn't need changes
is_command_safe = lambda code: check_command_safety(code)[0] != BLOCK
