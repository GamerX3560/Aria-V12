"""
ARIA v8.2 — Structured Execution Result

Standardized result type for ALL tool/skill executions.
Inspired by: ksmuvva/PLAYWRIGHT_MCP-WITH-AGENT (ToolExecutionResult pattern)
Source: NEXUS Research Run 20260416_224902

Every skill, browser action, and code execution returns this
instead of raw strings. Enables:
  - Consistent success/failure tracking
  - Timing metrics for performance analysis
  - Automatic retry decisions
  - Screenshot-based visual verification
  - Clean downstream processing
"""

import time
from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass
class ExecutionResult:
    """
    Universal result container for any ARIA operation.

    Usage:
        result = ExecutionResult.success("browser.click", {"url": "..."})
        result = ExecutionResult.failure("code.execute", "SyntaxError on line 5")

        if result.ok:
            print(result.data)
        else:
            print(result.error)
    """

    tool_name: str
    success: bool
    data: Any = None
    error: str = ""
    execution_time: float = 0.0
    screenshot_before: str = ""
    screenshot_after: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    retryable: bool = False

    @property
    def ok(self) -> bool:
        return self.success

    @property
    def summary(self) -> str:
        """One-line summary for logging."""
        if self.success:
            data_str = str(self.data)[:120] if self.data else "(no data)"
            return f"✅ {self.tool_name} ({self.execution_time:.1f}s): {data_str}"
        return f"❌ {self.tool_name} ({self.execution_time:.1f}s): {self.error[:120]}"

    @classmethod
    def success(cls, tool_name: str, data: Any = None, **kwargs) -> "ExecutionResult":
        return cls(tool_name=tool_name, success=True, data=data, **kwargs)

    @classmethod
    def failure(
        cls, tool_name: str, error: str, retryable: bool = False, **kwargs
    ) -> "ExecutionResult":
        return cls(
            tool_name=tool_name,
            success=False,
            error=error,
            retryable=retryable,
            **kwargs,
        )

    def to_observation(self) -> str:
        """Convert to OBSERVATION string for feeding back to the LLM."""
        if self.success:
            return (
                str(self.data) if self.data else "(completed successfully, no output)"
            )
        return f"ERROR: {self.error}"


class ExecutionTimer:
    """Context manager for timing tool executions."""

    def __init__(self):
        self._start: float = 0.0
        self.elapsed: float = 0.0

    def __enter__(self):
        self._start = time.monotonic()
        return self

    def __exit__(self, *_):
        self.elapsed = time.monotonic() - self._start
