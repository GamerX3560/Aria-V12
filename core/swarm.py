"""
ARIA v8.1 — Multi-Agent Swarm Orchestrator
Sub-agent spawning for parallel task execution.

Extracted pattern from Claude Code: tools/shared/spawnMultiAgent.ts

Architecture:
  - Team Lead: The main ARIA agent that receives user requests
  - Teammates: Sub-agents spawned for parallel subtasks
  - Mailbox: Message passing between agents via shared state
  - Each agent has its own conversation context

Execution modes:
  1. IN_PROCESS: Async tasks within the same process (lightweight)
  2. SUBPROCESS: Separate Python processes (isolated, heavier)
"""

import json
import asyncio
import logging
import time
import uuid
from pathlib import Path
from typing import List, Dict
from dataclasses import dataclass, field
from enum import Enum

log = logging.getLogger("ARIA.swarm")

ARIA_DIR = Path.home() / "aria"
SWARM_DIR = ARIA_DIR / "memory" / "swarm"


class AgentStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class AgentTask:
    """Represents a task assigned to a sub-agent."""

    id: str
    name: str
    prompt: str
    status: AgentStatus = AgentStatus.PENDING
    result: str = ""
    error: str = ""
    started_at: float = 0.0
    completed_at: float = 0.0
    tokens_used: int = 0

    @property
    def duration(self) -> float:
        if self.completed_at and self.started_at:
            return self.completed_at - self.started_at
        return 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "prompt": self.prompt[:200],
            "status": self.status.value,
            "result": self.result[:500],
            "error": self.error,
            "duration": f"{self.duration:.1f}s",
        }


@dataclass
class SwarmSession:
    """Tracks a swarm execution session."""

    id: str
    leader_prompt: str
    tasks: List[AgentTask] = field(default_factory=list)
    started_at: float = 0.0
    completed_at: float = 0.0

    @property
    def is_complete(self) -> bool:
        return all(
            t.status
            in (AgentStatus.COMPLETED, AgentStatus.FAILED, AgentStatus.CANCELLED)
            for t in self.tasks
        )

    @property
    def summary(self) -> str:
        completed = sum(1 for t in self.tasks if t.status == AgentStatus.COMPLETED)
        failed = sum(1 for t in self.tasks if t.status == AgentStatus.FAILED)
        return (
            f"Swarm {self.id[:8]}: {completed}✅ {failed}❌ / {len(self.tasks)} total"
        )


