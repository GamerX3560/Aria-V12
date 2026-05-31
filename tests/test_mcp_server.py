"""
ARIA v11 — MCP server unit tests
═══════════════════════════════════════════════════════
Verifies tool registration, schemas, and a few live tool invocations
without standing up the full stdio transport.
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class MCPServerToolsTest(unittest.TestCase):
    def test_seven_tools_registered(self):
        from services.mcp_server import MCP_TOOLS

        self.assertEqual(len(MCP_TOOLS), 7)
        names = {t["name"] for t in MCP_TOOLS}
        self.assertIn("aria.kg.query", names)
        self.assertIn("aria.exec.run", names)
        self.assertIn("aria.skills.run", names)
        self.assertIn("aria.diagnostics", names)
        self.assertIn("aria.prompts.rollback", names)

    def test_each_tool_has_schema_and_handler(self):
        import inspect

        from services.mcp_server import MCP_TOOLS

        for t in MCP_TOOLS:
            self.assertIn("name", t)
            self.assertIn("description", t)
            self.assertIn("input_schema", t)
            self.assertIn("handler", t)
            self.assertTrue(inspect.iscoroutinefunction(t["handler"]))


class MCPToolBehaviorTest(unittest.IsolatedAsyncioTestCase):
    async def test_kg_query_returns_string(self):
        from services.mcp_server import tool_kg_query

        out = await tool_kg_query({"query": "Mangesh"})
        self.assertIsInstance(out, str)
        # Either there are matches or the polite empty string. Both valid.
        self.assertTrue(out)

    async def test_kg_query_missing_arg_returns_error(self):
        from services.mcp_server import tool_kg_query

        out = await tool_kg_query({})
        self.assertIn("ERROR", out)

    async def test_skills_run_unknown_skill(self):
        from services.mcp_server import tool_skills_run

        out = await tool_skills_run({"name": "definitely_not_a_real_skill_xyz"})
        self.assertIn("ERROR", out)

    async def test_prompts_rollback_missing_name(self):
        from services.mcp_server import tool_prompts_rollback

        out = await tool_prompts_rollback({})
        self.assertIn("ERROR", out)

    async def test_prompts_rollback_calls_revert(self):
        with patch(
            "core.prompt_versions.revert_last_promotion",
            return_value="✅ stub",
        ) as m:
            from services.mcp_server import tool_prompts_rollback

            out = await tool_prompts_rollback({"name": "voice_intent"})
        m.assert_called_once_with("voice_intent")
        self.assertIn("stub", out)

    async def test_diagnostics_tool_runs(self):
        from services.mcp_server import tool_diagnostics

        report = await tool_diagnostics({})
        self.assertIn("Diagnostics Report", report)
        self.assertIn("Scheduler", report)


if __name__ == "__main__":
    unittest.main()
