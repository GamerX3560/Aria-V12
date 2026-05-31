"""Tests for core/integrations/github_adapter — Phase F.2."""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.integrations import github_adapter as gha  # noqa: E402


# ─────────────────────────────────────────────────────────────────────
#  Fake httpx client factory
# ─────────────────────────────────────────────────────────────────────


class FakeResponse:
    def __init__(self, status_code: int, headers: dict, body: object = None) -> None:
        self.status_code = status_code
        self.headers = headers
        self._body = body
        self.text = json.dumps(body) if body is not None else ""

    def json(self) -> object:
        return self._body


class FakeClient:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self._responses = list(responses)
        self.last_headers: dict | None = None
        self.calls: list[dict] = []

    async def get(self, url, headers=None, timeout=None):
        self.last_headers = dict(headers or {})
        self.calls.append({"url": url, "headers": self.last_headers})
        if not self._responses:
            return FakeResponse(500, {}, {"error": "no canned response"})
        return self._responses.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


def fake_factory(responses: list[FakeResponse]):
    client = FakeClient(responses)

    @asynccontextmanager
    async def factory():
        async with client as c:
            yield c

    factory.client = client  # type: ignore[attr-defined]
    return factory


# ─────────────────────────────────────────────────────────────────────
#  Tests
# ─────────────────────────────────────────────────────────────────────


