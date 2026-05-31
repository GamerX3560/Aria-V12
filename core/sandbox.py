"""
ARIA v8.2 — Sandbox Execution Environment

Safe, isolated execution for self-modifying code and skill generation.
Uses Git worktrees so that if a modification fails, the main system
is completely untouched and can be rolled back instantly.

Inspired by: Agent-Field/SWE-AF (Isolated Execution Environment pattern)
Source: NEXUS Research Run 20260416_224902

The key insight: When ARIA modifies its own code, it MUST do so in a
sandboxed environment. If the new code passes tests, it gets merged.
If it fails, we `git worktree remove` and nothing is corrupted.
"""

import shutil
import asyncio
import subprocess
import logging
from pathlib import Path
from typing import Optional
from dataclasses import dataclass

from core.execution_result import ExecutionResult, ExecutionTimer

log = logging.getLogger("ARIA.sandbox")

ARIA_DIR = Path.home() / "aria"
SANDBOX_DIR = ARIA_DIR / ".sandboxes"


@dataclass
class SandboxResult:
    """Result of a sandboxed execution."""

    success: bool
    output: str
    sandbox_path: str
    diff: str = ""
    error: str = ""
    test_passed: bool = False


class Sandbox:
    """
    Isolated execution environment using Git worktrees.

    Usage:
        sandbox = Sandbox("add-new-skill")

        # Create isolated environment
        await sandbox.create()

        # Make modifications inside the sandbox
        await sandbox.execute("echo 'new code' > skills/evolved/test_skill.py")

        # Run tests
        result = await sandbox.test("python3 -m pytest test_suite.py -x")

        if result.success:
            # Tests pass → merge changes back
            await sandbox.merge()
        else:
            # Tests fail → discard everything
            await sandbox.discard()
    """

    def __init__(self, name: str, timeout: int = 120):
        self.name = name.replace(" ", "-").lower()[:40]
        self.timeout = timeout
        self.path: Optional[Path] = None
        self._created = False

    async def create(self) -> ExecutionResult:
        """Create an isolated Git worktree for safe modifications."""
        SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
        self.path = SANDBOX_DIR / f"sandbox-{self.name}"

        # Clean up any previous sandbox with this name
        if self.path.exists():
            await self._run(f"git -C {ARIA_DIR} worktree remove --force {self.path}")
            if self.path.exists():
                shutil.rmtree(self.path, ignore_errors=True)

        with ExecutionTimer() as t:
            # Create a new branch and worktree
            result = await self._run(
                f"git -C {ARIA_DIR} worktree add -b sandbox/{self.name} {self.path} HEAD"
            )

        if result.returncode == 0:
            self._created = True
            log.info(f"[Sandbox] Created: {self.path}")
            return ExecutionResult.success(
                "sandbox.create",
                f"Sandbox ready: {self.path}",
                execution_time=t.elapsed,
            )

        # Fallback: just copy the directory (non-git projects)
        try:
            shutil.copytree(
                ARIA_DIR,
                self.path,
                ignore=shutil.ignore_patterns(
                    ".git",
                    "nexus_data",
                    ".sandboxes",
                    "virtualenvs",
                    "__pycache__",
                    "downloads",
                ),
            )
            self._created = True
            log.info(f"[Sandbox] Created (copy mode): {self.path}")
            return ExecutionResult.success(
                "sandbox.create", f"Sandbox ready (copy): {self.path}"
            )
        except Exception as e:
            return ExecutionResult.failure("sandbox.create", str(e))

    async def execute(self, command: str) -> ExecutionResult:
        """Execute a command inside the sandbox environment."""
        if not self._created or not self.path:
            return ExecutionResult.failure("sandbox.execute", "Sandbox not created yet")

        with ExecutionTimer() as t:
            result = await self._run(command, cwd=str(self.path))

        output = result.stdout.strip()
        if result.returncode != 0:
            error = result.stderr.strip() or output
            return ExecutionResult.failure(
                "sandbox.execute", error, retryable=True, execution_time=t.elapsed
            )

        return ExecutionResult.success(
            "sandbox.execute", output, execution_time=t.elapsed
        )

    async def test(
        self, test_command: str = "python3 -m pytest test_suite.py -x --tb=short"
    ) -> SandboxResult:
        """
        Run tests inside the sandbox to validate modifications.

        Args:
            test_command: The test command to execute.

        Returns:
            SandboxResult with test outcome.
        """
        if not self._created or not self.path:
            return SandboxResult(False, "", "", error="Sandbox not created")

        result = await self._run(test_command, cwd=str(self.path))
        output = (result.stdout + "\n" + result.stderr).strip()

        # Get diff of changes
        diff_result = await self._run(
            f"git -C {self.path} diff --stat HEAD", cwd=str(self.path)
        )
        diff = diff_result.stdout.strip() if diff_result.returncode == 0 else ""

        return SandboxResult(
            success=result.returncode == 0,
            output=output[:3000],
            sandbox_path=str(self.path),
            diff=diff,
            test_passed=result.returncode == 0,
        )

    async def merge(self) -> ExecutionResult:
        """
        Merge sandbox changes back into the main ARIA directory.
        Only call this after tests pass!
        """
        if not self._created or not self.path:
            return ExecutionResult.failure("sandbox.merge", "No sandbox to merge")

        with ExecutionTimer() as t:
            # Stage all changes in sandbox
            await self._run(f"git -C {self.path} add -A")
            await self._run(
                f'git -C {self.path} commit -m "ARIA self-modification: {self.name}" --allow-empty'
            )

            # Merge the sandbox branch into main
            current = await self._run(f"git -C {ARIA_DIR} branch --show-current")
            main_branch = current.stdout.strip() or "main"

            result = await self._run(
                f"git -C {ARIA_DIR} merge sandbox/{self.name} --no-edit"
            )

        if result.returncode == 0:
            log.info(f"[Sandbox] Merged: {self.name}")
            await self.discard()  # Clean up
            return ExecutionResult.success(
                "sandbox.merge",
                f"Changes merged from sandbox/{self.name}",
                execution_time=t.elapsed,
            )

        error = result.stderr.strip() or "Merge conflict"
        log.error(f"[Sandbox] Merge failed: {error}")
        return ExecutionResult.failure("sandbox.merge", error)

    async def discard(self) -> ExecutionResult:
        """Discard the sandbox completely. Zero trace left."""
        if not self.path:
            return ExecutionResult.success("sandbox.discard", "Nothing to discard")

        try:
            # Remove worktree
            await self._run(f"git -C {ARIA_DIR} worktree remove --force {self.path}")
            # Delete the branch
            await self._run(f"git -C {ARIA_DIR} branch -D sandbox/{self.name}")

            # Force cleanup if worktree removal didn't work
            if self.path.exists():
                shutil.rmtree(self.path, ignore_errors=True)

            self._created = False
            log.info(f"[Sandbox] Discarded: {self.name}")
            return ExecutionResult.success(
                "sandbox.discard", f"Sandbox {self.name} removed"
            )
        except Exception as e:
            return ExecutionResult.failure("sandbox.discard", str(e))

    async def _run(self, cmd: str, cwd: str = None) -> subprocess.CompletedProcess:
        """Run a shell command asynchronously."""
        try:
            proc = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd or str(ARIA_DIR),
            )
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self.timeout
            )
            return subprocess.CompletedProcess(
                cmd,
                proc.returncode,
                stdout=stdout.decode(errors="replace"),
                stderr=stderr.decode(errors="replace"),
            )
        except asyncio.TimeoutError:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr=f"Timeout after {self.timeout}s"
            )
        except Exception as e:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=str(e))

    def __repr__(self):
        status = "active" if self._created else "inactive"
        return f"<Sandbox(name={self.name}, status={status}, path={self.path})>"
