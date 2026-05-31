"""
ARIA v11 — Structured Output Engine
═══════════════════════════════════════════════════════
Pydantic-validated LLM output using the `instructor` library.

Problem: Raw JSON parsing fails ~5-10% of the time with small models.
The LLM hallucinates invalid JSON, wrong keys, or wrong types.

Solution: Use instructor + Pydantic to enforce schemas at the LLM level.
On format errors, instructor automatically retries with error feedback,
guiding the model to produce valid output.

Key Models:
  - IntentClassification: Route user input to the right handler
  - ToolCall: Structured tool invocation with validated parameters
  - VerificationResult: Ground-truth check outcome
  - ConversationFact: Memory extraction from conversation

Usage:
    from core.structured_output import structured

    # Type-safe intent classification
    intent = structured.classify_intent("open firefox")
    print(intent.action)  # "open_app"
    print(intent.target)  # "firefox"
    print(intent.confidence)  # 0.95

    # Generic structured extraction
    from pydantic import BaseModel
    class Recipe(BaseModel):
        name: str
        ingredients: list[str]
        time_minutes: int

    recipe = structured.extract(Recipe, "Give me a pasta recipe")
"""

import logging
from enum import Enum
from typing import Any, Optional, Type, TypeVar

import instructor
from openai import OpenAI
from pydantic import BaseModel, Field

log = logging.getLogger("ARIA.structured")

T = TypeVar("T", bound=BaseModel)


# ─── Pydantic Models ─────────────────────────────────────────────────────────


class IntentAction(str, Enum):
    """Constrained set of top-level actions."""

    OPEN_APP = "open_app"
    CLOSE_APP = "close_app"
    SEARCH_WEB = "search_web"
    FILE_OPERATION = "file_operation"
    SYSTEM_COMMAND = "system_command"
    PLAY_MEDIA = "play_media"
    SEND_MESSAGE = "send_message"
    TAKE_SCREENSHOT = "take_screenshot"
    CODE_TASK = "code_task"
    CONVERSATION = "conversation"
    INFORMATION = "information"
    SETTINGS = "settings"
    BROWSER_TASK = "browser_task"
    CREATIVE_TASK = "creative_task"
    UNKNOWN = "unknown"


class IntentClassification(BaseModel):
    """Structured intent from user input."""

    action: IntentAction = Field(description="The primary action category")
    target: str = Field(
        description="The specific target of the action (app name, URL, file path, etc.)"
    )
    parameters: dict[str, Any] = Field(
        default_factory=dict,
        description="Additional parameters extracted from the input",
    )
    confidence: float = Field(
        ge=0.0, le=1.0, description="Confidence score from 0.0 to 1.0"
    )
    requires_confirmation: bool = Field(
        default=False,
        description="Whether this action is destructive and needs user confirmation",
    )


class ToolCallSpec(BaseModel):
    """Validated tool call specification."""

    tool_name: str = Field(description="Name of the tool to invoke")
    arguments: dict[str, Any] = Field(
        default_factory=dict, description="Arguments to pass to the tool"
    )
    reasoning: str = Field(
        default="", description="Brief explanation of why this tool was chosen"
    )


class ConversationFact(BaseModel):
    """A fact extracted from conversation for memory storage."""

    subject: str = Field(
        description="The entity this fact is about (person, app, preference)"
    )
    relation: str = Field(
        description="The type of relationship (likes, uses, prefers, lives_in)"
    )
    object: str = Field(description="The value or target of the relation")
    confidence: float = Field(ge=0.0, le=1.0, default=0.8)
    is_temporary: bool = Field(
        default=False,
        description="Whether this fact is likely temporary (mood, current task) vs permanent (name, address)",
    )


class ExtractedFacts(BaseModel):
    """Multiple facts extracted from a conversation turn."""

    facts: list[ConversationFact] = Field(
        default_factory=list,
        description="List of facts extracted. Empty if no new facts found.",
    )


class TaskDecomposition(BaseModel):
    """Break a complex task into steps."""

    steps: list[str] = Field(
        description="Ordered list of atomic steps to accomplish the task"
    )
    estimated_time_seconds: int = Field(
        description="Rough estimate of total time needed"
    )
    requires_user_input: bool = Field(
        default=False, description="Whether any step needs user confirmation or input"
    )


# ─── Structured Output Engine ────────────────────────────────────────────────


