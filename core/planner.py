"""
ARIA v8.2 — Task Planner with Structured JSON Routing

Decomposes complex multi-step tasks into sub-agent plans.
Inspired by agenticSeek's PlannerAgent architecture.

Upgrades from NEXUS Research Run 20260416_224902:
  - Structured JSON Task Router (from SG2407/Aarogyan)
  - Forces strict JSON output to eliminate hallucinated routing
  - Pre-condition validation before task execution
  - Dynamic dependency resolution with failure handling
"""

import json
import logging
from typing import List, Dict, Optional

log = logging.getLogger("ARIA.planner")

# Available agent types that can be assigned tasks
AGENT_TYPES = ["coder", "browser", "file", "casual", "voice", "system"]

PLANNER_INSTRUCTIONS = """
You are ARIA's Task Planner. When a task is complex (involves multiple steps, different tools, or requires planning), 
you must decompose it into a structured JSON plan.

OUTPUT FORMAT: Write your plan inside a ```json block:

```json
{
  "plan": [
    {"id": "1", "agent": "browser", "task": "Search the web for X", "need": []},
    {"id": "2", "agent": "coder", "task": "Write a script using the data from step 1", "need": ["1"]},
    {"id": "3", "agent": "file", "task": "Save the output to ~/results.txt", "need": ["2"]}
  ]
}
```

RULES:
- Each task has: id (string), agent (one of: coder, browser, file, casual, voice, system), task (description), need (list of dependency IDs)
- "need" links to previous task IDs whose output this task requires
- Available agents: coder (code/scripts), browser (web), file (filesystem), casual (chat/analysis), voice (TTS/STT), system (OS/hardware)
- Keep plans concise — 2-5 steps. Don't over-decompose simple tasks.
- If the task is simple enough for one agent, just do it directly without a plan.
"""

# ─── Structured JSON Router ────────────────────────────────
# Pattern from: SG2407/Aarogyan (Structured Prompt Injection for Classification)
# Forces the LLM into strict JSON output for routing decisions,
# eliminating hallucinated or ambiguous routing.

ROUTER_SYSTEM_PROMPT = """You are a task classifier. Analyze the user's request and return ONLY valid JSON.

Return format:
{"category": "<category>", "complexity": "<complexity>", "needs_plan": <bool>}

Categories:
- "code" → writing, running, or debugging code/scripts
- "browse" → web search, website interaction, downloading
- "file" → reading, writing, moving, organizing files
- "chat" → casual conversation, analysis, explanation
- "voice" → text-to-speech, speech recognition, voice interaction
- "system" → OS commands, package management, system monitoring, hardware

Complexity:
- "simple" → single step, one agent
- "medium" → 2-3 steps, may need plan
- "complex" → 4+ steps, definitely needs plan

needs_plan: true if the task requires multiple steps across different agents, false otherwise.

Examples:
User: "What's the weather?" → {"category": "browse", "complexity": "simple", "needs_plan": false}
User: "Build a website and deploy it" → {"category": "code", "complexity": "complex", "needs_plan": true}
User: "Read my resume and find jobs online" → {"category": "file", "complexity": "complex", "needs_plan": true}

Return ONLY the JSON. No explanation."""


class TaskRouter:
    """
    Routes incoming tasks to the correct agent using structured LLM classification.

    Instead of regex/keyword matching (fragile), this asks the LLM to classify
    the task into a strict JSON schema. The schema forces clean decisions.
    """

    @staticmethod
    def get_router_prompt() -> str:
        return ROUTER_SYSTEM_PROMPT

    @staticmethod
    def parse_route(llm_output: str) -> Dict[str, any]:
        """
        Parse the LLM's routing decision from strict JSON.
        Falls back to safe defaults if parsing fails.
        """
        # Try to extract JSON
        cleaned = llm_output.strip()

        # Handle markdown-wrapped JSON
        if "```json" in cleaned:
            import re

            match = re.search(r"```json\s*\n?(.*?)\n?```", cleaned, re.DOTALL)
            if match:
                cleaned = match.group(1).strip()
        elif "```" in cleaned:
            import re

            match = re.search(r"```\s*\n?(.*?)\n?```", cleaned, re.DOTALL)
            if match:
                cleaned = match.group(1).strip()

        # Strip any trailing text after the JSON
        if cleaned.startswith("{"):
            brace_count = 0
            for i, c in enumerate(cleaned):
                if c == "{":
                    brace_count += 1
                elif c == "}":
                    brace_count -= 1
                if brace_count == 0:
                    cleaned = cleaned[: i + 1]
                    break

        try:
            data = json.loads(cleaned)
            return {
                "category": data.get("category", "chat"),
                "complexity": data.get("complexity", "simple"),
                "needs_plan": bool(data.get("needs_plan", False)),
            }
        except (json.JSONDecodeError, AttributeError):
            log.warning(f"Router parse failed, defaulting to chat: {llm_output[:100]}")
            return {"category": "chat", "complexity": "simple", "needs_plan": False}

    @staticmethod
    def category_to_agent(category: str) -> str:
        """Map a routing category to an ARIA agent type."""
        return {
            "code": "coder",
            "browse": "browser",
            "file": "file",
            "chat": "casual",
            "voice": "voice",
            "system": "coder",  # System tasks are handled by the coder agent with bash
        }.get(category, "casual")


