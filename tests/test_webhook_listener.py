"""Tests for services/webhook_listener — Phase T."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from services import webhook_listener as wl  # noqa: E402


# ─────────────────────────────────────────────────────────────────────
#  Signature verification
# ─────────────────────────────────────────────────────────────────────


class GithubSignatureTests(unittest.TestCase):
    def test_valid_signature_passes(self) -> None:
        secret = "supersecret"
        body = b'{"ref":"refs/heads/main"}'
        digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertTrue(
            wl.verify_github_signature(secret, f"sha256={digest}", body)
        )

    def test_wrong_signature_fails(self) -> None:
        self.assertFalse(
            wl.verify_github_signature(
                "supersecret", "sha256=00" * 32, b'{"x":1}'
            )
        )

    def test_no_prefix_fails(self) -> None:
        body = b"{}"
        digest = hmac.new(b"s", body, hashlib.sha256).hexdigest()
        self.assertFalse(wl.verify_github_signature("s", digest, body))


class BearerVerifyTests(unittest.TestCase):
    def test_match(self) -> None:
        self.assertTrue(wl.verify_bearer("topsecret", "Bearer topsecret"))

    def test_mismatch(self) -> None:
        self.assertFalse(wl.verify_bearer("topsecret", "Bearer otherwise"))

    def test_missing_prefix(self) -> None:
        self.assertFalse(wl.verify_bearer("topsecret", "topsecret"))


class StripeSignatureTests(unittest.TestCase):
    def test_valid(self) -> None:
        secret = "stripesecret"
        body = b'{"type":"charge.succeeded"}'
        ts = str(int(time.time()))
        sig = hmac.new(
            secret.encode(), f"{ts}.".encode() + body, hashlib.sha256
        ).hexdigest()
        header = f"t={ts},v1={sig}"
        self.assertTrue(wl.verify_stripe_signature(secret, header, body))

    def test_old_timestamp_rejected(self) -> None:
        secret = "x"
        body = b"{}"
        ts = str(int(time.time()) - 1000)  # 16 minutes old
        sig = hmac.new(
            secret.encode(), f"{ts}.".encode() + body, hashlib.sha256
        ).hexdigest()
        header = f"t={ts},v1={sig}"
        self.assertFalse(wl.verify_stripe_signature(secret, header, body, tolerance_s=300))


# ─────────────────────────────────────────────────────────────────────
#  Replay-protection ring buffer
# ─────────────────────────────────────────────────────────────────────


class DedupeBufferTests(unittest.TestCase):
    def test_first_seen_returns_false(self) -> None:
        buf = wl._DedupeBuffer()
        self.assertFalse(buf.seen("github", "abc"))

    def test_second_seen_returns_true(self) -> None:
        buf = wl._DedupeBuffer()
        buf.seen("github", "abc")
        self.assertTrue(buf.seen("github", "abc"))

    def test_per_channel_isolation(self) -> None:
        buf = wl._DedupeBuffer()
        buf.seen("github", "abc")
        self.assertFalse(buf.seen("tasker", "abc"))


# ─────────────────────────────────────────────────────────────────────
#  Synthetic prompt construction
# ─────────────────────────────────────────────────────────────────────


class SyntheticPromptTests(unittest.TestCase):
    def test_github_push(self) -> None:
        out = wl.build_synthetic_prompt(
            "github",
            {
                "__event_type": "push",
                "ref": "refs/heads/main",
                "repository": {"full_name": "alice/repo"},
                "sender": {"login": "alice"},
                "commits": [{"sha": "x"}, {"sha": "y"}],
            },
        )
        self.assertIn("alice", out)
        self.assertIn("alice/repo", out)
        self.assertIn("2 commit", out)

    def test_tasker(self) -> None:
        out = wl.build_synthetic_prompt("tasker", {"message": "phone is at 30%"})
        self.assertIn("tasker", out)
        self.assertIn("30%", out)

    def test_phone_notif_via_manual_channel(self) -> None:
        out = wl.build_synthetic_prompt(
            "manual",
            {
                "kind": "phone_notif",
                "app": "WhatsApp",
                "title": "Pranay",
                "body": "running late, see you at 7",
            },
        )
        self.assertIn("[webhook:phone] notif from WhatsApp", out)
        self.assertIn("Pranay", out)
        self.assertIn("running late", out)


# ─────────────────────────────────────────────────────────────────────
#  End-to-end FastAPI client tests
# ─────────────────────────────────────────────────────────────────────


class WebhookE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self.dispatched: list[tuple[str, str]] = []

        async def fake_brain(prompt: str, channel: str) -> None:
            self.dispatched.append((prompt, channel))

        self._tmpdir = tempfile.TemporaryDirectory()
        audit_path = Path(self._tmpdir.name) / "webhooks.jsonl"

        self.app = wl.build_app(
            secrets={
                "github": "ghs_secret",
                "tasker": "tasker_secret",
                "manual": "manual_secret",
            },
            audit_path=audit_path,
            brain_callback=fake_brain,
        )
        self.client = TestClient(self.app)
        self.audit_path = audit_path

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_health(self) -> None:
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertIn("github", body["channels"])

    def test_github_valid_signature_dispatches(self) -> None:
        body = json.dumps(
            {
                "ref": "refs/heads/main",
                "repository": {"full_name": "alice/repo"},
                "sender": {"login": "alice"},
                "commits": [{"sha": "x"}],
            }
        ).encode("utf-8")
        digest = hmac.new(b"ghs_secret", body, hashlib.sha256).hexdigest()
        resp = self.client.post(
            "/webhook/github",
            content=body,
            headers={
                "X-Hub-Signature-256": f"sha256={digest}",
                "X-GitHub-Event": "push",
                "X-GitHub-Delivery": "deliv-1",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(len(self.dispatched), 1)
        prompt, channel = self.dispatched[0]
        self.assertIn("github", prompt)
        self.assertIn("alice/repo", prompt)
        self.assertEqual(channel, "github")

    def test_github_bad_signature_401(self) -> None:
        body = b'{"x":1}'
        resp = self.client.post(
            "/webhook/github",
            content=body,
            headers={
                "X-Hub-Signature-256": "sha256=00" * 32,
                "X-GitHub-Event": "push",
                "X-GitHub-Delivery": "deliv-bad",
            },
        )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(self.dispatched, [])

    def test_tasker_bearer_dispatches(self) -> None:
        resp = self.client.post(
            "/webhook/tasker",
            json={"message": "phone is at 25%"},
            headers={
                "Authorization": "Bearer tasker_secret",
                "X-Delivery-Id": "tasker-1",
            },
        )
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(len(self.dispatched), 1)

    def test_dedupe_returns_200_no_dispatch(self) -> None:
        body = json.dumps({"x": 1}).encode("utf-8")
        digest = hmac.new(b"ghs_secret", body, hashlib.sha256).hexdigest()
        headers = {
            "X-Hub-Signature-256": f"sha256={digest}",
            "X-GitHub-Event": "push",
            "X-GitHub-Delivery": "dedupe-1",
        }
        r1 = self.client.post("/webhook/github", content=body, headers=headers)
        r2 = self.client.post("/webhook/github", content=body, headers=headers)
        self.assertEqual(r1.status_code, 202)
        self.assertEqual(r2.status_code, 200)  # duplicate
        self.assertEqual(len(self.dispatched), 1)

    def test_unknown_channel_404(self) -> None:
        resp = self.client.post(
            "/webhook/whatever",
            content=b"{}",
            headers={"Authorization": "Bearer x"},
        )
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()
