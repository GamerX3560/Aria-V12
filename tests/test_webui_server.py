"""Tests for services/webui_server — Phase J."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from services import webui_server as wui  # noqa: E402


class StaticAssetTests(unittest.TestCase):
    def setUp(self):
        self.app = wui.build_app(secret="testsecret", brain_callback=lambda t: "ok")
        self.client = TestClient(self.app)

    def test_index_html(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("<title>ARIA</title>", r.text)
        self.assertIn("manifest.webmanifest", r.text)

    def test_manifest(self):
        r = self.client.get("/pwa/manifest.webmanifest")
        self.assertEqual(r.status_code, 200)
        self.assertIn("ARIA", r.text)
        self.assertIn("standalone", r.text)

    def test_service_worker(self):
        r = self.client.get("/pwa/service-worker.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("aria-v1", r.text)

    def test_icon_returns_png(self):
        r = self.client.get("/pwa/icon-512.png")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "image/png")


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.app = wui.build_app(secret="topsecret", brain_callback=lambda t: "reply")
        self.client = TestClient(self.app)

    def test_health_no_auth_returns_401(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 401)

    def test_health_with_auth(self):
        r = self.client.get("/api/health", headers={"Authorization": "Bearer topsecret"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("brain_reachable", r.json())

    def test_chat_no_auth_returns_401(self):
        r = self.client.post("/api/chat", json={"text": "hi"})
        self.assertEqual(r.status_code, 401)

    def test_chat_wrong_secret_returns_401(self):
        r = self.client.post(
            "/api/chat", json={"text": "hi"}, headers={"Authorization": "Bearer wrong"}
        )
        self.assertEqual(r.status_code, 401)

    def test_no_secret_returns_503(self):
        app = wui.build_app(secret="", brain_callback=lambda t: "x")
        client = TestClient(app)
        self.assertEqual(
            client.get("/api/health").status_code, 503
        )


class ChatStreamTests(unittest.TestCase):
    def test_chat_streams_done(self):
        async def fake_brain(text: str) -> str:
            return f"Echo: {text}"

        app = wui.build_app(secret="abc", brain_callback=fake_brain)
        client = TestClient(app)
        r = client.post(
            "/api/chat",
            json={"text": "ping"},
            headers={"Authorization": "Bearer abc"},
        )
        self.assertEqual(r.status_code, 200)
        body = r.text
        self.assertIn('"type": "done"', body)
        self.assertIn("Echo: ping", body)

    def test_chat_empty_text_returns_400(self):
        app = wui.build_app(secret="abc", brain_callback=lambda t: "x")
        client = TestClient(app)
        r = client.post(
            "/api/chat",
            json={"text": ""},
            headers={"Authorization": "Bearer abc"},
        )
        self.assertEqual(r.status_code, 400)

    def test_chat_brain_error_streams_error_event(self):
        async def boom(text: str) -> str:
            raise RuntimeError("model timed out")

        app = wui.build_app(secret="abc", brain_callback=boom)
        client = TestClient(app)
        r = client.post(
            "/api/chat",
            json={"text": "ping"},
            headers={"Authorization": "Bearer abc"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertIn('"type": "error"', r.text)


class BearerVerifyTests(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(wui._verify_bearer("s", "Bearer s"))

    def test_invalid(self):
        self.assertFalse(wui._verify_bearer("s", "Bearer x"))
        self.assertFalse(wui._verify_bearer("s", "s"))
        self.assertFalse(wui._verify_bearer("", "Bearer s"))


if __name__ == "__main__":
    unittest.main()
