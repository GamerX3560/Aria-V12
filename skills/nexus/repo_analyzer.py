"""
Nexus Repo Analyzer — Deep code analysis via cloning.

NOT just comparing stars/descriptions. This module:
  1. Clones repos to local disk
  2. Analyzes code structure (files, imports, architecture)
  3. LLM reads key files to understand HOW the tool works
  4. Extracts reusable patterns, techniques, code snippets
  5. Identifies what can be adapted/recoded for ARIA
  6. Saves analysis metadata as JSON files for later use

All clones go to ~/aria/nexus_data/cloned_repos/
"""

import asyncio
import json
import os
import subprocess
import logging
from pathlib import Path
from typing import Optional

log = logging.getLogger("Nexus.RepoAnalyzer")

CLONE_DIR = Path.home() / "aria" / "nexus_data" / "cloned_repos"
ANALYSIS_DIR = Path.home() / "aria" / "nexus_data" / "analysis_cache"

# Key files to analyze in any repo
KEY_FILES = [
    "README.md",
    "README.rst",
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "Makefile",
    "Dockerfile",
    "main.py",
    "app.py",
    "cli.py",
    "__main__.py",
    "config.yaml",
    "config.json",
    ".env.example",
]

# Extensions worth analyzing
CODE_EXTENSIONS = {".py", ".js", ".ts", ".sh", ".yaml", ".yml", ".toml", ".json", ".md"}

from skills.nexus.aria_context import SYSTEM_SPECS, ARIA_VISION, RESEARCH_DIRECTIVE

ARIA_CONTEXT = f"{SYSTEM_SPECS}\n\n{ARIA_VISION}\n\n{RESEARCH_DIRECTIVE}"


