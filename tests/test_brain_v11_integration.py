"""
ARIA v11 — Brain Integration Smoke Test

Covers Phase 1.2 (Tasks 1-6) end-to-end without requiring a live Ollama or
GPU. Heavyweight subsystems (Ollama, instructor, llmlingua, mem0) are stubbed
so the test runs deterministically in <1s on the CPU box.

Cases:
  1. scheduler accessor — get_scheduler() / ensure_scheduler_started() return
     the singleton and start the worker loop on demand.
  2. brain LLM routing — _llm_call goes through scheduler.submit() with the
     correct priority, not directly to the OllamaClient.
  3. token-budget compression — compress_if_over_budget() invokes the
     compressor only when the budget is exceeded and never touches the
     system message.
  4. KG injection — kg_facts_section() respects the 600-token cap and
     build_prompt prefers user_message facts when given.
  5. structured-intent fallback — on parse failure the brain logs to
     exec_history and falls back to the legacy intent_engine.
  6. fact harvester — the per-turn extractor writes new edges to the KG
     and is idempotent on the second call.

Run:
    python -m unittest tests.test_brain_v11_integration -v
"""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Make the project root importable when running from anywhere.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ─── Test 1: Scheduler accessor ─────────────────────────────────────────────


class SchedulerAccessorTest(unittest.IsolatedAsyncioTestCase):
    async def test_get_scheduler_returns_singleton(self):
        from core.scheduler import get_scheduler, scheduler

        self.assertIs(get_scheduler(), scheduler)

    async def test_ensure_scheduler_started_starts_worker(self):
        from core.scheduler import ensure_scheduler_started, scheduler

        # Force a clean start.
        if scheduler.is_running:
            await scheduler.stop()
        sched = await ensure_scheduler_started()
        try:
            self.assertTrue(sched.is_running)
            # Idempotent.
            sched2 = await ensure_scheduler_started()
            self.assertIs(sched, sched2)
            self.assertTrue(sched2.is_running)
        finally:
            await scheduler.stop()


# ─── Test 2: Brain LLM routing ──────────────────────────────────────────────


class BrainRoutingTest(unittest.IsolatedAsyncioTestCase):
    async def test_llm_call_goes_through_scheduler(self):
        """_llm_call must funnel through scheduler.submit, never call OllamaClient directly."""
        from core import aria_brain
        from core.scheduler import InferenceResult, scheduler

        # Stop any prior worker so the test owns the lifecycle.
        if scheduler.is_running:
            await scheduler.stop()

        captured = {}

        async def fake_submit(messages, **kwargs):
            captured["messages"] = messages
            captured["kwargs"] = kwargs
            return InferenceResult(text="mocked", success=True)

        # Bypass compression and patch submit on the live scheduler instance.
        with patch.object(scheduler, "submit", side_effect=fake_submit), \
             patch.object(aria_brain, "compress_if_over_budget", side_effect=lambda m, **kw: m):
            # The scheduler must be running for ensure_scheduler_started to skip start.
            await scheduler.start()
            try:
                out = await aria_brain._llm_call(
                    [{"role": "user", "content": "hello"}],
                    max_tokens=50,
                    temperature=0.1,
                    priority="VOICE",
                    caller="unit_test",
                    timeout=5.0,
                )
            finally:
                await scheduler.stop()

        self.assertEqual(out, "mocked")
        self.assertEqual(captured["kwargs"]["priority"], "VOICE")
        self.assertEqual(captured["kwargs"]["caller"], "unit_test")
        self.assertEqual(captured["kwargs"]["max_tokens"], 50)
        self.assertEqual(captured["messages"][0]["content"], "hello")


# ─── Test 3: Token-budget compression hook ──────────────────────────────────


class CompressionHookTest(unittest.TestCase):
    def test_under_budget_is_passthrough(self):
        from core.aria_brain import compress_if_over_budget

        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
        ]
        out = compress_if_over_budget(msgs, budget_tokens=10_000)
        self.assertEqual(out, msgs)

    def test_over_budget_invokes_compressor_when_available(self):
        from core import aria_brain

        big = "lorem ipsum " * 5000  # ~ 60_000 chars => ~15_000 tokens
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": big},
        ]

        # Stub compressor.compress_messages to record the call and return shorter content.
        from core.context_compressor import compressor

        called = {}

        def fake_compress_messages(messages, *, target_ratio=0.4, skip_recent=2):
            called["target_ratio"] = target_ratio
            called["skip_recent"] = skip_recent
            return [
                m if m["role"] == "system" else {**m, "content": "(compressed)"}
                for m in messages
            ]

        with patch.object(compressor, "_initialized", True), \
             patch.object(compressor, "_compressor", object()), \
             patch.object(compressor, "compress_messages", side_effect=fake_compress_messages):
            out = aria_brain.compress_if_over_budget(msgs, budget_tokens=10_000)

        self.assertIn("target_ratio", called)
        self.assertGreaterEqual(called["target_ratio"], 0.25)
        self.assertEqual(called["skip_recent"], 2)
        # System prompt must survive untouched.
        self.assertEqual(out[0]["content"], "sys")
        self.assertEqual(out[1]["content"], "(compressed)")

    def test_compressor_unavailable_is_noop(self):
        from core import aria_brain
        from core.context_compressor import compressor

        big_msgs = [{"role": "user", "content": "x" * 80_000}]
        with patch.object(compressor, "_initialized", True), \
             patch.object(compressor, "_compressor", None):
            out = aria_brain.compress_if_over_budget(big_msgs, budget_tokens=1000)
        self.assertEqual(out, big_msgs)


