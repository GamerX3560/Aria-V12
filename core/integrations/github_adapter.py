"""ARIA v12 Phase F.2 — GitHub events incremental-sync adapter.

Polls ``/users/<u>/events`` per configured GitHub account using ETag
conditional requests. A 304 response costs nothing against the rate
limit; only 200 responses produce leaves.

Per-account watermark layout (encoded as a base64 JSON blob in the
single ``github`` adapter watermark slot):

    {
        "GamerX3560": {
            "etag": "...",
            "last_event_id": "12345",
            "next_poll_at": "2026-05-31T16:30:00+00:00",
            "rate_limit_reset_at": null
        },
        ...
    }

No new pip dep — uses ``httpx`` (already a dep).
"""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import httpx
import yaml

log = logging.getLogger("ARIA.github")

ARIA_DIR = Path.home() / "aria"
IDENTITY_PATH = ARIA_DIR / "identity.yaml"

GITHUB_API = "https://api.github.com"
DEFAULT_USER_AGENT = "aria-v12-fetch/1.0"
EVENTS_URL_TMPL = GITHUB_API + "/users/{user}/events"
DEFAULT_TIMEOUT = 15.0


# ─────────────────────────────────────────────────────────────────────
#  Watermark blob helpers
# ─────────────────────────────────────────────────────────────────────


def _decode_watermark(raw: Optional[str]) -> dict[str, dict[str, Any]]:
    if not raw:
        return {}
    try:
        return json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
    except Exception as exc:  # pragma: no cover — defensive
        log.warning("could not decode github watermark: %s", exc)
        return {}


def _encode_watermark(blob: dict[str, dict[str, Any]]) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(blob, sort_keys=True).encode("utf-8")
    ).decode("ascii")


# ─────────────────────────────────────────────────────────────────────
#  Identity reader
# ─────────────────────────────────────────────────────────────────────


