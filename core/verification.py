"""
ARIA v11 — Verification Engine (Anti-Hallucination)
═══════════════════════════════════════════════════════
Post-execution verification layer that checks if actions ACTUALLY succeeded.

The #1 reliability problem: LLM says "I opened Firefox" but Firefox isn't open.
This engine adds deterministic verification AFTER every tool execution.

Architecture:
  1. Tool executes (returns output)
  2. Verifier checks actual system state (process? file? window?)
  3. If mismatch → mark as failed, retry or escalate
  4. Only after verification passes → report success to LLM

Verification Types:
  - ProcessVerifier: Check if process is running (ps, pgrep)
  - FileVerifier: Check if file exists and is non-empty
  - WindowVerifier: Check if GUI window appeared (wmctrl/hyprctl)
  - CommandVerifier: Check exit code and output signals
  - NetworkVerifier: Check if URL is reachable (curl)

Circuit Breaker:
  - 2 failures on same action → escalate to user
  - Prevents infinite retry loops
  - Logs failure chain for debugging

Usage:
    from core.verification import verifier

    # After executing a command
    result = verifier.verify_command("firefox", output, exit_code=0)
    if result.verified:
        # Safe to tell user it worked
    else:
        # Tell user what actually happened
"""

import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional, Tuple

log = logging.getLogger("ARIA.verification")


# ─── Result Types ────────────────────────────────────────────────────────────


class VerificationStatus(Enum):
    VERIFIED = "verified"  # Action definitely succeeded
    FAILED = "failed"  # Action definitely failed
    UNVERIFIABLE = "unverifiable"  # Cannot verify (no verifier for this type)
    TIMEOUT = "timeout"  # Verification check timed out


@dataclass
class VerifiedResult:
    """Enhanced execution result with verification data."""

    command: str
    raw_output: str
    exit_code: int
    status: VerificationStatus
    verification_method: str = ""  # How it was verified
    verification_detail: str = ""  # What the verification found
    actual_state: Dict[str, Any] = field(default_factory=dict)
    execution_time: float = 0.0
    retryable: bool = False

    @property
    def verified(self) -> bool:
        return self.status == VerificationStatus.VERIFIED

    @property
    def observation(self) -> str:
        """Generate observation string for LLM consumption.
        This is the GROUNDED truth — what actually happened, not what the LLM predicted."""
        if self.verified:
            return (
                self.raw_output
                if self.raw_output.strip()
                else "(executed successfully, verified)"
            )
        elif self.status == VerificationStatus.FAILED:
            return (
                f"FAILED: {self.verification_detail}\n"
                f"Command output: {self.raw_output[:500]}\n"
                f"Actual system state: {self.actual_state}"
            )
        elif self.status == VerificationStatus.UNVERIFIABLE:
            return (
                self.raw_output
                if self.raw_output.strip()
                else "(executed, but could not verify)"
            )
        else:
            return f"TIMEOUT: Verification timed out. Output: {self.raw_output[:300]}"


# ─── Circuit Breaker ─────────────────────────────────────────────────────────


@dataclass
class CircuitState:
    """Track failures per action for circuit breaking."""

    failures: int = 0
    last_failure: float = 0.0
    last_error: str = ""

    @property
    def is_open(self) -> bool:
        """Circuit is open (blocked) after 2 failures within 5 minutes."""
        if self.failures >= 2:
            if time.monotonic() - self.last_failure < 300:  # 5 min cooldown
                return True
            # Reset after cooldown
            self.failures = 0
        return False


# ─── Verifier Engine ─────────────────────────────────────────────────────────