class SwarmOrchestrator:
    """
    Multi-agent swarm orchestrator for ARIA v8.1.

    Spawns sub-agents (teammates) to execute tasks in parallel,
    collects results, and synthesizes a unified response.
    """

    def __init__(
        self, ollama_url: str = None, model: str = None, max_concurrent: int = 3
    ):
        SWARM_DIR.mkdir(parents=True, exist_ok=True)

        # Use centralized config — no more hardcoded ports
        from core.config import get_ollama_url, get_model

        self._ollama_url = ollama_url or get_ollama_url()
        self._model = model or get_model()

        self._max_concurrent = max_concurrent
        self._active_sessions: Dict[str, SwarmSession] = {}

    async def spawn_swarm(
        self,
        leader_prompt: str,
        subtasks: List[Dict[str, str]],
        synthesis_prompt: str = None,
    ) -> str:
        """
        Spawn a swarm of sub-agents to handle subtasks in parallel.

        Args:
            leader_prompt: The original user request.
            subtasks: List of {"name": "...", "prompt": "..."} dicts.
            synthesis_prompt: Optional prompt for combining results.

        Returns:
            Synthesized result from all sub-agents.
        """
        session_id = str(uuid.uuid4())[:8]
        session = SwarmSession(
            id=session_id,
            leader_prompt=leader_prompt,
            started_at=time.time(),
        )

        # Create agent tasks
        for st in subtasks:
            task = AgentTask(
                id=str(uuid.uuid4())[:8],
                name=st.get("name", "unnamed"),
                prompt=st.get("prompt", ""),
            )
            session.tasks.append(task)

        self._active_sessions[session_id] = session
        log.info(f"[SWARM] Starting session {session_id} with {len(subtasks)} agents")

        # Execute all tasks with concurrency limit
        sem = asyncio.Semaphore(self._max_concurrent)

        async def run_agent(task: AgentTask):
            async with sem:
                await self._execute_agent_task(task)

        await asyncio.gather(*(run_agent(task) for task in session.tasks))

        session.completed_at = time.time()

        # Synthesize results
        result = await self._synthesize_results(session, synthesis_prompt)

        # Save session log
        self._save_session(session)

        log.info(f"[SWARM] Session {session_id} complete: {session.summary}")
        return result

    async def _execute_agent_task(self, task: AgentTask):
        """Execute a single sub-agent task via Ollama."""
        task.status = AgentStatus.RUNNING
        task.started_at = time.time()

        try:
            import urllib.request

            payload = json.dumps(
                {
                    "model": self._model,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are a focused sub-agent of ARIA. "
                                "Complete the assigned task concisely and accurately. "
                                "Return only the result, no preamble."
                            ),
                        },
                        {"role": "user", "content": task.prompt},
                    ],
                    "stream": False,
                    "options": {
                        "num_predict": 1024,
                        "temperature": 0.4,
                    },
                }
            ).encode()

            req = urllib.request.Request(
                f"{self._ollama_url}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
            )

            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None, lambda: urllib.request.urlopen(req, timeout=60)
            )
            result = json.loads(response.read().decode())

            task.result = result.get("message", {}).get("content", "")
            task.tokens_used = result.get("eval_count", 0)
            task.status = AgentStatus.COMPLETED
            log.info(
                f"[SWARM] Agent '{task.name}' completed ({task.tokens_used} tokens)"
            )

        except Exception as e:
            task.error = str(e)
            task.status = AgentStatus.FAILED
            log.error(f"[SWARM] Agent '{task.name}' failed: {e}")
        finally:
            task.completed_at = time.time()

    async def _synthesize_results(
        self, session: SwarmSession, custom_prompt: str = None
    ) -> str:
        """Combine results from all sub-agents into a unified response."""
        # Gather all results
        parts = []
        for task in session.tasks:
            status = "✅" if task.status == AgentStatus.COMPLETED else "❌"
            parts.append(f"### {status} {task.name}\n{task.result or task.error}")

        combined = "\n\n".join(parts)

        # If only one task or no synthesis needed, return raw
        if len(session.tasks) <= 1 or not any(
            t.status == AgentStatus.COMPLETED for t in session.tasks
        ):
            return combined

        # Use LLM to synthesize if we have multiple successful results
        if custom_prompt is None:
            custom_prompt = (
                "Synthesize these sub-agent results into a single coherent response. "
                "Preserve key findings from each agent. Be concise."
            )

        try:
            import urllib.request

            payload = json.dumps(
                {
                    "model": self._model,
                    "messages": [
                        {"role": "system", "content": custom_prompt},
                        {"role": "user", "content": combined},
                    ],
                    "stream": False,
                    "options": {"num_predict": 512, "temperature": 0.3},
                }
            ).encode()

            req = urllib.request.Request(
                f"{self._ollama_url}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
            )

            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None, lambda: urllib.request.urlopen(req, timeout=30)
            )
            result = json.loads(response.read().decode())
            synthesis = result.get("message", {}).get("content", "")
            if synthesis:
                return f"🐝 **Swarm Result** ({session.summary}):\n\n{synthesis}"
        except Exception as e:
            log.warning(f"Synthesis failed, returning raw results: {e}")

        return f"🐝 **Swarm Result** ({session.summary}):\n\n{combined}"

    def _save_session(self, session: SwarmSession):
        """Save swarm session log to disk."""
        try:
            path = SWARM_DIR / f"swarm_{session.id}.json"
            data = {
                "id": session.id,
                "leader_prompt": session.leader_prompt[:500],
                "started_at": session.started_at,
                "completed_at": session.completed_at,
                "duration": f"{session.completed_at - session.started_at:.1f}s",
                "tasks": [t.to_dict() for t in session.tasks],
                "summary": session.summary,
            }
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            log.error(f"Failed to save swarm session: {e}")

    def get_active_sessions(self) -> List[dict]:
        """Get status of all active swarm sessions."""
        return [
            {
                "id": s.id,
                "tasks": len(s.tasks),
                "complete": s.is_complete,
                "summary": s.summary,
            }
            for s in self._active_sessions.values()
        ]

    def cancel_session(self, session_id: str) -> bool:
        """Cancel an active swarm session."""
        session = self._active_sessions.get(session_id)
        if session:
            for task in session.tasks:
                if task.status in (AgentStatus.PENDING, AgentStatus.RUNNING):
                    task.status = AgentStatus.CANCELLED
            log.info(f"[SWARM] Session {session_id} cancelled")
            return True
        return False