class TaskPlanner:
    """
    Manages multi-step task planning and execution.

    For complex tasks, generates a JSON plan, then delegates each step
    to the appropriate sub-agent, passing results between them.
    """

    def __init__(self):
        self.current_plan: List[dict] = []
        self.results: Dict[str, str] = {}
        self.is_planning = False
        self.router = TaskRouter()

    @staticmethod
    def get_planner_prompt() -> str:
        """Get the planner instructions to inject into the system prompt."""
        return PLANNER_INSTRUCTIONS

    def parse_plan(self, llm_output: str) -> List[dict]:
        """
        Parse a JSON plan from the LLM's output.

        Args:
            llm_output: Raw text from the LLM containing a ```json block.

        Returns:
            List of task dicts, or empty list if parsing fails.
        """
        import re

        # Extract JSON from code block
        match = re.search(r"```json\s*\n(.*?)```", llm_output, re.DOTALL)
        if not match:
            return []

        try:
            data = json.loads(match.group(1).strip())
        except json.JSONDecodeError as e:
            log.warning(f"Failed to parse plan JSON: {e}")
            return []

        if "plan" not in data:
            return []

        tasks = []
        for task in data["plan"]:
            # Validate required fields
            if not all(k in task for k in ("id", "agent", "task")):
                log.warning(f"Skipping malformed task: {task}")
                continue
            # Validate agent type
            if task["agent"].lower() not in AGENT_TYPES:
                log.warning(f"Unknown agent type: {task['agent']}")
                continue
            tasks.append(
                {
                    "id": str(task["id"]),
                    "agent": task["agent"].lower(),
                    "task": task["task"],
                    "need": task.get("need", []),
                }
            )

        self.current_plan = tasks
        log.info(f"Parsed plan with {len(tasks)} tasks")
        return tasks

    def get_task_context(self, task: dict) -> str:
        """
        Build the context string for a task, including results from dependencies.
        """
        parts = [f"YOUR TASK: {task['task']}"]

        if task["need"]:
            parts.append("\nINFO FROM PREVIOUS STEPS:")
            for dep_id in task["need"]:
                if dep_id in self.results:
                    parts.append(
                        f"  [Step {dep_id} result]: {self.results[dep_id][:1500]}"
                    )

        return "\n".join(parts)

    def record_result(self, task_id: str, result: str, success: bool):
        """Store the result of a completed task."""
        status = "SUCCESS" if success else "FAILED"
        self.results[task_id] = f"[{status}] {result}"
        log.info(f"Task {task_id}: {status}")

    def handle_step_failure(self, task_id: str, error: str) -> Optional[dict]:
        """
        Handle a failed step — check if downstream tasks can still proceed
        or if we need to skip them.

        Returns the next viable task, or None if the plan is blocked.
        """
        self.record_result(task_id, f"FAILED: {error}", False)

        # Find tasks that depend on the failed step
        blocked = set()
        blocked.add(task_id)

        changed = True
        while changed:
            changed = False
            for task in self.current_plan:
                if task["id"] not in blocked:
                    if any(dep in blocked for dep in task["need"]):
                        blocked.add(task["id"])
                        self.record_result(
                            task["id"], f"SKIPPED: dependency {task_id} failed", False
                        )
                        changed = True

        # Return next unblocked task
        return self.get_next_task()

    def format_plan_display(self) -> str:
        """Format the current plan for display to the user."""
        if not self.current_plan:
            return "No active plan."

        lines = ["📋 **Task Plan:**"]
        for task in self.current_plan:
            if task["id"] in self.results:
                if (
                    "FAILED" in self.results[task["id"]]
                    or "SKIPPED" in self.results[task["id"]]
                ):
                    status = "❌"
                else:
                    status = "✅"
            else:
                status = "⏳"
            agent_icon = {
                "coder": "💻",
                "browser": "🌐",
                "file": "📁",
                "casual": "💬",
                "voice": "🎤",
                "system": "⚙️",
            }.get(task["agent"], "🔧")
            lines.append(
                f"  {status} Step {task['id']}: {agent_icon} [{task['agent']}] {task['task']}"
            )

        return "\n".join(lines)

    def is_complete(self) -> bool:
        """Check if all tasks in the plan have results."""
        if not self.current_plan:
            return True
        return all(t["id"] in self.results for t in self.current_plan)

    def get_next_task(self) -> Optional[dict]:
        """Get the next unfinished task whose dependencies are all met."""
        for task in self.current_plan:
            if task["id"] in self.results:
                continue  # Already done
            # Check if all dependencies are completed (even if failed)
            if all(dep in self.results for dep in task["need"]):
                # Only proceed if dependencies actually succeeded
                deps_ok = all(
                    "SUCCESS" in self.results.get(dep, "") for dep in task["need"]
                )
                if deps_ok or not task["need"]:
                    return task
        return None

    def reset(self):
        """Clear the current plan and results."""
        self.current_plan.clear()
        self.results.clear()
        self.is_planning = False
