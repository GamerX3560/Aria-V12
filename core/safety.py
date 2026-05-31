"""
ARIA v8.1 — Command Safety Gates
Detects and blocks potentially destructive commands before execution.

Extracted patterns from Claude Code:
- tools/PowerShellTool/destructiveCommandWarning.ts
- tools/PowerShellTool/gitSafety.ts
- tools/PowerShellTool/pathValidation.ts

Three severity levels:
- BLOCK:  Never allow (e.g. rm -rf /, fork bombs)
- WARN:   Allow but flag to user (e.g. git push --force)
- SAFE:   No intervention needed
"""

import re
import logging
from typing import Tuple

log = logging.getLogger("ARIA.safety")


# ─── Severity Levels ─────────────────────────────────────
BLOCK = "BLOCK"  # Hard block, never execute
WARN = "WARN"  # Execute but warn the user
SAFE = "SAFE"  # No safety concern

# ─── BLOCK: Catastrophic commands that should NEVER run ──
BLOCK_PATTERNS = [
    # Filesystem destruction
    (r"\brm\s+-rf\s+/\s*$", "🚫 rm -rf / — would destroy the entire filesystem"),
    (r"\brm\s+-rf\s+/\*", "🚫 rm -rf /* — would destroy the entire filesystem"),
    (r"\brm\s+-rf\s+~\s*$", "🚫 rm -rf ~ — would destroy your entire home directory"),
    (r"\brm\s+-rf\s+\$HOME\b", "🚫 rm -rf $HOME — would destroy your home directory"),
    (r"\brm\s+-rf\s+\.\s*$", "🚫 rm -rf . — would destroy the current directory tree"),
    # Disk overwrite
    (r"\bdd\s+.*of=/dev/[sh]d[a-z]\b", "🚫 dd to raw disk — would overwrite disk"),
    (r"\bmkfs\b", "🚫 mkfs — would format a filesystem"),
    # Fork bomb
    (r":\(\)\{.*\};:", "🚫 Fork bomb detected"),
    (r"\bfork\s*bomb\b", "🚫 Fork bomb detected"),
    # Privilege escalation abuse
    (r"\bchmod\s+-R\s+777\s+/\s*$", "🚫 chmod 777 / — would open entire filesystem"),
    (
        r"\bchown\s+-R\s+.*\s+/\s*$",
        "🚫 chown / — would change ownership of entire filesystem",
    ),
    # Remote code execution
    (
        r"\bcurl\b.*\|\s*(?:sudo\s+)?bash",
        "🚫 Piping curl to bash — remote code execution risk",
    ),
    (
        r"\bwget\b.*\|\s*(?:sudo\s+)?bash",
        "🚫 Piping wget to bash — remote code execution risk",
    ),
    (
        r"\bcurl\b.*\|\s*(?:sudo\s+)?sh\b",
        "🚫 Piping curl to sh — remote code execution risk",
    ),
    # Database destruction
    (r"\bDROP\s+DATABASE\b", "🚫 DROP DATABASE — would destroy a database"),
    (r"\bDROP\s+TABLE\b.*;\s*$", "🚫 DROP TABLE — would destroy data"),
    # System kill
    (r"\bkill\s+-9\s+-1\b", "🚫 kill -9 -1 — would kill all processes"),
    (r"\bkillall\s+-9\s+\*", "🚫 killall -9 * — would kill all processes"),
]

# ─── WARN: Dangerous but sometimes intentional ──────────
WARN_PATTERNS = [
    # Git force operations
    (
        r"\bgit\s+push\s+.*--force\b",
        "⚠️ git push --force — will overwrite remote history",
    ),
    (r"\bgit\s+push\s+-f\b", "⚠️ git push -f — will overwrite remote history"),
    (
        r"\bgit\s+reset\s+--hard\b",
        "⚠️ git reset --hard — will discard all uncommitted changes",
    ),
    (
        r"\bgit\s+clean\s+-fd\b",
        "⚠️ git clean -fd — will delete untracked files permanently",
    ),
    (r"\bgit\s+checkout\s+--\s+\.", "⚠️ git checkout -- . — will discard all changes"),
    (r"\bgit\s+rebase\s+.*--force\b", "⚠️ Force rebase — will rewrite history"),
    # Recursive delete in user dirs
    (r"\brm\s+-rf\s", "⚠️ Recursive delete detected — verify target path"),
    (r"\brm\s+-r\b", "⚠️ Recursive delete — verify target path"),
    # System package operations
    (r"\bpacman\s+-Rns\b", "⚠️ Removing system packages with dependencies"),
    (r"\bapt\s+purge\b", "⚠️ Purging packages removes config files too"),
    (r"\bsudo\s+pacman\s+-Syu\b", "⚠️ Full system upgrade — may break packages"),
    # Service/system manipulation
    (
        r"\bsystemctl\s+(?:stop|disable|mask)\s+(?!ollama|aria)",
        "⚠️ Stopping/disabling a system service",
    ),
    (r"\bshutdown\b", "⚠️ System shutdown command"),
    (r"\breboot\b", "⚠️ System reboot command"),
    # Network
    (r"\biptables\s+-F\b", "⚠️ Flushing firewall rules"),
    (r"\bufw\s+disable\b", "⚠️ Disabling firewall"),
    # Docker
    (
        r"\bdocker\s+system\s+prune\s+-a\b",
        "⚠️ Docker prune -a — removes ALL unused data",
    ),
    (r"\bdocker\s+rm\s+-f\b", "⚠️ Force removing Docker containers"),
]

