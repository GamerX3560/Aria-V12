"""Unit tests for core/skill_registry.py.

Operates on a fixture skills tree under a TemporaryDirectory; no
filesystem dependence on the real ~/aria/skills. Vector search is
forced off so tests run offline.
"""

from __future__ import annotations

import os
import shutil
import textwrap
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from core.skill_registry import SkillRegistry
from core.skill_schema import (
    SkillFrontmatter,
    TrustTier,
    VerifierRule,
    render_skill_md,
)


def _write_skill(
    root: Path,
    name: str,
    description: str,
    *,
    body: str = "Body.\n",
    tags: list[str] | None = None,
    persona: bool = False,
    enabled: bool = True,
    status: str = "active",
) -> Path:
    fm = SkillFrontmatter(
        name=name,
        description=description,
        tags=tags or [],
        persona=persona,
        enabled=enabled,
        status=status,  # type: ignore[arg-type]
    )
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    skill_md = folder / "SKILL.md"
    skill_md.write_text(render_skill_md(fm, body, drop_defaults=False))
    body_path = folder / fm.body
    if not body_path.exists():
        body_path.write_text(
            "#!/usr/bin/env python3\n"
            f"# Stub body for skill {name}\n"
            'if __name__ == "__main__":\n'
            f'    print("ok {name}")\n'
        )
    return folder


class TestRegistryWalk(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.skills = Path(self.tmpdir.name)
        _write_skill(self.skills, "memory_agent", "Store and recall facts", tags=["memory"])
        _write_skill(self.skills, "email_agent", "Send and read emails", tags=["communication", "email"])
        _write_skill(self.skills, "browser_agent", "Drive a browser session for web tasks", tags=["web", "browser"])

        cache = self.skills / ".registry_cache.json"
        self.registry = SkillRegistry(
            self.skills,
            cache_path=cache,
            embed_cache_path=self.skills / ".embeddings.json",
            enable_vector=False,
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_walk_loads_all(self) -> None:
        n = self.registry.walk()
        self.assertEqual(n, 3)
        self.assertEqual({m.name for m in self.registry.list()}, {"memory_agent", "email_agent", "browser_agent"})

    def test_walk_writes_cache_snapshot(self) -> None:
        self.registry.walk()
        cache = self.skills / ".registry_cache.json"
        self.assertTrue(cache.exists())
        text = cache.read_text()
        self.assertIn("memory_agent", text)
        self.assertIn("email_agent", text)

    def test_get_returns_manifest(self) -> None:
        self.registry.walk()
        m = self.registry.get("email_agent")
        self.assertIsNotNone(m)
        self.assertEqual(m.frontmatter.description, "Send and read emails")

    def test_get_unknown_returns_none(self) -> None:
        self.registry.walk()
        self.assertIsNone(self.registry.get("nope"))

    def test_disabled_or_deferred_filtered_by_default(self) -> None:
        _write_skill(self.skills, "phone_agent_v2", "Phone (deferred)", status="deferred", enabled=False)
        self.registry.walk()
        names = {m.name for m in self.registry.list()}
        self.assertNotIn("phone_agent_v2", names)
        names_all = {m.name for m in self.registry.list(enabled_only=False)}
        self.assertIn("phone_agent_v2", names_all)


class TestRegistryReload(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.skills = Path(self.tmpdir.name)
        _write_skill(self.skills, "alpha", "alpha skill")
        _write_skill(self.skills, "beta", "beta skill")
        self.registry = SkillRegistry(
            self.skills,
            cache_path=self.skills / ".cache.json",
            embed_cache_path=self.skills / ".embed.json",
            enable_vector=False,
        )
        self.registry.walk()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_reload_picks_up_added_skill(self) -> None:
        _write_skill(self.skills, "gamma", "gamma skill")
        self.registry.reload()
        self.assertIsNotNone(self.registry.get("gamma"))

    def test_reload_picks_up_removed_skill(self) -> None:
        shutil.rmtree(self.skills / "alpha")
        self.registry.reload()
        self.assertIsNone(self.registry.get("alpha"))
        self.assertIsNotNone(self.registry.get("beta"))

    def test_reload_picks_up_edited_description(self) -> None:
        # Edit alpha's description.
        skill_md = self.skills / "alpha" / "SKILL.md"
        # Sleep so mtime increments on filesystems with 1 s resolution.
        time.sleep(1.05)
        fm = SkillFrontmatter(name="alpha", description="alpha — edited")
        skill_md.write_text(render_skill_md(fm, "Body\n", drop_defaults=False))
        self.registry.reload()
        m = self.registry.get("alpha")
        self.assertIsNotNone(m)
        self.assertEqual(m.frontmatter.description, "alpha — edited")

    def test_reload_named_only(self) -> None:
        # Add gamma, then reload only "alpha" — gamma should NOT appear.
        _write_skill(self.skills, "gamma", "gamma skill")
        self.registry.reload(name="alpha")
        self.assertIsNone(self.registry.get("gamma"))


class TestRegistryParseErrors(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.skills = Path(self.tmpdir.name)
        _write_skill(self.skills, "good_skill", "good skill")
        # Drop a malformed SKILL.md to confirm we skip-and-log instead
        # of crashing.
        bad = self.skills / "bad_skill"
        bad.mkdir()
        (bad / "SKILL.md").write_text("---\nname: Bad-Name\ndescription: oops\n---\n")
        self.registry = SkillRegistry(
            self.skills,
            cache_path=self.skills / ".cache.json",
            embed_cache_path=self.skills / ".embed.json",
            enable_vector=False,
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_walk_survives_bad_skill(self) -> None:
        n = self.registry.walk()
        self.assertEqual(n, 1)
        self.assertIsNotNone(self.registry.get("good_skill"))
        errors = self.registry.parse_errors()
        self.assertEqual(len(errors), 1)


class TestRegistrySearch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.skills = Path(self.tmpdir.name)
        _write_skill(self.skills, "email_agent", "Send and read emails via Gmail", tags=["email", "gmail"])
        _write_skill(self.skills, "browser_agent", "Drive a real browser session", tags=["web", "browser"])
        _write_skill(self.skills, "memory_agent", "Store and recall facts in long-term memory", tags=["memory"])
        _write_skill(self.skills, "file_intelligence", "Find and read files on disk", tags=["files"])
        self.registry = SkillRegistry(
            self.skills,
            cache_path=self.skills / ".cache.json",
            embed_cache_path=self.skills / ".embed.json",
            enable_vector=False,  # force keyword fallback in tests
        )
        self.registry.walk()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_search_email(self) -> None:
        results = self.registry.search("send an email", limit=2)
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].name, "email_agent")

    def test_search_files(self) -> None:
        results = self.registry.search("find files on disk", limit=2)
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].name, "file_intelligence")

    def test_search_browser(self) -> None:
        results = self.registry.search("automate a web browser", limit=2)
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].name, "browser_agent")

    def test_search_empty_query_returns_top_n(self) -> None:
        results = self.registry.search("", limit=2)
        self.assertEqual(len(results), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
