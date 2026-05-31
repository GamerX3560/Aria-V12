"""ARIA v12 Phase F.1 — Gmail incremental-sync adapter.

Walks every account in ``identity.yaml.emails`` whose matching OAuth
refresh token already exists at ``vault/token_<addr>.json``. Uses
``users.history.list(startHistoryId=<wm>)`` for incremental sync;
falls back to ``users.messages.list`` on first run or when the
history watermark is too old (Gmail returns 404).

Watermark layout per-account is stored as a JSON blob inside the
single ``gmail`` adapter watermark slot:

    {
        "addr1@x.com": {"history_id": "12345", "fetched_at": "..."},
        "addr2@x.com": {"history_id": "98765", "fetched_at": "..."},
    }

The blob is base64'd into the watermark string so the existing
WatermarkStore (string-typed) doesn't need a schema change.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import default as default_policy
from pathlib import Path
from typing import Any, Iterable, Optional

import yaml

log = logging.getLogger("ARIA.gmail")

ARIA_DIR = Path.home() / "aria"
IDENTITY_PATH = ARIA_DIR / "identity.yaml"
VAULT_DIR = ARIA_DIR / "vault"
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


# ─────────────────────────────────────────────────────────────────────
#  Per-account watermark
# ─────────────────────────────────────────────────────────────────────


def _decode_watermark(raw: Optional[str]) -> dict[str, dict[str, Any]]:
    if not raw:
        return {}
    try:
        decoded = base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8")
        return json.loads(decoded)
    except Exception as exc:  # pragma: no cover — defensive
        log.warning("could not decode gmail watermark: %s", exc)
        return {}


def _encode_watermark(blob: dict[str, dict[str, Any]]) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(blob, sort_keys=True).encode("utf-8")
    ).decode("ascii")


# ─────────────────────────────────────────────────────────────────────
#  Identity reader
# ─────────────────────────────────────────────────────────────────────


def _load_accounts(
    identity_path: Path = IDENTITY_PATH,
    vault_dir: Path = VAULT_DIR,
) -> list[dict[str, Any]]:
    """Return a list of {address, purposes, token_path} for accounts with OAuth tokens."""
    if not identity_path.exists():
        log.info("no identity.yaml at %s; skipping gmail", identity_path)
        return []
    try:
        identity = yaml.safe_load(identity_path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        log.warning("could not parse identity.yaml: %s", exc)
        return []

    out: list[dict[str, Any]] = []
    for entry in identity.get("emails") or []:
        addr = entry.get("address")
        if not addr:
            continue
        token_path = vault_dir / f"token_{addr}.json"
        if not token_path.exists():
            continue
        purposes = [p.lower() for p in (entry.get("purpose") or [])]
        out.append(
            {
                "address": addr,
                "purposes": purposes,
                "token_path": token_path,
                "notes": entry.get("notes", ""),
            }
        )
    return out


# ─────────────────────────────────────────────────────────────────────
#  Body extraction
# ─────────────────────────────────────────────────────────────────────


def _extract_body_markdown(payload: dict) -> str:
    """Extract plain-text email body from a Gmail message payload."""
    raw_data = payload.get("raw")
    if raw_data:
        try:
            decoded = base64.urlsafe_b64decode(raw_data.encode("utf-8"))
            msg = BytesParser(policy=default_policy).parsebytes(decoded)
            if msg.is_multipart():
                # Prefer text/plain
                plain = msg.get_body(preferencelist=("plain",))
                if plain:
                    return plain.get_content()
                # Fall back to text/html (TokenJuice handles the conversion)
                html = msg.get_body(preferencelist=("html",))
                if html:
                    return html.get_content()
            return msg.get_content()
        except Exception as exc:
            log.debug("raw body parse failed: %s; trying parts", exc)

    # Walk parts manually
    def _walk(part: dict) -> Optional[str]:
        mime = part.get("mimeType", "")
        body = part.get("body", {}) or {}
        data = body.get("data")
        if data:
            try:
                decoded = base64.urlsafe_b64decode(data.encode("utf-8")).decode(
                    "utf-8", errors="replace"
                )
                if mime.startswith("text/"):
                    return decoded
            except Exception:
                pass
        for child in part.get("parts", []) or []:
            result = _walk(child)
            if result:
                return result
        return None

    return _walk(payload) or ""


def _header(payload: dict, name: str) -> str:
    for h in payload.get("headers", []) or []:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


_PERMALINK_BASE = "https://mail.google.com/mail/u/0/#all/"


def _permalink(message_id: str) -> str:
    return f"{_PERMALINK_BASE}{message_id}"


# ─────────────────────────────────────────────────────────────────────
#  Filters — apply lightweight rules before producing leaves
# ─────────────────────────────────────────────────────────────────────


_NOREPLY_FROM = re.compile(
    r"(no[-_]?reply|do[-_]?not[-_]?reply|noreply|donotreply)@",
    re.IGNORECASE,
)
_NOISY_SUBJECT = re.compile(
    r"(security alert|verify your|2-step verification|sign-in attempt)",
    re.IGNORECASE,
)


def _is_noisy(headers_obj: dict, body: str) -> bool:
    sender = _header(headers_obj, "From").lower()
    subject = _header(headers_obj, "Subject")
    if _NOREPLY_FROM.search(sender) and not subject.strip():
        return True
    if _NOISY_SUBJECT.search(subject):
        return True
    # Empty body is noise
    if len(body.strip()) < 8:
        return True
    return False


# ─────────────────────────────────────────────────────────────────────
#  Service builder (auth + retry)
# ─────────────────────────────────────────────────────────────────────


def _build_service(token_path: Path):
    """Return an authenticated Gmail service. Raises on hard auth failure."""
    # Lazy imports — heavy and only needed when an account exists
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_path.write_text(creds.to_json(), encoding="utf-8")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


# ─────────────────────────────────────────────────────────────────────
#  Adapter
# ─────────────────────────────────────────────────────────────────────


@dataclass
class GmailAdapter:
    """Single ``gmail`` adapter wrapping all configured accounts."""

    name: str = "gmail"
    domain: str = "domains/email"
    cadence_minutes: int = 20
    juice_kind: str = "email"

    first_run_max: int = 20
    per_tick_max: int = 50
    accounts: list[dict[str, Any]] = field(default_factory=list)

    async def fetch(self, watermark: Optional[str]) -> Iterable[Any]:
        """Yield FetchedItem instances; watermark is the encoded per-account map."""
        # Lazy import to avoid a circular dependency
        from services.auto_fetch import FetchedItem
        from googleapiclient.errors import HttpError  # type: ignore

        wm_blob = _decode_watermark(watermark)
        out: list[Any] = []
        # Latest watermark we'll commit at the end (encoded blob)
        new_blob = dict(wm_blob)

        for account in self.accounts:
            addr = account["address"]
            try:
                service = _build_service(account["token_path"])
            except Exception as exc:
                log.warning("[gmail] %s service build failed: %s", addr, exc)
                continue

            account_wm = wm_blob.get(addr) or {}
            history_id = account_wm.get("history_id")

            messages: list[dict[str, Any]] = []
            try:
                if history_id:
                    messages = self._fetch_via_history(service, history_id)
                else:
                    messages = self._fetch_first_run(service)
            except HttpError as http_exc:
                status = getattr(http_exc, "status_code", None) or getattr(
                    http_exc.resp, "status", 0
                )
                if status == 404 and history_id:
                    log.info(
                        "[gmail] %s history %s expired; full refresh", addr, history_id
                    )
                    try:
                        messages = self._fetch_first_run(service)
                    except Exception as exc:
                        log.warning("[gmail] %s refresh failed: %s", addr, exc)
                        continue
                else:
                    log.warning("[gmail] %s http error: %s", addr, http_exc)
                    continue
            except Exception as exc:
                log.warning("[gmail] %s fetch failed: %s", addr, exc)
                continue

            advanced_history_id = history_id
            for msg_meta in messages[: self.per_tick_max]:
                msg_id = msg_meta.get("id")
                if not msg_id:
                    continue
                try:
                    full = (
                        service.users()
                        .messages()
                        .get(userId="me", id=msg_id, format="full")
                        .execute()
                    )
                except Exception as exc:
                    log.warning("[gmail] %s could not fetch %s: %s", addr, msg_id, exc)
                    continue

                payload = full.get("payload") or {}
                body = _extract_body_markdown(payload)
                # Always advance the per-message historyId so quiet senders don't replay
                new_history = full.get("historyId") or advanced_history_id

                if _is_noisy(payload, body):
                    advanced_history_id = new_history
                    continue

                from_addr = _header(payload, "From")
                subject = _header(payload, "Subject")
                date_hdr = _header(payload, "Date")
                ts = _parse_internal_date(full.get("internalDate"))

                title = f"From: {from_addr} — {subject}".strip(" —")
                slug = _slugify(addr)
                tags = list(full.get("labelIds") or [])
                evidence = [_permalink(msg_id)]

                out.append(
                    FetchedItem(
                        title=title or f"<{msg_id}>",
                        body=body or f"(empty body, subject: {subject})",
                        kind="email",
                        domain=f"email/{slug}",
                        account=addr,
                        confidence=0.55,
                        tags=tags,
                        evidence_links=evidence,
                        created_at=ts,
                        # new_watermark advance is handled at adapter level via
                        # the encoded blob below; we pass the per-message
                        # historyId here for diagnostics, but the adapter loop
                        # picks the *last* advancing one.
                        new_watermark=None,
                    )
                )
                advanced_history_id = new_history

            new_blob[addr] = {
                "history_id": advanced_history_id or history_id or "",
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }

        # Stamp the new watermark on the LAST item so AutoFetcher advances it once
        if out and new_blob != wm_blob:
            out[-1].new_watermark = _encode_watermark(new_blob)

        return out

    # ── helpers ─────────────────────────────────────────────────────

    def _fetch_via_history(self, service, history_id: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        page_token: Optional[str] = None
        while True:
            req = (
                service.users()
                .history()
                .list(
                    userId="me",
                    startHistoryId=history_id,
                    historyTypes=["messageAdded"],
                    pageToken=page_token,
                )
            )
            resp = req.execute()
            for change in resp.get("history", []) or []:
                for added in change.get("messagesAdded", []) or []:
                    msg = added.get("message") or {}
                    if msg.get("id"):
                        results.append({"id": msg["id"]})
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return results

    def _fetch_first_run(self, service) -> list[dict[str, Any]]:
        resp = (
            service.users()
            .messages()
            .list(userId="me", maxResults=self.first_run_max, q="in:inbox")
            .execute()
        )
        return list(resp.get("messages", []) or [])


# ─────────────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────────────


def _slugify(addr: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", addr.lower()).strip("_")


def _parse_internal_date(value: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def build_gmail_adapter(
    *,
    identity_path: Path = IDENTITY_PATH,
    vault_dir: Path = VAULT_DIR,
    first_run_max: int = 20,
    per_tick_max: int = 50,
    cadence_minutes: int = 20,
) -> GmailAdapter:
    """Construct a :class:`GmailAdapter` from the operator's identity vault."""
    accounts = _load_accounts(identity_path, vault_dir)
    log.info("[gmail] discovered %d account(s) with OAuth tokens", len(accounts))
    return GmailAdapter(
        accounts=accounts,
        first_run_max=first_run_max,
        per_tick_max=per_tick_max,
        cadence_minutes=cadence_minutes,
    )