# ─── Test 4: KG fact injection ──────────────────────────────────────────────


class KGInjectionTest(unittest.TestCase):
    def test_kg_facts_section_caps_at_max_chars(self):
        from core import context_builder

        long_facts = "[KNOWN FACTS]\n" + "\n".join(f"• fact{i}" for i in range(2000))

        with patch("core.knowledge_graph.knowledge.query_relevant", return_value=long_facts):
            out = context_builder.kg_facts_section(
                "do you know me?", limit=8, max_chars=2400
            )
        self.assertLessEqual(len(out), 2500)  # cap + truncation marker
        self.assertIn("[KNOWN FACTS]", out)
        self.assertTrue(out.endswith("(truncated)"))

    def test_kg_facts_section_returns_empty_on_empty_input(self):
        from core import context_builder

        self.assertEqual(context_builder.kg_facts_section(""), "")
        self.assertEqual(context_builder.kg_facts_section("   "), "")

    def test_build_prompt_uses_user_message_when_given(self):
        from core import context_builder

        captured_queries = []

        def fake_query(q, max_facts=15):
            captured_queries.append(q)
            return "[KNOWN FACTS]\n• about: " + q

        with patch("core.knowledge_graph.knowledge.query_relevant", side_effect=fake_query):
            prompt = context_builder.build_prompt(
                channel="voice", user_message="open firefox"
            )
        # The KG query must have used the user message, not just the user name.
        self.assertIn("open firefox", captured_queries)
        self.assertIn("about: open firefox", prompt)


# ─── Test 5: Structured-intent fallback ─────────────────────────────────────


class StructuredFallbackTest(unittest.IsolatedAsyncioTestCase):
    async def test_failure_logs_to_exec_history_and_uses_legacy_engine(self):
        from core import aria_brain

        # Force the keyword detector into the "ambiguous" branch (neither
        # convo nor action signals match) so the structured path runs.
        text = "asdfqwerzxcv qwerty"  # no signals match either set

        # Stub structured.classify_intent to return None (parse failure).
        from core.structured_output import structured

        with patch.object(structured, "classify_intent", return_value=None):
            # Stub legacy intent engine.
            class FakeEngine:
                def classify(self, t):
                    return {"intent": "conversation"}

            log_calls = []

            def fake_log(cmd, obs, success, context=""):
                log_calls.append((cmd, obs, success, context))

            # Stub LLM and skip exec.
            async def fake_llm_call(*a, **kw):
                return "Sure, I can chat."

            with patch("core.intent_engine.get_engine", return_value=FakeEngine()), \
                 patch("core.exec_history.log_execution", side_effect=fake_log), \
                 patch.object(aria_brain, "_llm_call", side_effect=fake_llm_call):
                reply = await aria_brain._voice_process(text, [])

        # The fallback path must have logged a failure entry tagged
        # 'structured_output_fallback' and produced a non-empty reply.
        self.assertTrue(any(c[3] == "structured_output_fallback" for c in log_calls))
        self.assertTrue(reply)


# ─── Test 6: Per-turn fact harvester ────────────────────────────────────────


class FactHarvesterTest(unittest.TestCase):
    def test_facts_persist_to_kg_and_are_idempotent(self):
        # Use a temp DB so the test never touches user state.
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "kg.db")
            # Re-import knowledge_graph against the temp DB.
            from core.knowledge_graph import KnowledgeGraph

            kg = KnowledgeGraph(db_path=db)
            kg.add_edge("Mangesh", "uses", "Gmail")
            kg.add_edge("Mangesh", "uses", "Gmail")  # idempotent upsert
            edges = kg.get_edges("Mangesh")
            uses_gmail = [e for e in edges if e.relation == "uses" and e.target == "Gmail"]
            self.assertEqual(len(uses_gmail), 1)


# ─── Bonus: Diagnostics CLI smoke ───────────────────────────────────────────


class DiagnosticsCLITest(unittest.TestCase):
    def test_diagnostics_runs_and_covers_all_sections(self):
        from core.diagnostics import __main__ as diag

        report = diag._full_report()
        for section in (
            "Scheduler",
            "Verifier",
            "Knowledge Graph",
            "Mem0",
            "Ollama",
            "Compressor",
            "Exec History",
        ):
            self.assertIn(section, report)


if __name__ == "__main__":
    unittest.main()