class RepoAnalyzer:
    """Deep code analysis engine — clones and understands repos."""

    def __init__(self, llm):
        self.llm = llm
        CLONE_DIR.mkdir(parents=True, exist_ok=True)
        ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)

    async def analyze_repo(
        self, repo_url: str, repo_name: str, target_capability: str
    ) -> dict:
        """Full deep analysis of a single repo."""
        safe_name = repo_name.replace("/", "__")
        analysis_file = ANALYSIS_DIR / f"{safe_name}.json"

        # Check cache
        if analysis_file.exists():
            try:
                cached = json.loads(analysis_file.read_text())
                if cached.get("complete"):
                    log.info(f"  [RepoAnalyzer] {repo_name} (cached)")
                    return cached
            except Exception:
                pass

        log.info(f"  [RepoAnalyzer] Deep-analyzing: {repo_name}")
        result = {
            "repo_name": repo_name,
            "repo_url": repo_url,
            "target_capability": target_capability,
            "complete": False,
        }

        # Step 1: Clone (shallow)
        clone_path = await self._clone_repo(repo_url, safe_name)
        if not clone_path:
            result["error"] = "clone_failed"
            self._save_analysis(analysis_file, result)
            return result

        # Step 2: Map structure
        structure = self._map_structure(clone_path)
        result["structure"] = structure

        # Step 3: Read key files
        key_contents = self._read_key_files(clone_path, structure)
        result["key_files_read"] = len(key_contents)

        # Step 4: LLM deep analysis
        analysis = await self._llm_deep_analysis(
            repo_name, target_capability, structure, key_contents
        )
        result["llm_analysis"] = analysis

        # Step 5: Extract reusable patterns for ARIA
        patterns = await self._extract_aria_patterns(
            repo_name, target_capability, key_contents, analysis
        )
        result["reusable_patterns"] = patterns

        # Step 6: Identify what to adapt/recode
        integration = await self._assess_integration(
            repo_name, target_capability, analysis, patterns
        )
        result["integration_plan"] = integration

        result["complete"] = True
        self._save_analysis(analysis_file, result)

        # Cleanup clone to save disk (keep analysis)
        await self._cleanup_clone(safe_name)

        return result

    # ─── Step 1: Clone ───────────────────────────────

    async def _clone_repo(self, url: str, safe_name: str) -> Optional[Path]:
        """Shallow clone a repo."""
        clone_path = CLONE_DIR / safe_name
        if clone_path.exists():
            return clone_path

        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                ["git", "clone", "--depth=1", "--single-branch", url, str(clone_path)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode == 0:
                log.info(f"    Cloned: {safe_name}")
                return clone_path
            else:
                log.warning(f"    Clone failed: {proc.stderr[:200]}")
        except Exception as e:
            log.warning(f"    Clone error: {e}")
        return None

    # ─── Step 2: Map Structure ───────────────────────

    def _map_structure(self, path: Path) -> dict:
        """Map the repo's file structure."""
        files = []
        total_py_lines = 0
        for f in path.rglob("*"):
            if f.is_file() and not any(
                p in str(f) for p in [".git/", "__pycache__", "node_modules", ".venv"]
            ):
                rel = str(f.relative_to(path))
                size = f.stat().st_size
                ext = f.suffix.lower()
                files.append({"path": rel, "size": size, "ext": ext})
                if ext == ".py" and size < 500_000:
                    try:
                        total_py_lines += len(f.read_text(errors="ignore").splitlines())
                    except Exception:
                        pass

        # Categorize
        py_files = [f for f in files if f["ext"] == ".py"]
        return {
            "total_files": len(files),
            "python_files": len(py_files),
            "total_py_lines": total_py_lines,
            "top_files": sorted(files, key=lambda x: x["size"], reverse=True)[:20],
            "has_tests": any("test" in f["path"].lower() for f in files),
            "has_docker": any("docker" in f["path"].lower() for f in files),
            "has_ci": any(f["path"].startswith(".github/") for f in files),
        }

    # ─── Step 3: Read Key Files ──────────────────────

    def _read_key_files(self, path: Path, structure: dict) -> dict:
        """Read important files from the repo."""
        contents = {}

        # Read standard key files
        for fname in KEY_FILES:
            fpath = path / fname
            if fpath.exists() and fpath.stat().st_size < 100_000:
                try:
                    contents[fname] = fpath.read_text(errors="ignore")[:5000]
                except Exception:
                    pass

        # Read top Python files (by size, likely main logic)
        py_files = [f for f in structure.get("top_files", []) if f["ext"] == ".py"]
        for f in py_files[:5]:
            fpath = path / f["path"]
            if fpath.exists() and f["size"] < 100_000:
                try:
                    contents[f["path"]] = fpath.read_text(errors="ignore")[:8000]
                except Exception:
                    pass

        # Read __init__.py files for package overview
        for init in path.rglob("__init__.py"):
            if init.stat().st_size > 50:
                rel = str(init.relative_to(path))
                try:
                    contents[rel] = init.read_text(errors="ignore")[:2000]
                except Exception:
                    pass

        return contents

    # ─── Step 4: LLM Deep Analysis ───────────────────

    async def _llm_deep_analysis(
        self, repo_name: str, target: str, structure: dict, key_contents: dict
    ) -> str:
        """LLM analyzes the repo's architecture and value."""
        # Build context
        readme = key_contents.get("README.md", key_contents.get("README.rst", ""))
        reqs = key_contents.get(
            "requirements.txt", key_contents.get("pyproject.toml", "")
        )

        # Get snippets from main code files
        code_snippets = ""
        for fname, content in key_contents.items():
            if fname.endswith(".py") and fname not in KEY_FILES:
                code_snippets += (
                    f"\n--- {fname} (first 1500 chars) ---\n{content[:1500]}\n"
                )
                if len(code_snippets) > 4000:
                    break

        prompt = f"""Deeply analyze this GitHub repo for ARIA integration:

REPO: {repo_name}
TARGET CAPABILITY: {target}

{ARIA_CONTEXT}

REPO STRUCTURE:
- {structure["total_files"]} files, {structure["python_files"]} Python files
- {structure["total_py_lines"]} total Python lines
- Has tests: {structure["has_tests"]}

README (excerpt):
{readme[:1500]}

DEPENDENCIES:
{reqs[:800]}

MAIN CODE:
{code_snippets[:3000]}

ANALYZE:
1. What does this repo ACTUALLY do? (not just what README claims)
2. What's the core algorithm/technique? 
3. What are its REAL dependencies? Any CUDA/NVIDIA requirements?
4. Code quality assessment (clean? hacky? well-structured?)
5. What specific functions/classes are most valuable?
6. Does it work standalone or need a complex stack?
7. How does it compare to what ARIA already has for this capability?
8. What's the SINGLE most valuable thing ARIA can learn from this repo?

Be brutally honest. Don't sugarcoat."""

        return await self.llm.ask(prompt, max_tokens=800)

    # ─── Step 5: Extract Reusable Patterns ───────────

    async def _extract_aria_patterns(
        self, repo_name: str, target: str, key_contents: dict, analysis: str
    ) -> list[dict]:
        """Extract specific code patterns ARIA can reuse."""
        code_excerpts = ""
        for fname, content in key_contents.items():
            if fname.endswith(".py"):
                code_excerpts += f"\n--- {fname} ---\n{content[:2000]}\n"
                if len(code_excerpts) > 5000:
                    break

        prompt = f"""From repo "{repo_name}" for "{target}", extract SPECIFIC reusable code patterns.

ANALYSIS CONTEXT:
{analysis[:800]}

CODE:
{code_excerpts[:3500]}

For each reusable pattern, provide:
- name: Short pattern name
- what: What it does
- code_snippet: The essential code (5-20 lines max)
- how_aria_uses: How ARIA can adapt this
- difficulty: easy/medium/hard

Return JSON array: [{{"name": "...", "what": "...", "code_snippet": "...", "how_aria_uses": "...", "difficulty": "easy"}}]
Return [] if nothing useful found."""

        result = await self.llm.ask_json(prompt, max_tokens=1200)
        if isinstance(result, list):
            return result
        return []

    # ─── Step 6: Integration Assessment ──────────────

    async def _assess_integration(
        self, repo_name: str, target: str, analysis: str, patterns: list
    ) -> dict:
        """Assess how this repo's value can be integrated into ARIA."""
        patterns_summary = (
            json.dumps(patterns[:3], indent=2)[:1000] if patterns else "None found"
        )

        prompt = f"""Based on deep analysis of "{repo_name}" for ARIA's "{target}" capability:

ANALYSIS:
{analysis[:600]}

REUSABLE PATTERNS:
{patterns_summary}

{ARIA_CONTEXT}

Create an integration assessment:
1. Should ARIA use this as a dependency, recode parts, or skip entirely?
2. What SPECIFIC files in ARIA would change?
3. What's the estimated effort (hours)?
4. Risk level (will it break existing features?)
5. Priority (1-10, how important is this for ARIA?)

Return JSON:
{{
  "verdict": "use_as_dep | recode_parts | extract_patterns | skip",
  "reason": "why",
  "aria_files_affected": ["core/xxx.py"],
  "effort_hours": 3,
  "risk": "low/medium/high",
  "priority": 8,
  "specific_actions": ["action 1", "action 2"]
}}"""

        result = await self.llm.ask_json(prompt, max_tokens=500)
        return result if isinstance(result, dict) else {"verdict": "unknown"}

    # ─── Utilities ───────────────────────────────────

    def _save_analysis(self, path: Path, data: dict):
        """Save analysis to JSON with fsync."""
        content = json.dumps(data, indent=2, default=str)
        with open(path, "w") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())

    async def _cleanup_clone(self, safe_name: str):
        """Remove cloned repo to save disk space (keep analysis JSON)."""
        clone_path = CLONE_DIR / safe_name
        if clone_path.exists():
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    ["rm", "-rf", str(clone_path)],
                    capture_output=True,
                    timeout=30,
                )
                log.debug(f"    Cleaned up clone: {safe_name}")
            except Exception:
                pass
