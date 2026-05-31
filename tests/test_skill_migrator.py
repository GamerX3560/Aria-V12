"""Unit tests for tools/skill_migrator.py.

Builds a fake flat skills tree under TemporaryDirectory, runs the
migrator on it, asserts apply + revert round-trip, and verifies the
runpy shim reproduces stdout from the original.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.skill_migrator import (
    apply_plans,
    build_plans,
    infer_priority,
    infer_tags,
    infer_tos_risk,
    infer_trust_tier,
    revert_all,
)


SAMPLE_REGISTRY = """
# Sample Skills Registry

- `python3 ~/aria/skills/email_agent.py --send|--read|--search` — Gmail send/read/search via Google API
- `python3 ~/aria/skills/voice_agent.py <whatsapp|telegram> "Contact"` — Make a voice call over Web WhatsApp or Telegram using Playwright
- `python3 ~/aria/skills/social_agent.py --tweet|--dm|--timeline` — Twitter/X automation via tweepy
- `python3 ~/aria/skills/self_improve_agent.py --full` — Full self-improvement sweep (research → evaluate → install)
"""


def _write_flat_skill(skills: Path, name: str, *, exit_code: int = 0, message: str | None = None) -> Path:
    body = (
        '#!/usr/bin/env python3\n'
        f'"""Auto-imported skill {name}."""\n'
        'import sys\n'
        f'print("ok-{name}")\n'
        f'sys.exit({exit_code})\n'
    )
    p = skills / f"{name}.py"
    p.write_text(body)
    p.chmod(0o755)
    return p


def _hash_dir(root: Path) -> dict[str, str]:
    """Hash every file under ``root`` for byte-exact comparison."""
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        out[str(rel)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class TestHeuristics(unittest.TestCase):
    def test_priority(self) -> None:
        self.assertEqual(infer_priority("voice_agent", "voice call helper"), "VOICE")
        self.assertEqual(
            infer_priority("self_improve_agent", "full self-improvement sweep"), "SERVICE"
        )
        self.assertEqual(infer_priority("batch_genesis", "batch process skills"), "BATCH")
        self.assertEqual(infer_priority("memory_agent", "store and recall facts"), "USER_INPUT")

    def test_trust_tier(self) -> None:
        from core.skill_schema import TrustTier

        self.assertEqual(
            infer_trust_tier("email_agent", "Gmail send/read/search"),
            TrustTier.OUTBOUND,
        )
        self.assertEqual(
            infer_trust_tier("desktop_agent", "ydotool keystroke automation"),
            TrustTier.REVERSIBLE,
        )
        # No false positive on "long-term memory" despite "rm" substring.
        self.assertEqual(
            infer_trust_tier("memory_agent", "Store/recall facts from long-term memory"),
            TrustTier.REVERSIBLE,
        )
        self.assertEqual(
            infer_trust_tier("evil_agent", "delete and wipe everything"),
            TrustTier.DESTRUCTIVE,
        )

    def test_tos_risk(self) -> None:
        self.assertEqual(infer_tos_risk("social_agent", "Twitter automation"), "high")
        self.assertEqual(infer_tos_risk("movies4u_downloader", "scraper"), "high")
        self.assertEqual(infer_tos_risk("memory_agent", "facts"), "low")

    def test_tags(self) -> None:
        tags = infer_tags("email_agent", "Gmail send/read/search via Google API")
        self.assertIn("communication", tags)


class TestMigrationRoundTrip(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.skills = Path(self.tmpdir.name)
        _write_flat_skill(self.skills, "email_agent")
        _write_flat_skill(self.skills, "voice_agent")
        _write_flat_skill(self.skills, "memory_agent")
        # Drop a plain test registry alongside.
        self.registry_md = self.skills.parent / "SKILLS_REGISTRY.md"
        self.registry_md.write_text(SAMPLE_REGISTRY)
        # Snapshot the pristine tree for byte-exact comparison.
        self.pristine = _hash_dir(self.skills)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_dry_run_does_not_write(self) -> None:
        plans = build_plans(self.skills, registry_md=self.registry_md)
        self.assertEqual(len(plans), 3)
        # Re-hash; nothing should have changed.
        self.assertEqual(_hash_dir(self.skills), self.pristine)

    def test_apply_creates_folders_and_shims(self) -> None:
        plans = build_plans(self.skills, registry_md=self.registry_md)
        backup_dir = self.skills / ".migration_backup"
        marker = self.skills / ".migration_marker.json"
        apply_plans(plans, backup_dir=backup_dir, marker_path=marker)

        for name in ("email_agent", "voice_agent", "memory_agent"):
            folder = self.skills / name
            self.assertTrue(folder.is_dir(), name)
            self.assertTrue((folder / "SKILL.md").exists(), name)
            self.assertTrue((folder / "skill.py").exists(), name)
            shim = self.skills / f"{name}.py"
            self.assertTrue(shim.exists(), name)
            shim_text = shim.read_text()
            self.assertIn("Backward-compat shim", shim_text)
            self.assertIn(f'"{name}" / "skill.py"', shim_text)
        self.assertTrue(backup_dir.is_dir())
        self.assertTrue(marker.exists())

    def test_apply_then_revert_byte_exact(self) -> None:
        plans = build_plans(self.skills, registry_md=self.registry_md)
        backup_dir = self.skills / ".migration_backup"
        marker = self.skills / ".migration_marker.json"
        apply_plans(plans, backup_dir=backup_dir, marker_path=marker)
        revert_all(skills_dir=self.skills, backup_dir=backup_dir, marker_path=marker)

        # Tree should match the pristine snapshot bit-for-bit.
        self.assertEqual(_hash_dir(self.skills), self.pristine)
        self.assertFalse(backup_dir.exists())
        self.assertFalse(marker.exists())

    def test_apply_is_idempotent(self) -> None:
        plans = build_plans(self.skills, registry_md=self.registry_md)
        backup_dir = self.skills / ".migration_backup"
        marker = self.skills / ".migration_marker.json"
        apply_plans(plans, backup_dir=backup_dir, marker_path=marker)

        # Second pass: build_plans should now produce zero plans, since
        # every skill is already a folder with SKILL.md.
        plans2 = build_plans(self.skills, registry_md=self.registry_md)
        self.assertEqual(plans2, [])

    def test_legacy_shim_executes_body(self) -> None:
        plans = build_plans(self.skills, registry_md=self.registry_md)
        backup_dir = self.skills / ".migration_backup"
        marker = self.skills / ".migration_marker.json"
        apply_plans(plans, backup_dir=backup_dir, marker_path=marker)

        shim = self.skills / "memory_agent.py"
        result = subprocess.run(
            [sys.executable, str(shim)], capture_output=True, text=True, timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok-memory_agent", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