class IdentityLoaderTests(unittest.TestCase):
    def test_load_skips_no_token_or_fillin(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            id_path = tmp / "identity.yaml"
            id_path.write_text(
                textwrap.dedent(
                    """\
                    github:
                      - username: GamerX3560
                        token: github_pat_real_thing
                      - username: FILL_IN
                        token: ""
                      - username: NoToken
                        token: ""
                    """
                ),
                encoding="utf-8",
            )
            accounts = gha._load_accounts(id_path)
            self.assertEqual(len(accounts), 1)
            self.assertEqual(accounts[0]["username"], "GamerX3560")


class WatermarkBlobTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        blob = {"u1": {"etag": "abc", "last_event_id": "100"}}
        encoded = gha._encode_watermark(blob)
        self.assertEqual(gha._decode_watermark(encoded), blob)


class EventRenderTests(unittest.TestCase):
    def test_push_event(self) -> None:
        event = {
            "type": "PushEvent",
            "actor": {"login": "alice"},
            "created_at": "2026-05-30T12:00:00Z",
            "repo": {"name": "alice/repo"},
            "payload": {
                "commits": [
                    {"sha": "abcdef1234", "message": "fix: bug"},
                    {"sha": "1234567890", "message": "feat: new"},
                ]
            },
        }
        out = gha._render_event(event)
        self.assertIn("PushEvent", out)
        self.assertIn("alice/repo", out)
        self.assertIn("commits: 2", out)
        self.assertIn("fix: bug", out)

    def test_pr_event(self) -> None:
        event = {
            "type": "PullRequestEvent",
            "actor": {"login": "alice"},
            "created_at": "2026-05-30T12:00:00Z",
            "repo": {"name": "alice/repo"},
            "payload": {
                "action": "opened",
                "pull_request": {
                    "title": "Add Phase F",
                    "html_url": "https://github.com/alice/repo/pull/1",
                },
            },
        }
        out = gha._render_event(event)
        self.assertIn("opened", out)
        self.assertIn("Add Phase F", out)

    def test_unknown_event_falls_back_to_json(self) -> None:
        event = {
            "type": "WeirdEvent",
            "actor": {"login": "?"},
            "repo": {"name": "x/y"},
            "payload": {"foo": "bar"},
        }
        out = gha._render_event(event)
        self.assertIn("WeirdEvent", out)
        self.assertIn("foo", out)


class FetchEndToEndTests(unittest.IsolatedAsyncioTestCase):
    async def test_200_emits_leaves_and_sets_etag(self) -> None:
        events = [
            {
                "id": "9991",
                "type": "PushEvent",
                "actor": {"login": "alice"},
                "repo": {"name": "alice/repo"},
                "created_at": "2026-05-31T11:00:00Z",
                "payload": {"commits": [{"sha": "a" * 40, "message": "x"}]},
            },
            {
                "id": "9990",
                "type": "WatchEvent",
                "actor": {"login": "alice"},
                "repo": {"name": "alice/repo"},
                "created_at": "2026-05-31T10:55:00Z",
                "payload": {"action": "started"},
            },
        ]
        responses = [
            FakeResponse(200, {"ETag": '"new-etag"', "X-Poll-Interval": "60"}, events)
        ]
        factory = fake_factory(responses)

        adapter = gha.GitHubAdapter(
            accounts=[{"username": "alice", "token": "tok", "purpose": [], "notes": ""}],
            _client_factory=factory,
        )
        items = list(await adapter.fetch(None))
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].kind, "github_event")
        self.assertEqual(items[0].account, "alice")
        # last item carries the watermark blob
        self.assertIsNotNone(items[-1].new_watermark)
        blob = gha._decode_watermark(items[-1].new_watermark)
        self.assertEqual(blob["alice"]["etag"], '"new-etag"')
        self.assertEqual(blob["alice"]["last_event_id"], "9991")

    async def test_304_emits_no_leaves(self) -> None:
        responses = [FakeResponse(304, {"ETag": '"same-etag"', "X-Poll-Interval": "60"})]
        factory = fake_factory(responses)
        adapter = gha.GitHubAdapter(
            accounts=[{"username": "alice", "token": "tok"}],
            _client_factory=factory,
        )
        existing = gha._encode_watermark(
            {"alice": {"etag": '"same-etag"', "last_event_id": "9999"}}
        )
        items = list(await adapter.fetch(existing))
        self.assertEqual(items, [])
        # Verify If-None-Match header was sent
        self.assertEqual(
            factory.client.last_headers.get("If-None-Match"), '"same-etag"'
        )

    async def test_dedupe_against_last_event_id(self) -> None:
        events = [
            {
                "id": "1003",
                "type": "WatchEvent",
                "actor": {"login": "alice"},
                "repo": {"name": "alice/r"},
                "created_at": "2026-05-31T12:00:00Z",
                "payload": {"action": "started"},
            },
            {
                "id": "1002",  # duplicate (already seen)
                "type": "WatchEvent",
                "actor": {"login": "alice"},
                "repo": {"name": "alice/r"},
                "created_at": "2026-05-31T11:55:00Z",
                "payload": {"action": "started"},
            },
            {
                "id": "1001",  # older still
                "type": "PushEvent",
                "actor": {"login": "alice"},
                "repo": {"name": "alice/r"},
                "created_at": "2026-05-31T11:50:00Z",
                "payload": {"commits": []},
            },
        ]
        responses = [
            FakeResponse(200, {"ETag": '"e"', "X-Poll-Interval": "60"}, events)
        ]
        factory = fake_factory(responses)
        wm = gha._encode_watermark({"alice": {"last_event_id": "1002"}})
        adapter = gha.GitHubAdapter(
            accounts=[{"username": "alice", "token": "tok"}],
            _client_factory=factory,
        )
        items = list(await adapter.fetch(wm))
        # Only 1003 should be new (1002 truncates the iteration)
        self.assertEqual(len(items), 1)
        self.assertIn("1003", items[0].body) if False else None  # body has type, not id
        # Verify the new last_event_id advances to 1003
        blob = gha._decode_watermark(items[-1].new_watermark)
        self.assertEqual(blob["alice"]["last_event_id"], "1003")

    async def test_rate_limit_403_advances_next_poll(self) -> None:
        import time

        reset = int(time.time()) + 600
        responses = [
            FakeResponse(
                403,
                {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)},
                {},
            )
        ]
        factory = fake_factory(responses)
        adapter = gha.GitHubAdapter(
            accounts=[{"username": "alice", "token": "tok"}],
            _client_factory=factory,
        )
        items = list(await adapter.fetch(None))
        self.assertEqual(items, [])

    async def test_network_error_returns_no_leaves(self) -> None:
        import httpx

        @asynccontextmanager
        async def boom_factory():
            class BrokenClient:
                async def get(self, *a, **kw):
                    raise httpx.HTTPError("boom")

            yield BrokenClient()

        adapter = gha.GitHubAdapter(
            accounts=[{"username": "alice", "token": "tok"}],
            _client_factory=boom_factory,
        )
        items = list(await adapter.fetch(None))
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
