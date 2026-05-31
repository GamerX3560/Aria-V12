"""CLI smoke tests for Phase F + E."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class FetchRegisterCLITests(unittest.TestCase):
    """`aria fetch register <name>` is idempotent and returns 0/1 cleanly."""

    def test_unknown_adapter_returns_2(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "core.auto_fetch_cli", "register", "doesnotexist"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 2)


class ImproveStatusCLITests(unittest.TestCase):
    """`aria improve status` always returns 0 with a JSON payload."""

    def test_status_runs(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "core.self_improvement_cli", "status"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertIn("config", payload)
        self.assertIn("queue", payload)


class ImproveQueueCLITests(unittest.TestCase):
    """`aria improve queue` prints last N queue lines or '(queue empty)'."""

    def test_queue_command_runs(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "core.self_improvement_cli",
                "queue",
                "-n",
                "3",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        # Either "(queue empty)" or actual JSON lines
        self.assertTrue(
            proc.stdout.strip() == "(queue empty)"
            or all(_is_json(line) for line in proc.stdout.strip().splitlines())
        )


def _is_json(s: str) -> bool:
    try:
        json.loads(s)
        return True
    except Exception:
        return False


if __name__ == "__main__":
    unittest.main()