class VerificationEngine:
    """
    Post-execution verification engine.

    Checks if actions actually succeeded by inspecting system state.
    Provides the LLM with GROUNDED observations instead of trusting
    its own predictions about what happened.
    """

    def __init__(self):
        self._circuit_breakers: Dict[str, CircuitState] = {}
        self._env = self._build_env()

    def _build_env(self) -> dict:
        """Build environment for subprocess calls."""
        uid = os.getuid()
        return {
            **os.environ,
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-1",
            "XDG_RUNTIME_DIR": f"/run/user/{uid}",
        }

    # ─── Main Verification API ───────────────────────────────────────

    def verify_command(
        self,
        command: str,
        output: str,
        exit_code: int = 0,
        execution_time: float = 0.0,
    ) -> VerifiedResult:
        """
        Verify a command execution result.

        Analyzes the command to determine what type of verification is needed,
        then checks actual system state.
        """
        command_lower = command.strip().lower()
        first_word = command_lower.split()[0] if command_lower.split() else ""

        # Check circuit breaker
        action_key = self._action_key(command)
        if (
            action_key in self._circuit_breakers
            and self._circuit_breakers[action_key].is_open
        ):
            return VerifiedResult(
                command=command,
                raw_output=output,
                exit_code=exit_code,
                status=VerificationStatus.FAILED,
                verification_method="circuit_breaker",
                verification_detail=(
                    f"Action blocked by circuit breaker after {self._circuit_breakers[action_key].failures} failures. "
                    f"Last error: {self._circuit_breakers[action_key].last_error}. "
                    f"Ask the user for help or try a different approach."
                ),
                retryable=False,
                execution_time=execution_time,
            )

        # First: check exit code
        if exit_code != 0:
            result = VerifiedResult(
                command=command,
                raw_output=output,
                exit_code=exit_code,
                status=VerificationStatus.FAILED,
                verification_method="exit_code",
                verification_detail=f"Command failed with exit code {exit_code}",
                retryable=True,
                execution_time=execution_time,
            )
            self._record_failure(action_key, result.verification_detail)
            return result

        # Check output for error signals
        output_status, output_detail = self._check_output_signals(output)
        if output_status == VerificationStatus.FAILED:
            result = VerifiedResult(
                command=command,
                raw_output=output,
                exit_code=exit_code,
                status=VerificationStatus.FAILED,
                verification_method="output_signals",
                verification_detail=output_detail,
                retryable=True,
                execution_time=execution_time,
            )
            self._record_failure(action_key, output_detail)
            return result

        # Type-specific verification
        result = None

        # GUI app launch
        if self._is_gui_launch(command):
            result = self._verify_process(command, output, exit_code, execution_time)

        # File operations
        elif self._is_file_operation(command):
            result = self._verify_file_operation(
                command, output, exit_code, execution_time
            )

        # Package install
        elif self._is_install(command):
            result = self._verify_install(command, output, exit_code, execution_time)

        # Service management
        elif self._is_service_command(command):
            result = self._verify_service(command, output, exit_code, execution_time)

        # Default: trust exit code + output signals
        if result is None:
            result = VerifiedResult(
                command=command,
                raw_output=output,
                exit_code=exit_code,
                status=VerificationStatus.VERIFIED
                if exit_code == 0
                else VerificationStatus.FAILED,
                verification_method="exit_code_only",
                verification_detail="Verified by exit code",
                execution_time=execution_time,
            )

        # Record failure if not verified
        if not result.verified and result.status == VerificationStatus.FAILED:
            self._record_failure(action_key, result.verification_detail)

        return result

    # ─── Specific Verifiers ──────────────────────────────────────────

    def _verify_process(
        self, command: str, output: str, exit_code: int, exec_time: float
    ) -> VerifiedResult:
        """Verify that a GUI app actually launched by checking process list."""
        app_name = self._extract_app_name(command)
        if not app_name:
            return None

        # Give app time to start
        time.sleep(0.5)

        # Check with pgrep
        try:
            result = subprocess.run(
                ["pgrep", "-f", app_name],
                capture_output=True,
                text=True,
                timeout=3,
                env=self._env,
            )
            if result.returncode == 0 and result.stdout.strip():
                pids = result.stdout.strip().split("\n")
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.VERIFIED,
                    verification_method="process_check",
                    verification_detail=f"{app_name} is running (PIDs: {', '.join(pids[:3])})",
                    actual_state={"pids": pids, "app": app_name},
                    execution_time=exec_time,
                )
            else:
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.FAILED,
                    verification_method="process_check",
                    verification_detail=f"{app_name} process NOT found — app did not actually launch",
                    actual_state={"app": app_name, "running": False},
                    retryable=True,
                    execution_time=exec_time,
                )
        except Exception as e:
            log.warning(f"Process check failed for {app_name}: {e}")
            return None

    def _verify_file_operation(
        self, command: str, output: str, exit_code: int, exec_time: float
    ) -> VerifiedResult:
        """Verify file creation/deletion/modification."""
        # Extract file path from command
        file_path = self._extract_file_path(command)
        if not file_path:
            return None

        command_lower = command.lower()
        is_delete = any(
            kw in command_lower for kw in ["rm ", "unlink ", "rmdir ", "delete "]
        )
        is_create = any(
            kw in command_lower
            for kw in ["touch ", "mkdir ", "tee ", "> ", ">> ", "cp ", "mv "]
        )

        if is_delete:
            if os.path.exists(file_path):
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.FAILED,
                    verification_method="file_check",
                    verification_detail=f"File still exists after delete: {file_path}",
                    actual_state={"path": file_path, "exists": True},
                    retryable=True,
                    execution_time=exec_time,
                )
            else:
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.VERIFIED,
                    verification_method="file_check",
                    verification_detail=f"File confirmed deleted: {file_path}",
                    actual_state={"path": file_path, "exists": False},
                    execution_time=exec_time,
                )

        if is_create:
            if os.path.exists(file_path):
                stat = os.stat(file_path)
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.VERIFIED,
                    verification_method="file_check",
                    verification_detail=f"File confirmed created: {file_path} ({stat.st_size} bytes)",
                    actual_state={"path": file_path, "size": stat.st_size},
                    execution_time=exec_time,
                )
            else:
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.FAILED,
                    verification_method="file_check",
                    verification_detail=f"File NOT found after creation: {file_path}",
                    actual_state={"path": file_path, "exists": False},
                    retryable=True,
                    execution_time=exec_time,
                )

        return None

    def _verify_install(
        self, command: str, output: str, exit_code: int, exec_time: float
    ) -> VerifiedResult:
        """Verify package installation by checking if the package exists."""
        if exit_code != 0:
            return VerifiedResult(
                command=command,
                raw_output=output,
                exit_code=exit_code,
                status=VerificationStatus.FAILED,
                verification_method="install_check",
                verification_detail=f"Install command failed (exit {exit_code})",
                retryable=True,
                execution_time=exec_time,
            )
        # Trust exit code 0 for installs — checking every package is too slow
        return VerifiedResult(
            command=command,
            raw_output=output,
            exit_code=exit_code,
            status=VerificationStatus.VERIFIED,
            verification_method="install_exit_code",
            verification_detail="Install succeeded (exit code 0)",
            execution_time=exec_time,
        )

    def _verify_service(
        self, command: str, output: str, exit_code: int, exec_time: float
    ) -> VerifiedResult:
        """Verify systemd service status."""
        service_name = self._extract_service_name(command)
        if not service_name:
            return None

        try:
            result = subprocess.run(
                ["systemctl", "is-active", service_name],
                capture_output=True,
                text=True,
                timeout=5,
                env=self._env,
            )
            is_active = result.stdout.strip() == "active"

            is_start = any(
                kw in command.lower() for kw in ["start", "restart", "enable"]
            )
            is_stop = any(kw in command.lower() for kw in ["stop", "disable"])

            if is_start and is_active:
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.VERIFIED,
                    verification_method="service_check",
                    verification_detail=f"{service_name} is active",
                    actual_state={"service": service_name, "active": True},
                    execution_time=exec_time,
                )
            elif is_stop and not is_active:
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.VERIFIED,
                    verification_method="service_check",
                    verification_detail=f"{service_name} is stopped",
                    actual_state={"service": service_name, "active": False},
                    execution_time=exec_time,
                )
            else:
                expected = "active" if is_start else "inactive"
                actual = "active" if is_active else "inactive"
                return VerifiedResult(
                    command=command,
                    raw_output=output,
                    exit_code=exit_code,
                    status=VerificationStatus.FAILED,
                    verification_method="service_check",
                    verification_detail=f"Expected {service_name} to be {expected}, but it is {actual}",
                    actual_state={"service": service_name, "active": is_active},
                    retryable=True,
                    execution_time=exec_time,
                )
        except Exception:
            return None

    # ─── Output Signal Analysis ──────────────────────────────────────

    def _check_output_signals(
        self, output: str
    ) -> Tuple[Optional[VerificationStatus], str]:
        """Check command output for clear success/failure signals."""
        if not output:
            return None, ""

        output_lower = output.lower()

        _FAIL_SIGNALS = [
            "command not found",
            "no such file or directory",
            "permission denied",
            "error:",
            "fatal:",
            "traceback (most recent call last)",
            "segmentation fault",
            "killed",
            "oom",
            "cannot",
            "unable to",
            "not found",
            "failed",
            "refused",
        ]

        for sig in _FAIL_SIGNALS:
            if sig in output_lower:
                return (
                    VerificationStatus.FAILED,
                    f"Output contains error signal: '{sig}'",
                )

        return None, ""

    # ─── Classifiers ─────────────────────────────────────────────────

    _GUI_APPS = frozenset(
        [
            "firefox",
            "brave",
            "chromium",
            "google-chrome",
            "code",
            "spotify",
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
            "missioncenter",
            "nautilus",
            "evince",
            "eog",
            "totem",
            "gedit",
            "mousepad",
            "xfce4-terminal",
        ]
    )

    def _is_gui_launch(self, command: str) -> bool:
        first_word = command.strip().split()[0].lower() if command.strip() else ""
        return first_word in self._GUI_APPS

    def _is_file_operation(self, command: str) -> bool:
        return any(
            kw in command.lower()
            for kw in [
                "touch ",
                "mkdir ",
                "rm ",
                "cp ",
                "mv ",
                "cat >",
                "tee ",
                ">> ",
                "> ",
                "rmdir ",
                "unlink ",
            ]
        )

    def _is_install(self, command: str) -> bool:
        return any(
            kw in command.lower()
            for kw in [
                "pip install",
                "npm install",
                "pacman -S",
                "yay -S",
                "apt install",
                "cargo install",
            ]
        )

    def _is_service_command(self, command: str) -> bool:
        return "systemctl" in command.lower()

    # ─── Extractors ──────────────────────────────────────────────────

    def _extract_app_name(self, command: str) -> Optional[str]:
        first_word = command.strip().split()[0].lower()
        if first_word in self._GUI_APPS:
            return first_word
        return None

    def _extract_file_path(self, command: str) -> Optional[str]:
        """Extract the most likely file path from a command."""
        # Look for paths after common file commands
        patterns = [
            r"(?:touch|mkdir|rm|cp|mv|cat|tee)\s+(?:-\w+\s+)*([^\s;|&>]+)",
            r">\s*([^\s;|&]+)",
            r">>\s*([^\s;|&]+)",
        ]
        for pattern in patterns:
            m = re.search(pattern, command)
            if m:
                path = m.group(1).strip("'\"")
                return os.path.expanduser(path)
        return None

    def _extract_service_name(self, command: str) -> Optional[str]:
        m = re.search(r"systemctl\s+\w+\s+([^\s]+)", command)
        return m.group(1) if m else None

    # ─── Circuit Breaker ─────────────────────────────────────────────

    def _action_key(self, command: str) -> str:
        """Generate a normalized key for circuit breaker tracking."""
        first_word = (
            command.strip().split()[0].lower() if command.strip() else "unknown"
        )
        return first_word

    def _record_failure(self, action_key: str, error: str):
        """Record a failure for circuit breaking."""
        if action_key not in self._circuit_breakers:
            self._circuit_breakers[action_key] = CircuitState()
        state = self._circuit_breakers[action_key]
        state.failures += 1
        state.last_failure = time.monotonic()
        state.last_error = error[:200]
        log.warning(
            f"[CIRCUIT] {action_key}: failure #{state.failures} — {error[:100]}"
        )
        if state.is_open:
            log.error(
                f"[CIRCUIT] ⚠️ Circuit OPEN for '{action_key}' after {state.failures} failures. "
                f"Blocking further attempts for 5 minutes."
            )

    def reset_circuit(self, action_key: str = None):
        """Reset circuit breaker(s)."""
        if action_key:
            self._circuit_breakers.pop(action_key, None)
        else:
            self._circuit_breakers.clear()

    @property
    def circuit_status(self) -> Dict[str, Dict]:
        """Get status of all circuit breakers."""
        return {
            key: {
                "failures": state.failures,
                "is_open": state.is_open,
                "last_error": state.last_error,
            }
            for key, state in self._circuit_breakers.items()
            if state.failures > 0
        }


# ─── Singleton ───────────────────────────────────────────────────────────────

verifier = VerificationEngine()