class StructuredOutputEngine:
    """
    Pydantic-validated LLM output engine powered by instructor.

    Uses Ollama's OpenAI-compatible API with instructor patching.
    Automatically retries on format errors with error feedback.
    """

    def __init__(self):
        self._client: Optional[instructor.Instructor] = None
        self._model: Optional[str] = None

    @property
    def client(self) -> instructor.Instructor:
        """Lazy-initialize the instructor-patched client."""
        if self._client is None:
            from core.config import get_ollama_url, get_model

            base_url = get_ollama_url()
            self._model = get_model()

            raw_client = OpenAI(
                base_url=f"{base_url}/v1",
                api_key="ollama",  # Ollama doesn't need a key
            )
            self._client = instructor.from_openai(raw_client)
            log.info(f"✅ Structured output engine initialized (model={self._model})")
        return self._client

    @property
    def model(self) -> str:
        if self._model is None:
            from core.config import get_model

            self._model = get_model()
        return self._model

    def extract(
        self,
        response_model: Type[T],
        prompt: str,
        *,
        system: str = "",
        temperature: float = 0.1,
        max_tokens: int = 500,
        max_retries: int = 2,
        timeout: float = 12.0,
    ) -> Optional[T]:
        """
        Extract a structured Pydantic model from LLM output.

        Args:
            response_model: The Pydantic model class to extract.
            prompt: The user prompt/instruction.
            system: Optional system prompt.
            temperature: Sampling temperature (lower = more deterministic).
            max_tokens: Maximum tokens to generate.
            max_retries: Number of retries on format errors.
            timeout: Per-request HTTP timeout (seconds). Caps total wall-clock
                cost at roughly ``timeout * (max_retries + 1)``.

        Returns:
            An instance of response_model, or None on total failure.
        """
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        try:
            # Pass the same num_ctx / num_gpu / num_batch options the rest
            # of ARIA uses via ``extra_body.options``. The values MUST match
            # the ``aria-qwen`` Modelfile (num_ctx=16384, num_gpu=99,
            # num_batch=512) — any mismatch forces Ollama to kill and respawn
            # the runner subprocess, which was causing 17 s cold starts on
            # every brain probe.
            result = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                response_model=response_model,
                max_tokens=max_tokens,
                temperature=temperature,
                max_retries=max_retries,
                timeout=timeout,
                extra_body={
                    "keep_alive": "24h",
                    "options": {
                        "num_ctx": 16384,
                        "num_gpu": 99,
                        "num_batch": 512,
                    },
                },
            )
            return result
        except Exception as e:
            log.error(
                f"Structured extraction failed for {response_model.__name__}: {e}"
            )
            return None

    # ─── Convenience Methods ──────────────────────────────────────────────

    def classify_intent(
        self,
        user_input: str,
        *,
        context: str = "",
    ) -> Optional[IntentClassification]:
        """
        Classify user intent into a structured IntentClassification.

        Args:
            user_input: Raw user message text.
            context: Optional conversation context.

        Returns:
            IntentClassification with validated action, target, confidence.
        """
        system = (
            "/no_think\n"
            "You are an intent classifier for a Linux desktop AI assistant called ARIA. "
            "Classify the user's input into a structured intent. "
            "Be precise with the target (exact app name, file path, URL, etc.). "
            "Set requires_confirmation=true for destructive actions (delete, format, shutdown). "
            "Respond ONLY with the JSON object, no explanation."
        )
        prompt = f'Classify this user input:\n\n"{user_input}"'
        if context:
            prompt += f"\n\nConversation context:\n{context}"

        return self.extract(
            IntentClassification,
            prompt,
            system=system,
            temperature=0.05,
            max_tokens=800,
        )

    def plan_tool_call(
        self,
        task: str,
        available_tools: list[str],
    ) -> Optional[ToolCallSpec]:
        """
        Plan which tool to call for a given task.

        Args:
            task: Description of what needs to be done.
            available_tools: List of available tool names.

        Returns:
            ToolCallSpec with validated tool name and arguments.
        """
        system = (
            "/no_think\n"
            "You are a tool selector for a Linux desktop AI assistant. "
            f"Available tools: {', '.join(available_tools)}. "
            "Select the best tool and specify its arguments. Respond ONLY with JSON."
        )
        return self.extract(
            ToolCallSpec,
            f"Task: {task}",
            system=system,
            temperature=0.1,
            max_tokens=200,
        )

    def extract_facts(
        self,
        conversation_text: str,
    ) -> Optional[ExtractedFacts]:
        """
        Extract memorable facts from a conversation turn.

        Args:
            conversation_text: Recent conversation text to analyze.

        Returns:
            ExtractedFacts with list of ConversationFact objects.
        """
        system = (
            "/no_think\n"
            "Extract important facts from this conversation that should be remembered. "
            "Focus on: user preferences, personal info, project details, stated goals. "
            "Ignore greetings, filler, and transient requests. "
            "Return an empty list if no memorable facts are found. Respond ONLY with JSON."
        )
        # Tight per-call timeout + a single retry so the worker thread always
        # returns within ~16 s total (8s × 2 attempts), even if qwen3.5 dumps
        # to the ``thinking`` field. Without this the outer ``asyncio.to_thread``
        # wrapper can't be cancelled cleanly and blocks ``asyncio.run`` shutdown.
        return self.extract(
            ExtractedFacts,
            conversation_text,
            system=system,
            temperature=0.1,
            max_tokens=400,
            max_retries=1,
            timeout=8.0,
        )

    def decompose_task(
        self,
        task: str,
    ) -> Optional[TaskDecomposition]:
        """
        Break a complex task into atomic steps.

        Args:
            task: Description of the complex task.

        Returns:
            TaskDecomposition with ordered steps.
        """
        system = (
            "/no_think\n"
            "Break this task into small, atomic steps that can be executed sequentially. "
            "Each step should be a single action (one command, one click, one file edit). "
            "Be specific and concrete. Respond ONLY with JSON."
        )
        return self.extract(
            TaskDecomposition,
            task,
            system=system,
            temperature=0.2,
            max_tokens=500,
        )


# ─── Singleton ───────────────────────────────────────────────────────────────

structured = StructuredOutputEngine()
"""Global structured output engine instance."""
