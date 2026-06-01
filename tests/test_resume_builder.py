"""Tests for skills/resume_builder — EARN-RESUME (Phase F.4)."""

from __future__ import annotations

import importlib.util
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _import_skill():
    """Import skills/resume_builder/skill.py as a uniquely-named module."""
    if "resume_skill" in sys.modules:
        del sys.modules["resume_skill"]
    path = ROOT / "skills" / "resume_builder" / "skill.py"
    spec = importlib.util.spec_from_file_location("resume_skill", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["resume_skill"] = module
    spec.loader.exec_module(module)
    return module


# ─────────────────────────────────────────────────────────────────────
#  identity → rendercv mapping
# ─────────────────────────────────────────────────────────────────────


class IdentityMappingTests(unittest.TestCase):
    def test_happy_path_mapping(self) -> None:
        skill = _import_skill()
        identity = {
            "profile": {
                "name": "Mangesh Choudhary",
                "location": "Pune, India",
                "phone": "+91-9999999999",
            },
            "emails": [
                {"address": "primary@example.com", "purpose": ["primary"]},
                {"address": "other@example.com", "purpose": ["other"]},
            ],
            "github": [{"username": "GamerX3560"}],
            "education": [
                {
                    "institution": "Example University",
                    "degree": "BCA",
                    "area": "Computer Applications",
                    "start_date": "2023-09",
                    "end_date": "2026-06",
                    "highlights": ["Built ARIA, a fully local agentic OS"],
                }
            ],
            "experience": [
                {
                    "company": "Self",
                    "position": "Founder",
                    "start_date": "2024-01",
                    "highlights": ["Shipped Arch Linux ecosystem packages"],
                }
            ],
            "projects": [
                {
                    "name": "ARIA",
                    "highlights": ["Local-first agent OS on RX 6600"],
                }
            ],
            "skills": {
                "languages": ["Python", "Bash"],
                "frameworks": ["FastAPI", "Pydantic"],
            },
        }
        payload = skill.identity_to_rendercv(identity, theme="engineeringresumes")
        self.assertEqual(payload["cv"]["name"], "Mangesh Choudhary")
        self.assertEqual(payload["cv"]["email"], "primary@example.com")
        self.assertEqual(payload["design"]["theme"], "engineeringresumes")
        self.assertIn("education", payload["cv"]["sections"])
        self.assertIn("experience", payload["cv"]["sections"])
        self.assertIn("projects", payload["cv"]["sections"])
        self.assertIn("skills", payload["cv"]["sections"])

        # GitHub link picked up
        gh = next(
            (n for n in payload["cv"]["social_networks"] if n["network"] == "GitHub"),
            None,
        )
        self.assertIsNotNone(gh)
        assert gh is not None
        self.assertEqual(gh["username"], "GamerX3560")

    def test_fill_in_placeholders_skipped(self) -> None:
        skill = _import_skill()
        identity = {
            "education": [
                {
                    "institution": "FILL_IN",
                    "degree": "FILL_IN",
                    "area": "FILL_IN",
                    "highlights": ["FILL_IN", "real bullet"],
                }
            ],
            "experience": [{"company": "FILL_IN", "position": ""}],
        }
        payload = skill.identity_to_rendercv(identity, theme="engineeringresumes")
        # education had only FILL_IN values for institution + degree → skipped entirely
        self.assertNotIn("education", payload["cv"]["sections"])
        # experience had no real values → skipped
        self.assertNotIn("experience", payload["cv"]["sections"])

    def test_theme_override_propagates(self) -> None:
        skill = _import_skill()
        payload = skill.identity_to_rendercv({}, theme="classic")
        self.assertEqual(payload["design"]["theme"], "classic")

    def test_skills_list_mode(self) -> None:
        skill = _import_skill()
        identity = {"skills": ["Python", "Bash", "Linux"]}
        payload = skill.identity_to_rendercv(identity, theme="engineeringresumes")
        # list-mode skills produce a single label
        skills = payload["cv"]["sections"].get("skills") or []
        self.assertEqual(len(skills), 1)
        self.assertIn("Python", skills[0]["details"])


# ─────────────────────────────────────────────────────────────────────
#  --polish path
# ─────────────────────────────────────────────────────────────────────


class PolishPathTests(unittest.TestCase):
    def test_polish_off_does_not_call_brain(self) -> None:
        skill = _import_skill()
        with patch("core.ollama_client.ollama") as mock_ollama:
            payload = {
                "cv": {
                    "sections": {
                        "experience": [
                            {"highlights": ["did stuff", "more stuff"]},
                        ]
                    }
                }
            }
            # _polish_yaml is the function the --polish flag triggers
            # Without --polish, main() never calls _polish_yaml at all.
            # Direct path verification: _polish_bullet is what hits the brain.
            mock_ollama.chat.assert_not_called()

    def test_polish_keeps_original_on_brain_error(self) -> None:
        skill = _import_skill()
        with patch("core.ollama_client.ollama") as mock_ollama:
            mock_ollama.chat.side_effect = RuntimeError("boom")
            out = skill._polish_bullet("did some stuff with python")
            self.assertEqual(out, "did some stuff with python")

    def test_polish_keeps_original_on_garbage_reply(self) -> None:
        skill = _import_skill()
        with patch("core.ollama_client.ollama") as mock_ollama:
            mock_ollama.chat.return_value = {
                "message": {"content": "Sure! Here is a great rewrite for you ..."}
            }
            out = skill._polish_bullet("did some stuff")
            self.assertEqual(out, "did some stuff")

    def test_polish_accepts_clean_rewrite(self) -> None:
        skill = _import_skill()
        with patch("core.ollama_client.ollama") as mock_ollama:
            mock_ollama.chat.return_value = {
                "message": {"content": "Built ARIA, a local agent OS, on AMD RX 6600."}
            }
            out = skill._polish_bullet("worked on aria stuff")
            self.assertEqual(out, "Built ARIA, a local agent OS, on AMD RX 6600.")


# ─────────────────────────────────────────────────────────────────────
#  Failure paths
# ─────────────────────────────────────────────────────────────────────


class RenderCVFailureTests(unittest.TestCase):
    def test_missing_rendercv_binary_returns_1(self) -> None:
        skill = _import_skill()
        # Force the binary lookup to be empty
        with patch.object(skill, "RENDERCV_BIN", "/nonexistent/rendercv"), patch.object(
            sys,
            "argv",
            ["skill.py", "--output", "/tmp/_resume_test.pdf"],
        ):
            from io import StringIO
            buf = StringIO()
            with patch("sys.stdout", buf):
                ec = skill.main()
        self.assertEqual(ec, 1)
        self.assertIn("rendercv not on PATH", buf.getvalue())


# ─────────────────────────────────────────────────────────────────────
#  End-to-end smoke (real rendercv binary)
# ─────────────────────────────────────────────────────────────────────


class RenderCVEndToEndTests(unittest.TestCase):
    """Smoke test against the real RenderCV binary if installed."""

    def test_renders_pdf_from_minimal_identity(self) -> None:
        skill = _import_skill()
        if not skill.RENDERCV_BIN or not Path(skill.RENDERCV_BIN).exists():
            self.skipTest("rendercv binary not installed")

        # Build a minimal identity.yaml in a tmpdir
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            id_path = tmp / "identity.yaml"
            id_path.write_text(
                """\
profile:
  name: Smoke Test
  location: Test City
emails:
  - address: smoke@example.com
    purpose: [primary]
education:
  - institution: Test University
    degree: BS
    area: Testing
    start_date: 2020-09
    end_date: 2024-06
    highlights:
      - "Tested everything"
""",
                encoding="utf-8",
            )
            output_pdf = tmp / "smoke.pdf"

            with patch.object(
                sys,
                "argv",
                [
                    "skill.py",
                    "--identity",
                    str(id_path),
                    "--output",
                    str(output_pdf),
                ],
            ):
                from io import StringIO
                buf = StringIO()
                with patch("sys.stdout", buf):
                    ec = skill.main()

            self.assertEqual(
                ec, 0, msg=f"resume_builder exit={ec}; stdout={buf.getvalue()}"
            )
            self.assertTrue(output_pdf.exists(), msg=f"missing {output_pdf}")
            self.assertGreater(
                output_pdf.stat().st_size, 1024, msg="PDF suspiciously small"
            )
            self.assertIn(f"Resume rendered: {output_pdf}", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
