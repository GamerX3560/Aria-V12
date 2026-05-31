"""
ARIA v11 — MCP server (Model Context Protocol)
═══════════════════════════════════════════════════════
Exposes ARIA's skills and core APIs as MCP tools so any MCP-compatible client
(Claude Desktop, Continue, Cursor, Aider, mcp-cli) can call them.

Why this matters:
  * Other AI tools can drive ARIA without touching its Python internals.
  * MCP keeps a stable, typed interface — clients don't break when the brain
    refactors.
  * Free and local: stdio transport, no network exposure, no API keys.

Run:
    python -m services.mcp_server   # stdio transport (Claude Desktop / Cursor)

Wire it into Claude Desktop by adding to
``~/.config/Claude/claude_desktop_config.json``:

    {
      "mcpServers": {
        "aria": {
          "command": "/home/gamerx/aria/.venv/bin/python",
          "args": ["-m", "services.mcp_server"],
          "cwd": "/home/gamerx/aria"
        }
      }
    }

Same shape works for Continue / Cursor / mcp-cli — the keys differ slightly
per client; consult each tool's MCP docs.

Tools exposed (initial set — see MCP_TOOLS below for the live list):
  * aria.kg.query              — search the SQLite knowledge graph
  * aria.kg.add_fact           — append an entity/edge fact
  * aria.exec.run              — run a verified shell command (safety-gated)
  * aria.skills.run            — invoke a named skill by argv
  * aria.diagnostics           — return the diagnostics report as plain text
  * aria.prompts.list          — list versioned prompts and active versions
  * aria.prompts.rollback      — rollback the last promotion of a prompt
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

ARIA_DIR = Path.home() / "aria"
sys.path.insert(0, str(ARIA_DIR))

log = logging.getLogger("ARIA.mcp")


def _check_mcp_available() -> bool:
    try:
        import mcp  # type: ignore  # noqa: F401
        from mcp.server import Server  # type: ignore  # noqa: F401
        from mcp.server.stdio import stdio_server  # type: ignore  # noqa: F401

        return True
    except ImportError:
        return False


# ─── Tool implementations ────────────────────────────────────────────────────
# Each handler is plain async. The MCP plumbing happens in `main()`.


async def tool_kg_query(arguments: dict) -> str:
    from core.knowledge_graph import knowledge

    query = arguments.get("query", "")
    limit = int(arguments.get("limit", 8))
    if not query:
        return "ERROR: missing 'query' argument"
    return knowledge.query_relevant(query, max_facts=limit) or "(no matches)"


async def tool_kg_add_fact(arguments: dict) -> str:
    from core.knowledge_graph import knowledge

    subject = arguments.get("subject")
    relation = arguments.get("relation")
    obj = arguments.get("object")
    if not (subject and relation and obj):
        return "ERROR: subject/relation/object are required"
    knowledge.add_edge(subject, relation, obj)
    return f"✅ added: {subject} --[{relation}]--> {obj}"


async def tool_exec_run(arguments: dict) -> str:
    from core.tool_executor import execute

    command = arguments.get("command", "")
    timeout = int(arguments.get("timeout", 30))
    if not command:
        return "ERROR: missing 'command' argument"
    # tool_executor.execute() is sync; push to a thread to keep the loop free.
    return await asyncio.to_thread(execute, command, timeout)


async def tool_skills_run(arguments: dict) -> str:
    """Invoke a skill by its filename (without .py) and forward argv."""
    from core.tool_executor import execute

    name = arguments.get("name", "")
    args = arguments.get("args", [])
    if not name:
        return "ERROR: missing 'name' argument"
    skill_path = ARIA_DIR / "skills" / f"{name}.py"
    if not skill_path.is_file():
        return f"ERROR: skill not found: {name}"
    args_str = " ".join(f'"{a}"' for a in args) if args else ""
    cmd = f"python3 {skill_path} {args_str}".strip()
    return await asyncio.to_thread(execute, cmd, 60)


async def tool_diagnostics(arguments: dict) -> str:
    from core.diagnostics import __main__ as diag

    return await asyncio.to_thread(diag._full_report)


async def tool_prompts_list(arguments: dict) -> str:
    from core.prompt_versions import get_store

    store = get_store()
    name = arguments.get("name")
    if name:
        versions = store.list_versions(name)
        if not versions:
            return f"(no versions for {name})"
        return "\n".join(
            f"{'★' if v.promoted else ' '} v{v.version} "
            f"score={v.score if v.score is not None else 'n/a'} "
            f"created_at={v.created_at:.0f}"
            for v in versions
        )
    # Aggregate view across all prompts.
    with store._conn() as conn:  # noqa: SLF001 (probe-only)
        rows = conn.execute(
            "SELECT name, version, score FROM prompts WHERE promoted = 1 ORDER BY name"
        ).fetchall()
    if not rows:
        return "(no prompts promoted yet)"
    return "\n".join(
        f"★ {n} v{v} score={s if s is not None else 'n/a'}" for n, v, s in rows
    )


async def tool_prompts_rollback(arguments: dict) -> str:
    from core.prompt_versions import revert_last_promotion

    name = arguments.get("name", "")
    if not name:
        return "ERROR: missing 'name' argument"
    return revert_last_promotion(name)


MCP_TOOLS: list[dict] = [
    {
        "name": "aria.kg.query",
        "description": "Search ARIA's SQLite knowledge graph for facts relevant to a query.",
        "handler": tool_kg_query,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text query"},
                "limit": {"type": "integer", "default": 8},
            },
            "required": ["query"],
        },
    },
    {
        "name": "aria.kg.add_fact",
        "description": "Append a (subject, relation, object) edge to the knowledge graph (idempotent).",
        "handler": tool_kg_add_fact,
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "relation": {"type": "string"},
                "object": {"type": "string"},
            },
            "required": ["subject", "relation", "object"],
        },
    },
    {
        "name": "aria.exec.run",
        "description": "Run a shell command with ARIA's safety gates and verification engine. NOT for destructive actions.",
        "handler": tool_exec_run,
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout": {"type": "integer", "default": 30},
            },
            "required": ["command"],
        },
    },
    {
        "name": "aria.skills.run",
        "description": "Invoke an ARIA skill by name (matches a file under ~/aria/skills/) with optional argv.",
        "handler": tool_skills_run,
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Skill name without .py"},
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "aria.diagnostics",
        "description": "Return ARIA's full diagnostics report (scheduler, KG, Ollama, prompts, exec history).",
        "handler": tool_diagnostics,
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "aria.prompts.list",
        "description": "List prompt versions. Pass a 'name' for one prompt's history; omit it for the active set.",
        "handler": tool_prompts_list,
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
        },
    },
    {
        "name": "aria.prompts.rollback",
        "description": "Roll back the most recent promotion of a named prompt.",
        "handler": tool_prompts_rollback,
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
]


# ─── MCP plumbing ────────────────────────────────────────────────────────────


async def _serve() -> None:
    from mcp.server import Server  # type: ignore
    from mcp.server.stdio import stdio_server  # type: ignore
    from mcp.types import TextContent, Tool  # type: ignore

    app = Server("aria")

    @app.list_tools()
    async def list_tools() -> list[Tool]:
        return [
            Tool(
                name=t["name"],
                description=t["description"],
                inputSchema=t["input_schema"],
            )
            for t in MCP_TOOLS
        ]

    @app.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[TextContent]:
        for t in MCP_TOOLS:
            if t["name"] == name:
                try:
                    out = await t["handler"](arguments or {})
                except Exception as e:
                    out = f"ERROR: {type(e).__name__}: {e}"
                return [TextContent(type="text", text=str(out)[:8000])]
        return [TextContent(type="text", text=f"ERROR: unknown tool: {name}")]

    log.info("🛰️  ARIA MCP server listening on stdio")
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    if not _check_mcp_available():
        sys.stderr.write(
            "mcp not installed. pip install mcp\n"
            "Run after install: python -m services.mcp_server\n"
        )
        return 1
    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