# ─── Read-Only commands (safe for parallel execution) ────
READ_ONLY_PATTERNS = [
    r"^\s*(?:cat|head|tail|less|more|wc|file|stat)\s",
    r"^\s*(?:ls|ll|dir|tree|find|locate)\s",
    r"^\s*(?:grep|rg|ag|ack|fgrep)\s",
    r"^\s*(?:echo|printf|date|cal|uptime)\b",
    r"^\s*(?:whoami|hostname|uname|id|groups)\b",
    r"^\s*(?:df|du|free|top\s-bn1|ps\s|pgrep|lsblk|lscpu)\b",
    r"^\s*(?:which|whereis|type|command\s-v)\s",
    r"^\s*(?:git\s+(?:log|status|diff|show|branch)|git\s+ls)\b",
    r"^\s*python3?\s+-c\s+['\"].*(?:print|import|open\(.+,\s*['\"]r)",  # read-only python
    r"^\s*(?:curl\s+-s|wget\s+-q)\s.*(?:-o\s/dev/null|-I\b)",  # curl/wget HEAD/check
    r"^\s*(?:jq|yq|python3?\s+-m\s+json\.tool)\b",
    r"^\s*(?:ip\s+(?:addr|link|route)|ss\s|netstat)\b",
]


def check_command_safety(command: str) -> Tuple[str, str]:
    """
    Check a command for safety concerns.

    Returns:
        Tuple of (severity, message) where severity is BLOCK, WARN, or SAFE.
    """
    command = command.strip()
    if not command:
        return SAFE, ""

    # Check BLOCK patterns first
    for pattern, message in BLOCK_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            log.warning(f"[SAFETY] BLOCKED: {command[:80]} — {message}")
            return BLOCK, message

    # Check WARN patterns
    warnings = []
    for pattern, message in WARN_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            warnings.append(message)

    if warnings:
        full_msg = "\n".join(warnings)
        log.info(f"[SAFETY] WARNING: {command[:80]}")
        return WARN, full_msg

    return SAFE, ""


def is_read_only(command: str) -> bool:
    """
    Determine if a command is read-only (safe for parallel execution).

    Used by the concurrent tool orchestrator to decide whether
    commands can run simultaneously without race conditions.
    """
    command = command.strip()
    if not command:
        return True

    # Multi-command chains are NOT read-only
    if "&&" in command or "||" in command or ";" in command:
        # Check each sub-command
        parts = re.split(r"\s*(?:&&|\|\||;)\s*", command)
        return all(is_read_only(part) for part in parts)

    # Pipe chains: check if final command writes
    if "|" in command:
        parts = command.split("|")
        last_cmd = parts[-1].strip()
        # If the last command writes to a file, it's not read-only
        if re.search(r">\s*\S", last_cmd) or re.search(r"tee\s", last_cmd):
            return False
        # Otherwise, pipe chains of read commands are read-only
        return all(is_read_only(part.strip()) for part in parts)

    # Redirect to file = write operation
    if re.search(r"[^2]>\s*\S", command):
        return False

    # Check against read-only patterns
    for pattern in READ_ONLY_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            return True

    # Default: assume NOT read-only (conservative)
    return False


def format_safety_warning(severity: str, message: str, command: str) -> str:
    """Format a safety warning for display to the user."""
    if severity == BLOCK:
        return (
            f"🛑 **COMMAND BLOCKED**\n"
            f"```\n{command[:200]}\n```\n"
            f"{message}\n"
            f"This command was blocked by ARIA's safety system. "
            f"If you really need to run this, do it manually."
        )
    elif severity == WARN:
        return (
            f"⚠️ **SAFETY WARNING**\n"
            f"```\n{command[:200]}\n```\n"
            f"{message}\n"
            f"Proceeding with execution. Use caution."
        )
    return ""