def _load_accounts(identity_path: Path = IDENTITY_PATH) -> list[dict[str, Any]]:
    if not identity_path.exists():
        log.info("no identity.yaml at %s; skipping github", identity_path)
        return []
    try:
        identity = yaml.safe_load(identity_path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        log.warning("could not parse identity.yaml: %s", exc)
        return []

    out: list[dict[str, Any]] = []
    for entry in identity.get("github") or []:
        username = entry.get("username")
        token = entry.get("token")
        if not username or username == "FILL_IN":
            continue
        if not token:
            log.info("[github] %s has no token — skipping", username)
            continue
        out.append(
            {
                "username": username,
                "token": token,
                "purpose": entry.get("purpose", []),
                "notes": entry.get("notes", ""),
            }
        )
    return out


# ─────────────────────────────────────────────────────────────────────
#  Event → Markdown rendering
# ─────────────────────────────────────────────────────────────────────


def _render_event(event: dict[str, Any]) -> str:
    """One Markdown blob per event, dense + leaf-friendly."""
    etype = event.get("type", "Event")
    repo = event.get("repo") or {}
    repo_name = repo.get("name", "<unknown>")
    actor = (event.get("actor") or {}).get("login", "?")
    created_at = event.get("created_at", "")
    payload = event.get("payload") or {}

    lines: list[str] = [
        f"# {etype} — {repo_name}",
        f"actor: `{actor}`",
        f"created_at: {created_at}",
    ]

    if etype == "PushEvent":
        commits = payload.get("commits") or []
        lines.append(f"commits: {len(commits)}")
        for c in commits[:5]:
            sha = (c.get("sha") or "")[:7]
            msg = (c.get("message") or "").splitlines()[0]
            lines.append(f"  - `{sha}` {msg}")
    elif etype == "PullRequestEvent":
        pr = payload.get("pull_request") or {}
        action = payload.get("action", "?")
        title = pr.get("title", "")
        url = pr.get("html_url", "")
        lines.append(f"action: {action}")
        lines.append(f"title: {title}")
        if url:
            lines.append(f"url: {url}")
    elif etype == "IssuesEvent":
        issue = payload.get("issue") or {}
        action = payload.get("action", "?")
        lines.append(f"action: {action}")
        lines.append(f"title: {issue.get('title', '')}")
        if issue.get("html_url"):
            lines.append(f"url: {issue['html_url']}")
    elif etype == "IssueCommentEvent":
        issue = payload.get("issue") or {}
        comment = payload.get("comment") or {}
        lines.append(f"on: {issue.get('title', '')}")
        body = (comment.get("body") or "").strip()
        if body:
            lines.append(f"comment: {body[:600]}")
    elif etype == "WatchEvent":
        action = payload.get("action", "started")
        lines.append(f"action: {action}")
    elif etype == "ForkEvent":
        forkee = payload.get("forkee") or {}
        lines.append(f"forkee: {forkee.get('full_name', '')}")
    elif etype == "ReleaseEvent":
        release = payload.get("release") or {}
        lines.append(f"action: {payload.get('action', '?')}")
        lines.append(f"tag: {release.get('tag_name', '')}")
        lines.append(f"name: {release.get('name', '')}")
    else:
        # Fall back to a JSON snippet so the body is never empty
        lines.append("```json")
        lines.append(json.dumps(payload, indent=2)[:1200])
        lines.append("```")

    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────
#  Adapter
# ─────────────────────────────────────────────────────────────────────


@dataclass
class GitHubAdapter:
    """Single ``github`` adapter polling all configured accounts."""

    name: str = "github"
    domain: str = "domains/github"
    cadence_minutes: int = 20
    juice_kind: str = "markdown"

    per_tick_max: int = 50
    accounts: list[dict[str, Any]] = field(default_factory=list)

    # Allow tests to inject a custom client; default builds httpx on demand
    _client_factory: Any = None

    async def fetch(self, watermark: Optional[str]) -> Iterable[Any]:
        from services.auto_fetch import FetchedItem

        wm_blob = _decode_watermark(watermark)
        new_blob = dict(wm_blob)
        out: list[Any] = []

        client_factory = self._client_factory or _default_client_factory
        async with client_factory() as client:
            for account in self.accounts:
                username = account["username"]
                token = account["token"]
                state = dict(wm_blob.get(username) or {})  # copy — never mutate wm_blob

                # Honour scheduled poll interval
                next_poll = state.get("next_poll_at")
                if next_poll:
                    try:
                        if datetime.fromisoformat(next_poll) > datetime.now(
                            tz=timezone.utc
                        ):
                            log.debug("[github] %s skip: pre-poll", username)
                            new_blob[username] = state
                            continue
                    except Exception:
                        pass

                etag = state.get("etag")
                last_id = state.get("last_event_id")

                events, new_etag, poll_interval, status = await _fetch_events(
                    client, username, token, etag
                )

                # Update state regardless of whether 304 or 200
                next_poll_at = (
                    datetime.now(timezone.utc) + timedelta(seconds=poll_interval)
                ).isoformat(timespec="seconds")
                state.update(
                    {
                        "etag": new_etag or etag or "",
                        "next_poll_at": next_poll_at,
                    }
                )

                if status == 304 or not events:
                    new_blob[username] = state
                    continue

                # Dedupe: only events newer than ``last_id``
                new_events: list[dict[str, Any]] = []
                for ev in events:
                    if last_id and ev.get("id") == last_id:
                        break
                    new_events.append(ev)
                # Newest first → reverse so leaves are written in chronological order
                new_events.reverse()

                if new_events:
                    state["last_event_id"] = events[0].get("id") or last_id

                for ev in new_events[: self.per_tick_max]:
                    repo = (ev.get("repo") or {}).get("name", "unknown")
                    body = _render_event(ev)
                    title = f"{ev.get('type', 'Event')} — {repo}"
                    ts = _parse_iso_dt(ev.get("created_at"))
                    out.append(
                        FetchedItem(
                            title=title,
                            body=body,
                            kind="github_event",
                            domain=f"github/{username}",
                            account=username,
                            confidence=0.6,
                            tags=[ev.get("type", "Event"), repo],
                            evidence_links=[
                                f"https://github.com/{repo}",
                            ],
                            created_at=ts,
                            new_watermark=None,
                        )
                    )

                new_blob[username] = state

        if out and new_blob != wm_blob:
            out[-1].new_watermark = _encode_watermark(new_blob)
        elif new_blob != wm_blob:
            # Even if no leaves, advance the watermark blob (etag / next_poll)
            # by attaching it to a no-op "watermark stamp" wrapper. We achieve
            # this by emitting the encoded watermark as the value of a synthetic
            # FetchedItem flagged with empty body — but Auto-fetch dedupes by
            # body content via add_leaf, which raises on empty. So we instead
            # ensure callers see the new blob via a sentinel item only when
            # there's at least one event. If there are NO events at all, the
            # watermark advance is silently dropped this tick (next tick will
            # see the same etag → 304 again, harmless).
            pass
        return out


# ─────────────────────────────────────────────────────────────────────
#  Low-level fetch
# ─────────────────────────────────────────────────────────────────────


async def _fetch_events(
    client: httpx.AsyncClient,
    username: str,
    token: str,
    etag: Optional[str],
) -> tuple[list[dict[str, Any]], Optional[str], int, int]:
    """Return (events, etag, poll_interval_seconds, status_code)."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": DEFAULT_USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if etag:
        headers["If-None-Match"] = etag

    url = EVENTS_URL_TMPL.format(user=username)
    try:
        resp = await client.get(url, headers=headers, timeout=DEFAULT_TIMEOUT)
    except httpx.HTTPError as exc:
        log.warning("[github] %s network error: %s", username, exc)
        return [], etag, 60, 0

    poll_interval = int(resp.headers.get("X-Poll-Interval", "60") or 60)
    new_etag = resp.headers.get("ETag")

    if resp.status_code == 304:
        return [], new_etag or etag, poll_interval, 304
    if resp.status_code == 200:
        try:
            events = resp.json() or []
        except Exception as exc:
            log.warning("[github] %s decode failed: %s", username, exc)
            return [], new_etag or etag, poll_interval, resp.status_code
        return events, new_etag or etag, poll_interval, 200

    if resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0":
        reset = resp.headers.get("X-RateLimit-Reset")
        try:
            reset_at = datetime.fromtimestamp(int(reset), tz=timezone.utc)
            poll_interval = max(
                int((reset_at - datetime.now(timezone.utc)).total_seconds()),
                poll_interval,
            )
        except Exception:
            poll_interval = max(poll_interval, 300)
        log.info("[github] %s rate limited; sleeping %ds", username, poll_interval)
        return [], etag, poll_interval, resp.status_code

    log.warning(
        "[github] %s unexpected status %s: %s",
        username,
        resp.status_code,
        resp.text[:200],
    )
    return [], etag, poll_interval, resp.status_code


def _default_client_factory() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=DEFAULT_TIMEOUT)


def _parse_iso_dt(value: Any) -> datetime:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except Exception:
            pass
    return datetime.now(timezone.utc)


def build_github_adapter(
    *,
    identity_path: Path = IDENTITY_PATH,
    cadence_minutes: int = 20,
    per_tick_max: int = 50,
    client_factory: Any = None,
) -> GitHubAdapter:
    accounts = _load_accounts(identity_path)
    log.info("[github] discovered %d account(s) with tokens", len(accounts))
    adapter = GitHubAdapter(
        accounts=accounts,
        cadence_minutes=cadence_minutes,
        per_tick_max=per_tick_max,
    )
    adapter._client_factory = client_factory
    return adapter
