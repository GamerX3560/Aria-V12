"""
ARIA v10 — Google Hub
═══════════════════════════════════════════════════════
Real-time Google services integration using EXISTING OAuth tokens.

Operator-side OAuth tokens live under ~/aria/vault/ (one per
account). The hub auto-discovers any token file at
``vault/token_<addr>.json`` and exposes its services through a
unified API. Account list is operator-private; not shipped here.

Capabilities:
  - List/read/send emails across all accounts
  - Watch for new emails (polling every 60s)
  - List/create/update calendar events
  - Detect assignments from college emails
  - Detect deadlines and alert proactively

Uses google-api-python-client with tokens from vault/token_*.json
"""

import json
import time
import base64
import logging
from pathlib import Path
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any

log = logging.getLogger("ARIA.google_hub")

ARIA_DIR = Path.home() / "aria"
VAULT_DIR = ARIA_DIR / "vault"
EMAIL_CACHE_PATH = ARIA_DIR / "memory" / "email_cache.json"
CALENDAR_CACHE_PATH = ARIA_DIR / "memory" / "calendar_cache.json"

# Google API Scopes (already authorized in vault tokens)
SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/contacts.readonly",
]


class GoogleHub:
    """
    Unified Google services hub for ARIA.

    Usage:
        hub = GoogleHub()
        emails = hub.get_recent_emails("mangeshchoudhary35@gmail.com", count=5)
        events = hub.get_upcoming_events(days=7)
        hub.send_email("someone@email.com", "Subject", "Body")
    """

    def __init__(self):
        self._services: Dict[str, Any] = {}  # email -> gmail service
        self._calendar_services: Dict[str, Any] = {}
        self._last_email_check: Dict[str, float] = {}
        self._email_cache: Dict[str, List[dict]] = self._load_cache(EMAIL_CACHE_PATH)
        self._calendar_cache: List[dict] = self._load_cache(CALENDAR_CACHE_PATH)
        self._available_accounts = self._discover_accounts()

        log.info(
            f"[GoogleHub] Discovered {len(self._available_accounts)} authenticated accounts"
        )

    def _discover_accounts(self) -> List[str]:
        """Find all authenticated Google accounts from vault tokens."""
        accounts = []
        if not VAULT_DIR.exists():
            return accounts

        for token_file in VAULT_DIR.glob("token_*.json"):
            # Extract email from filename: token_email@domain.json
            name = token_file.stem  # token_email@domain
            email_addr = name.replace("token_", "")
            if "@" in email_addr:
                accounts.append(email_addr)

        return sorted(accounts)

    def _get_credentials(self, email_addr: str):
        """Load OAuth credentials for a specific account."""
        try:
            from google.oauth2.credentials import Credentials
            from google.auth.transport.requests import Request

            token_file = VAULT_DIR / f"token_{email_addr}.json"
            if not token_file.exists():
                log.error(f"[GoogleHub] No token for {email_addr}")
                return None

            creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)

            # Auto-refresh if expired
            if creds and creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                    # Save refreshed token
                    with open(token_file, "w") as f:
                        f.write(creds.to_json())
                    log.debug(f"[GoogleHub] Refreshed token for {email_addr}")
                except Exception as e:
                    log.error(f"[GoogleHub] Token refresh failed for {email_addr}: {e}")
                    return None

            return creds
        except ImportError:
            log.error(
                "[GoogleHub] google-auth not installed. Run: pip install google-auth google-auth-oauthlib google-api-python-client"
            )
            return None
        except Exception as e:
            log.error(f"[GoogleHub] Credentials error for {email_addr}: {e}")
            return None

    def _get_gmail_service(self, email_addr: str):
        """Get or create Gmail API service for an account."""
        if email_addr in self._services:
            return self._services[email_addr]

        creds = self._get_credentials(email_addr)
        if not creds:
            return None

        try:
            from googleapiclient.discovery import build

            service = build("gmail", "v1", credentials=creds)
            self._services[email_addr] = service
            return service
        except Exception as e:
            log.error(f"[GoogleHub] Gmail service build failed: {e}")
            return None

    def _get_calendar_service(self, email_addr: str):
        """Get or create Calendar API service."""
        if email_addr in self._calendar_services:
            return self._calendar_services[email_addr]

        creds = self._get_credentials(email_addr)
        if not creds:
            return None

        try:
            from googleapiclient.discovery import build

            service = build("calendar", "v3", credentials=creds)
            self._calendar_services[email_addr] = service
            return service
        except Exception as e:
            log.error(f"[GoogleHub] Calendar service build failed: {e}")
            return None

    # ─── Gmail Operations ────────────────────────────────────────────────────

    def get_recent_emails(
        self, email_addr: str = None, count: int = 10, query: str = "is:unread"
    ) -> List[dict]:
        """
        Get recent emails from an account.

        Args:
            email_addr: Gmail address (default: primary from config)
            count: Number of emails to fetch
            query: Gmail search query (default: unread)

        Returns:
            List of email dicts with: id, subject, from, date, snippet, labels
        """
        if not email_addr:
            email_addr = self._get_primary_email()

        service = self._get_gmail_service(email_addr)
        if not service:
            return []

        try:
            results = (
                service.users()
                .messages()
                .list(userId="me", q=query, maxResults=count)
                .execute()
            )

            messages = results.get("messages", [])
            emails = []

            for msg in messages:
                email_data = self._parse_email(service, msg["id"])
                if email_data:
                    emails.append(email_data)

            # Update cache
            self._email_cache[email_addr] = emails
            self._last_email_check[email_addr] = time.time()
            self._save_cache(EMAIL_CACHE_PATH, self._email_cache)

            return emails

        except Exception as e:
            log.error(f"[GoogleHub] Email fetch failed for {email_addr}: {e}")
            return self._email_cache.get(email_addr, [])

    def _parse_email(self, service, msg_id: str) -> Optional[dict]:
        """Parse a single email message."""
        try:
            msg = (
                service.users()
                .messages()
                .get(
                    userId="me",
                    id=msg_id,
                    format="metadata",
                    metadataHeaders=["Subject", "From", "Date", "To"],
                )
                .execute()
            )

            headers = {
                h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])
            }

            return {
                "id": msg_id,
                "subject": headers.get("Subject", "(no subject)"),
                "from": headers.get("From", "unknown"),
                "to": headers.get("To", ""),
                "date": headers.get("Date", ""),
                "snippet": msg.get("snippet", "")[:200],
                "labels": msg.get("labelIds", []),
                "unread": "UNREAD" in msg.get("labelIds", []),
            }
        except Exception as e:
            log.error(f"[GoogleHub] Parse email {msg_id} failed: {e}")
            return None

    def read_email(self, email_addr: str, msg_id: str) -> Optional[dict]:
        """Read full email content."""
        service = self._get_gmail_service(email_addr)
        if not service:
            return None

        try:
            msg = (
                service.users()
                .messages()
                .get(userId="me", id=msg_id, format="full")
                .execute()
            )

            # Extract body
            body = ""
            payload = msg.get("payload", {})

            if payload.get("body", {}).get("data"):
                body = base64.urlsafe_b64decode(payload["body"]["data"]).decode(
                    "utf-8", errors="ignore"
                )
            elif payload.get("parts"):
                for part in payload["parts"]:
                    if part.get("mimeType") == "text/plain" and part.get(
                        "body", {}
                    ).get("data"):
                        body = base64.urlsafe_b64decode(part["body"]["data"]).decode(
                            "utf-8", errors="ignore"
                        )
                        break

            headers = {h["name"]: h["value"] for h in payload.get("headers", [])}

            return {
                "id": msg_id,
                "subject": headers.get("Subject", ""),
                "from": headers.get("From", ""),
                "date": headers.get("Date", ""),
                "body": body[:5000],  # Cap at 5000 chars
            }
        except Exception as e:
            log.error(f"[GoogleHub] Read email failed: {e}")
            return None

    def send_email(
        self, to: str, subject: str, body: str, from_addr: str = None
    ) -> bool:
        """Send an email."""
        if not from_addr:
            from_addr = self._get_primary_email()

        service = self._get_gmail_service(from_addr)
        if not service:
            return False

        try:
            import base64
            from email.mime.text import MIMEText

            message = MIMEText(body)
            message["to"] = to
            message["from"] = from_addr
            message["subject"] = subject

            raw = base64.urlsafe_b64encode(message.as_bytes()).decode()

            service.users().messages().send(userId="me", body={"raw": raw}).execute()

            log.info(f"[GoogleHub] Email sent: {subject} → {to}")
            return True
        except Exception as e:
            log.error(f"[GoogleHub] Send email failed: {e}")
            return False

    def check_all_accounts_for_new(self) -> List[dict]:
        """
        Check ALL accounts for new unread emails.
        Used by the SentientLoop for proactive monitoring.

        Returns list of new emails across all accounts.
        """
        all_new = []
        for account in self._available_accounts:
            # Only check every 60 seconds per account
            last = self._last_email_check.get(account, 0)
            if time.time() - last < 60:
                continue

            try:
                emails = self.get_recent_emails(
                    account, count=5, query="is:unread newer_than:1h"
                )
                for em in emails:
                    em["account"] = account
                    all_new.append(em)
            except Exception as e:
                log.debug(f"[GoogleHub] Check {account} failed: {e}")

        return all_new

    # ─── Calendar Operations ─────────────────────────────────────────────────

    def get_upcoming_events(self, email_addr: str = None, days: int = 7) -> List[dict]:
        """Get upcoming calendar events."""
        if not email_addr:
            email_addr = self._get_primary_email()

        service = self._get_calendar_service(email_addr)
        if not service:
            return []

        try:
            now = datetime.utcnow()
            time_min = now.isoformat() + "Z"
            time_max = (now + timedelta(days=days)).isoformat() + "Z"

            events_result = (
                service.events()
                .list(
                    calendarId="primary",
                    timeMin=time_min,
                    timeMax=time_max,
                    maxResults=20,
                    singleEvents=True,
                    orderBy="startTime",
                )
                .execute()
            )

            events = []
            for event in events_result.get("items", []):
                start = event["start"].get("dateTime", event["start"].get("date"))
                end = event["end"].get("dateTime", event["end"].get("date"))
                events.append(
                    {
                        "id": event["id"],
                        "summary": event.get("summary", "(no title)"),
                        "start": start,
                        "end": end,
                        "location": event.get("location", ""),
                        "description": event.get("description", "")[:200],
                    }
                )

            self._calendar_cache = events
            self._save_cache(CALENDAR_CACHE_PATH, events)

            return events
        except Exception as e:
            log.error(f"[GoogleHub] Calendar fetch failed: {e}")
            return (
                self._calendar_cache if isinstance(self._calendar_cache, list) else []
            )

    def create_event(
        self,
        summary: str,
        start_time: str,
        end_time: str = None,
        description: str = "",
        email_addr: str = None,
    ) -> bool:
        """Create a calendar event."""
        if not email_addr:
            email_addr = self._get_primary_email()

        service = self._get_calendar_service(email_addr)
        if not service:
            return False

        try:
            if not end_time:
                # Default: 1 hour event
                from dateutil.parser import parse

                start = parse(start_time)
                end_time = (start + timedelta(hours=1)).isoformat()

            event = {
                "summary": summary,
                "description": description,
                "start": {"dateTime": start_time, "timeZone": "Asia/Kolkata"},
                "end": {"dateTime": end_time, "timeZone": "Asia/Kolkata"},
            }

            service.events().insert(calendarId="primary", body=event).execute()
            log.info(f"[GoogleHub] Calendar event created: {summary}")
            return True
        except Exception as e:
            log.error(f"[GoogleHub] Create event failed: {e}")
            return False

    # ─── Utility ─────────────────────────────────────────────────────────────

    def _get_primary_email(self) -> str:
        """Get primary email from config."""
        try:
            import yaml

            with open(ARIA_DIR / "config.yaml") as f:
                cfg = yaml.safe_load(f) or {}
            return cfg.get("primary_email", "mangeshchoudhary35@gmail.com")
        except Exception:
            return "mangeshchoudhary35@gmail.com"

    def get_available_accounts(self) -> List[str]:
        """List all authenticated email accounts."""
        return self._available_accounts.copy()

    def get_stats(self) -> str:
        cached_emails = (
            sum(len(v) for v in self._email_cache.values())
            if isinstance(self._email_cache, dict)
            else 0
        )
        cached_events = (
            len(self._calendar_cache) if isinstance(self._calendar_cache, list) else 0
        )
        return (
            f"📧 Google Hub Stats:\n"
            f"  Accounts: {len(self._available_accounts)}\n"
            f"  Cached emails: {cached_emails}\n"
            f"  Cached events: {cached_events}"
        )

    def _load_cache(self, path: Path) -> Any:
        try:
            if path.exists():
                return json.loads(path.read_text())
        except Exception:
            pass
        return {}

    def _save_cache(self, path: Path, data: Any):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, default=str))
        except Exception as e:
            log.error(f"[GoogleHub] Cache save failed: {e}")
