#!/usr/bin/env python3
"""
ARIA — Fabric Pattern Engine
════════════════════════════════════════════════════════════
Integrates Daniel Miessler's Fabric patterns into ARIA.
Fabric provides 200+ battle-tested prompts for common AI tasks.

Patterns available (examples):
  extract_wisdom      — extract key insights from any content
  summarize           — smart summarization
  explain_code        — explain any code block
  create_security_update — security analysis
  analyze_claims      — fact-check arguments
  improve_prompt      — improve AI prompts
  write_essay         — write structured essays
  create_quiz         — generate quizzes from content

Usage:
    from skills.fabric_engine import fabric

    result = fabric.run("extract_wisdom", "paste your youtube transcript here")
    result = fabric.run("summarize", "long article text...")
    result = fabric.run("explain_code", "def foo(): return 42")

    # List all available patterns
    patterns = fabric.list_patterns()
"""

import logging
import subprocess
from pathlib import Path
from typing import Optional, List

log = logging.getLogger("ARIA.fabric")

ARIA_DIR = Path.home() / "aria"
FABRIC_PATTERNS_DIR = ARIA_DIR / "reference_repos" / "fabric" / "patterns"
FABRIC_BIN = Path.home() / "go" / "bin" / "fabric"


class FabricEngine:
    """
    Wrapper around Daniel Miessler's Fabric pattern library.
    Runs patterns via local Ollama (no cloud required).
    """

    def __init__(self):
        self._patterns_cache: Optional[List[str]] = None
        self._use_bin = FABRIC_BIN.exists()
        log.info(
            f"FabricEngine init: bin={'found' if self._use_bin else 'not found'}, "
            f"patterns_dir={'exists' if FABRIC_PATTERNS_DIR.exists() else 'missing'}"
        )

    def list_patterns(self) -> List[str]:
        """List all available Fabric patterns."""
        if self._patterns_cache:
            return self._patterns_cache

        patterns = []
        if FABRIC_PATTERNS_DIR.exists():
            patterns = sorted(
                [
                    p.name
                    for p in FABRIC_PATTERNS_DIR.iterdir()
                    if p.is_dir() and (p / "system.md").exists()
                ]
            )
        self._patterns_cache = patterns
        return patterns

    def get_pattern_prompt(self, pattern_name: str) -> Optional[str]:
        """Load the system prompt for a Fabric pattern."""
        pattern_dir = FABRIC_PATTERNS_DIR / pattern_name
        system_file = pattern_dir / "system.md"
        user_file = pattern_dir / "user.md"

        if not system_file.exists():
            log.warning(f"Pattern '{pattern_name}' not found")
            return None

        system_prompt = system_file.read_text()
        if user_file.exists():
            system_prompt += "\n\n" + user_file.read_text()
        return system_prompt

    def run(
        self,
        pattern: str,
        input_text: str,
        model: Optional[str] = None,
        max_tokens: int = 2000,
        timeout: int = 60,
    ) -> str:
        """
        Run a Fabric pattern on input text using local Ollama.

        Args:
            pattern: Pattern name (e.g., 'extract_wisdom', 'summarize')
            input_text: The text to process
            model: Override model (defaults to ARIA's brain model)
            max_tokens: Max response tokens
            timeout: Seconds before timeout

        Returns:
            Pattern output as string
        """
        if not input_text.strip():
            return "No input provided."

        # Get the pattern's system prompt
        system_prompt = self.get_pattern_prompt(pattern)
        if not system_prompt:
            # Try fabric binary if pattern not in local repo
            if self._use_bin:
                return self._run_via_bin(pattern, input_text, timeout)
            return f"Pattern '{pattern}' not found. Available: {', '.join(self.list_patterns()[:10])}..."

        # Run via ARIA's ollama_client
        try:
            from core.ollama_client import ollama
            from core.config import get_model

            m = model or get_model()

            response = ollama.chat(
                input_text,
                system=system_prompt,
                model=m,
                max_tokens=max_tokens,
                timeout=timeout,
            )
            return response or "No output from pattern."
        except Exception as e:
            log.error(f"Fabric pattern '{pattern}' failed: {e}")
            return f"Error running pattern '{pattern}': {e}"

    def run_on_url(self, pattern: str, url: str, timeout: int = 90) -> str:
        """Fetch URL content and run a Fabric pattern on it."""
        try:
            import trafilatura

            downloaded = trafilatura.fetch_url(url)
            text = trafilatura.extract(downloaded) if downloaded else None
            if not text:
                return f"Could not extract content from {url}"
            return self.run(pattern, text, timeout=timeout)
        except Exception as e:
            return f"Error processing URL: {e}"

    def extract_wisdom(self, text: str) -> str:
        """Shortcut: extract key insights from content."""
        return self.run("extract_wisdom", text)

    def summarize(self, text: str) -> str:
        """Shortcut: intelligent summarization."""
        return self.run("summarize", text)

    def explain_code(self, code: str) -> str:
        """Shortcut: explain code in plain English."""
        return self.run("explain_code", code)

    def improve_prompt(self, prompt: str) -> str:
        """Shortcut: improve an AI prompt."""
        return self.run("improve_prompt", prompt)

    def analyze_claims(self, text: str) -> str:
        """Shortcut: fact-check and analyze claims."""
        return self.run("analyze_claims", text)

    def create_report(self, topic: str, content: str) -> str:
        """Shortcut: create a structured report."""
        return self.run("create_report_finding", f"Topic: {topic}\n\n{content}")

    def _run_via_bin(self, pattern: str, input_text: str, timeout: int) -> str:
        """Run fabric binary if available."""
        try:
            from core.config import get_model, get_ollama_url

            result = subprocess.run(
                [
                    str(FABRIC_BIN),
                    "--pattern",
                    pattern,
                    "--model",
                    get_model(),
                    "--ollama-url",
                    get_ollama_url(),
                ],
                input=input_text.encode(),
                capture_output=True,
                timeout=timeout,
            )
            return result.stdout.decode().strip() or result.stderr.decode().strip()
        except Exception as e:
            return f"Fabric binary error: {e}"

    def quick_classify(self, text: str) -> str:
        """Quick one-shot classification of what text is about."""
        from core.ollama_client import ollama

        return (
            ollama.chat(
                f"In 5 words, what is this about: {text[:500]}",
                max_tokens=20,
                timeout=10,
            )
            or "unknown"
        )

    def __repr__(self):
        n = len(self.list_patterns())
        return f"FabricEngine({n} patterns, bin={'yes' if self._use_bin else 'no'})"


# ─── Singleton ─────────────────────────────────────────────────────────────
fabric = FabricEngine()
