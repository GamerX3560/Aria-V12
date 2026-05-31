"""
Nexus Findings Cache — Running context memory for massive research.

Problem: Each LLM call is stateless. As we discover 500+ tools across 15 targets,
the LLM has no memory of what it found in target 1 when it's analyzing target 5.

Solution: This module maintains a running "findings ledger" that:
  1. Accumulates key discoveries as they happen
  2. Writes them to disk (findings_log.md) in real-time
  3. Provides a compressed context summary the LLM can reference
  4. Writes per-target intermediate finding files
  5. Cross-links findings across targets

Storage:
  ~/aria/nexus_data/findings/
    ├── findings_log.md        # Complete running log (human-readable)
    ├── context_summary.json   # Compressed context for LLM
    ├── target_<name>.md       # Per-target findings (written during research)
    └── tools_discovered.json  # Master tool list
"""

import json
import os
import logging
from pathlib import Path
from datetime import datetime

log = logging.getLogger("Nexus.Findings")

DATA_DIR = Path.home() / "aria" / "nexus_data" / "findings"


class FindingsCache:
    """Running context memory — the LLM's long-term research memory."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.dir = DATA_DIR / run_id
        self.dir.mkdir(parents=True, exist_ok=True)

        self._log_path = self.dir / "findings_log.md"
        self._summary_path = self.dir / "context_summary.json"
        self._tools_path = self.dir / "tools_discovered.json"

        # In-memory state
        self._tools: dict[str, dict] = {}  # name -> {score, source, target}
        self._key_findings: list[str] = []  # Top observations
        self._target_summaries: dict[str, str] = {}  # target -> summary

        # Load existing if resuming
        self._load_existing()

    def _load_existing(self):
        if self._tools_path.exists():
            try:
                self._tools = json.loads(self._tools_path.read_text())
                log.info(f"[Findings] Resumed: {len(self._tools)} tools loaded")
            except Exception:
                pass
        if self._summary_path.exists():
            try:
                data = json.loads(self._summary_path.read_text())
                self._key_findings = data.get("key_findings", [])
                self._target_summaries = data.get("target_summaries", {})
            except Exception:
                pass

    # ─── Recording Findings ──────────────────────────

    def record_tool(
        self,
        name: str,
        score: int,
        source: str,
        target: str,
        description: str = "",
        extra: dict = None,
    ):
        """Record a discovered tool."""
        self._tools[name] = {
            "score": score,
            "source": source,
            "target": target,
            "description": description[:200],
            "found_at": datetime.now().isoformat(),
            **(extra or {}),
        }
        # Auto-save every 20 tools
        if len(self._tools) % 20 == 0:
            self._save_tools()

    def record_finding(self, finding: str):
        """Record a key research observation."""
        self._key_findings.append(f"[{datetime.now().strftime('%H:%M')}] {finding}")
        # Keep only last 100 findings in memory
        if len(self._key_findings) > 100:
            self._key_findings = self._key_findings[-100:]

    def record_target_complete(self, target: str, summary: str):
        """Record completion summary for a target capability."""
        self._target_summaries[target] = summary

        # Write per-target findings file
        # Sanitize target name to prevent FileNotFoundError from slashes or special chars
        safe_name = "".join([c if c.isalnum() else "_" for c in target.lower()])
        # collapse multiple underscores
        import re

        safe_name = re.sub(r"_+", "_", safe_name).strip("_")[:40]

        target_file = self.dir / f"target_{safe_name}.md"
        content = f"# Findings: {target}\n\n"
        content += f"**Completed:** {datetime.now().isoformat()}\n\n"
        content += f"## Summary\n{summary}\n\n"
        content += "## Tools Found\n"
        for name, info in self._tools.items():
            if info.get("target") == target:
                content += f"- **{name}** (score: {info['score']}) — {info.get('description', '')[:80]}\n"
        self._write_file(target_file, content)

    def append_log(self, message: str):
        """Append to the running findings log (human-readable)."""
        with open(self._log_path, "a") as f:
            f.write(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")

    # ─── Context for LLM ─────────────────────────────

    def get_context_for_llm(self, max_chars: int = 2000) -> str:
        """Get compressed context summary for LLM prompts.

        This is the crucial part — gives the LLM awareness of accumulated findings
        so it can cross-reference and avoid redundant research.
        """
        parts = []

        # Top tools found so far
        top_tools = sorted(
            self._tools.items(), key=lambda x: x[1].get("score", 0), reverse=True
        )[:15]
        if top_tools:
            parts.append("TOP TOOLS FOUND SO FAR:")
            for name, info in top_tools:
                parts.append(
                    f"  - {name} (score:{info['score']}, for:{info['target'][:20]})"
                )

        # Completed targets
        if self._target_summaries:
            parts.append(
                f"\nCOMPLETED TARGETS: {', '.join(self._target_summaries.keys())}"
            )

        # Recent key findings
        if self._key_findings:
            parts.append("\nRECENT FINDINGS:")
            for f in self._key_findings[-5:]:
                parts.append(f"  {f}")

        context = "\n".join(parts)
        return context[:max_chars]

    def get_all_tool_names(self) -> set[str]:
        """Return all discovered tool names (for deduplication)."""
        return set(self._tools.keys())

    # ─── Persistence ─────────────────────────────────

    def save_all(self):
        """Save everything to disk."""
        self._save_tools()
        self._save_summary()
        log.info(
            f"[Findings] Saved: {len(self._tools)} tools, "
            f"{len(self._key_findings)} findings, "
            f"{len(self._target_summaries)} targets"
        )

    def _save_tools(self):
        self._write_file(
            self._tools_path, json.dumps(self._tools, indent=2, default=str)
        )

    def _save_summary(self):
        data = {
            "key_findings": self._key_findings,
            "target_summaries": self._target_summaries,
            "tool_count": len(self._tools),
            "last_update": datetime.now().isoformat(),
        }
        self._write_file(self._summary_path, json.dumps(data, indent=2, default=str))

    def _write_file(self, path: Path, content: str):
        """Write with fsync for power-cut safety."""
        with open(path, "w") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())

    # ─── Statistics ──────────────────────────────────

    @property
    def stats(self) -> dict:
        return {
            "tools_discovered": len(self._tools),
            "key_findings": len(self._key_findings),
            "targets_complete": len(self._target_summaries),
            "high_score_tools": len(
                [t for t in self._tools.values() if t.get("score", 0) > 70]
            ),
        }
