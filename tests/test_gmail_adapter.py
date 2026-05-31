"""Tests for core/integrations/gmail_adapter — Phase F.1."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import textwrap
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.integrations import gmail_adapter as ga  # noqa: E402


class IdentityLoaderTests(unittest.TestCase):
    def test_load_skips_accounts_without_token(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            id_path = tmp / "identity.yaml"
            vault = tmp / "vault"
            vault.mkdir()
            (vault / "token_a@example.com.json").write_text("{}", encoding="utf-8")

            id_path.write_text(
                textwrap.dedent(
                    """\
                    emails:
                      - address: a@example.com
                        purpose: [primary]
                      - address: b@example.com
                        purpose: [other]
                    """
                ),
                encoding="utf-8",
            )

            accounts = ga._load_accounts(id_path, vault)
            self.assertEqual(len(accounts), 1)
            self.assertEqual(accounts[0]["address"], "a@example.com")

    def test_missing_identity_returns_empty(self) -> None:
        accounts = ga._load_accounts(Path("/tmp/__nonexistent_identity__.yaml"))
        self.assertEqual(accounts, [])


class WatermarkBlobTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        blob = {
            "a@x.com": {"history_id": "12345", "fetched_at": "2026-05-31T01:00:00"},
            "b@x.com": {"history_id": "9876"},
        }
        encoded = ga._encode_watermark(blob)
        decoded = ga._decode_watermark(encoded)
        self.assertEqual(decoded, blob)

    def test_empty_decode(self) -> None:
        self.assertEqual(ga._decode_watermark(None), {})
        self.assertEqual(ga._decode_watermark(""), {})

    def test_corrupt_decode_returns_empty(self) -> None:
        self.assertEqual(ga._decode_watermark("!!!not-valid!!!"), {})


class FilterTests(unittest.TestCase):
    def test_noreply_with_empty_subject_is_noisy(self) -> None:
        payload = {
            "headers": [
                {"name": "From", "value": "no-reply@github.com"},
                {"name": "Subject", "value": ""},
            ]
        }
        self.assertTrue(ga._is_noisy(payload, "body"))

    def test_security_alert_subject_is_noisy(self) -> None:
        payload = {
            "headers": [
                {"name": "From", "value": "google@example.com"},
                {"name": "Subject", "value": "Security alert"},
            ]
        }
        self.assertTrue(ga._is_noisy(payload, "long body content " * 10))

    def test_real_email_passes(self) -> None:
        payload = {
            "headers": [
                {"name": "From", "value": "pranay@friend.com"},
                {"name": "Subject", "value": "lunch tomorrow?"},
            ]
        }
        self.assertFalse(ga._is_noisy(payload, "are you free at 1?"))

    def test_empty_body_is_noisy(self) -> None:
        payload = {
            "headers": [
                {"name": "From", "value": "real@example.com"},
                {"name": "Subject", "value": "hey"},
            ]
        }
        self.assertTrue(ga._is_noisy(payload, ""))


class BodyExtractTests(unittest.TestCase):
    def test_simple_text_part(self) -> None:
        body_text = "Hello there, this is the body."
        encoded = base64.urlsafe_b64encode(body_text.encode()).decode()
        payload = {
            "mimeType": "multipart/alternative",
            "parts": [
                {
                    "mimeType": "text/plain",
                    "body": {"data": encoded},
                },
            ],
        }
        out = ga._extract_body_markdown(payload)
        self.assertIn("Hello there", out)


class FetchEndToEndTests(unittest.IsolatedAsyncioTestCase):
    """Build the adapter against a fully mocked Gmail service."""

    async def test_first_run_fetches_inbox(self) -> None:
        body = "Body of the email"
        encoded_body = base64.urlsafe_b64encode(body.encode()).decode()
        # Mocked googleapiclient service tree
        service = MagicMock()
        service.users.return_value.messages.return_value.list.return_value.execute.return_value = {
            "messages": [{"id": "msg1"}, {"id": "msg2"}]
        }

        def get_call(*, userId, id, format):  # noqa: A002
            return MagicMock(
                execute=MagicMock(
                    return_value={
                        "id": id,
                        "historyId": f"hist-{id}",
                        "internalDate": "1700000000000",
                        "payload": {
                            "headers": [
                                {"name": "From", "value": f"{id}@example.com"},
                                {"name": "Subject", "value": f"hello {id}"},
                            ],
                            "mimeType": "text/plain",
                            "body": {"data": encoded_body},
                        },
                        "labelIds": ["INBOX"],
                    }
                )
            )

        service.users.return_value.messages.return_value.get.side_effect = get_call

        adapter = ga.GmailAdapter(
            accounts=[
                {
                    "address": "alice@example.com",
                    "purposes": ["primary"],
                    "token_path": Path("/dev/null"),
                    "notes": "",
                }
            ],
            first_run_max=10,
        )

        with patch.object(ga, "_build_service", return_value=service):
            items = list(await adapter.fetch(None))

        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].kind, "email")
        self.assertEqual(items[0].account, "alice@example.com")
        self.assertTrue(items[0].domain.startswith("email/"))
        # Last item carries the new watermark
        self.assertIsNotNone(items[-1].new_watermark)
        decoded = ga._decode_watermark(items[-1].new_watermark)
        self.assertIn("alice@example.com", decoded)

    async def test_history_404_falls_back_to_full_refresh(self) -> None:
        from googleapiclient.errors import HttpError  # type: ignore

        service = MagicMock()

        # history_list raises HttpError 404
        class FakeResp:
            status = 404
            reason = "history out of range"

        history_call = MagicMock()
        history_call.execute.side_effect = HttpError(FakeResp(), b"history out of range")
        service.users.return_value.history.return_value.list.return_value = history_call

        # full refresh path returns one message
        service.users.return_value.messages.return_value.list.return_value.execute.return_value = {
            "messages": [{"id": "fresh1"}]
        }

        body = "fresh body"
        encoded_body = base64.urlsafe_b64encode(body.encode()).decode()
        get_call = MagicMock(
            execute=MagicMock(
                return_value={
                    "id": "fresh1",
                    "historyId": "new-hist",
                    "internalDate": "1700000000000",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "x@x.com"},
                            {"name": "Subject", "value": "hi"},
                        ],
                        "mimeType": "text/plain",
                        "body": {"data": encoded_body},
                    },
                    "labelIds": ["INBOX"],
                }
            )
        )
        service.users.return_value.messages.return_value.get.return_value = get_call

        adapter = ga.GmailAdapter(
            accounts=[
                {
                    "address": "alice@example.com",
                    "purposes": ["primary"],
                    "token_path": Path("/dev/null"),
                    "notes": "",
                }
            ],
        )

        # Stale watermark forces history path → 404 → fallback
        wm = ga._encode_watermark(
            {"alice@example.com": {"history_id": "stale-id"}}
        )

        with patch.object(ga, "_build_service", return_value=service):
            items = list(await adapter.fetch(wm))

        self.assertEqual(len(items), 1)


if __name__ == "__main__":
    unittest.main()
