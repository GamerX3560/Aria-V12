"""ARIA v12 Phase T — Webhook adapter.

FastAPI listener that accepts external triggers (GitHub webhooks,
Tasker pings, manual curl calls) and converts them into synthetic
prompts dispatched to the brain via ``core/scheduler.py`` at
``Priority.SERVICE``.

Channels:
- ``github``  — HMAC-SHA256 signature in `X-Hub-Signature-256`
- ``tasker``  — `Authorization: Bearer <secret>`
- ``manual``  — `Authorization: Bearer <secret>`
- ``stripe``  — scaffolded but disabled until operator opts in

Replay protection: per-channel ring-buffer dedupe by delivery id.

Audit log: every accepted webhook appends to
``~/aria/memory/webhooks.jsonl``.

The listener does NOT auto-start with the brain. Operator runs::

    python -m services.webhook_listener

to launch on the configured port (default 8421).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yaml

log = logging.getLogger("ARIA.webhook")

ARIA_DIR = Path.home() / "aria"
IDENTITY_PATH = ARIA_DIR / "identity.yaml"
DEFAULT_AUDIT_PATH = ARIA_DIR / "memory" / "webhooks.jsonl"
DEFAULT_PORT = 8421
DEFAULT_BIND = "127.0.0.1"
SUPPORTED_CHANNELS = ("github", "tasker", "manual", "stripe")
DEDUPE_TTL_SECONDS = 3600


# ─────────────────────────────────────────────────────────────────────
#  Secret loader
# ─────────────────────────────────────────────────────────────────────


def _load_secrets(identity_path: Path = IDENTITY_PATH) -> dict[str, str]:
    """Read ``webhooks.<channel>_secret`` from identity.yaml."""
    if not identity_path.exists():
        return {}
    try:
        identity = yaml.safe_load(identity_path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        log.warning("identity.yaml unreadable: %s", exc)
        return {}
    block = identity.get("webhooks") or {}
    out: dict[str, str] = {}
    for channel in SUPPORTED_CHANNELS:
        secret = block.get(f"{channel}_secret") or block.get(channel)
        if secret:
            out[channel] = str(secret)
    return out


# ─────────────────────────────────────────────────────────────────────
#  Replay-protection ring buffer
# ─────────────────────────────────────────────────────────────────────


class _DedupeBuffer:
    """In-memory ring buffer of `(delivery_id, expiry_ts)` per channel.

    Sized to ~10k entries; expires after ``DEDUPE_TTL_SECONDS``. Restart
    drops the cache (acceptable for v12 — replays only matter within
    the burst window of an attack, not across a daemon restart).
    """

    def __init__(self, max_entries: int = 10_000) -> None:
        self._buckets: dict[str, OrderedDict[str, float]] = {}
        self._max = max_entries

    def seen(self, channel: str, delivery_id: str) -> bool:
        bucket = self._buckets.setdefault(channel, OrderedDict())
        now = time.monotonic()
        # Reap expired entries from the front
        while bucket:
            oldest_key, expiry = next(iter(bucket.items()))
            if expiry > now:
                break
            bucket.popitem(last=False)
        if delivery_id in bucket:
            return True
        bucket[delivery_id] = now + DEDUPE_TTL_SECONDS
        # Hard cap on size
        while len(bucket) > self._max:
            bucket.popitem(last=False)
        return False


# ─────────────────────────────────────────────────────────────────────
#  Signature / token verification
# ─────────────────────────────────────────────────────────────────────


def verify_github_signature(secret: str, signature_header: str, body: bytes) -> bool:
    """Constant-time HMAC-SHA256 verify GitHub's `X-Hub-Signature-256`."""
    if not signature_header or not secret:
        return False
    if not signature_header.startswith("sha256="):
        return False
    expected = signature_header.split("=", 1)[1]
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, digest)


def verify_bearer(secret: str, header_value: str) -> bool:
    """Constant-time bearer-token check for Tasker / manual webhooks."""
    if not secret or not header_value:
        return False
    if not header_value.startswith("Bearer "):
        return False
    candidate = header_value.split(" ", 1)[1].strip()
    return hmac.compare_digest(candidate, secret)


def verify_stripe_signature(
    secret: str,
    signature_header: str,
    body: bytes,
    *,
    tolerance_s: int = 300,
) -> bool:
    """Stripe-style HMAC + timestamp tolerance.

    Format: ``t=<unix_ts>,v1=<hex>``. Reject if t is older than
    ``tolerance_s`` or signature mismatches.
    """
    if not signature_header or not secret:
        return False
    parts = {}
    for piece in signature_header.split(","):
        if "=" in piece:
            k, v = piece.split("=", 1)
            parts[k.strip()] = v.strip()
    timestamp = parts.get("t")
    sig = parts.get("v1")
    if not timestamp or not sig:
        return False
    try:
        if abs(int(time.time()) - int(timestamp)) > tolerance_s:
            return False
    except ValueError:
        return False
    payload = f"{timestamp}.".encode("utf-8") + body
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, digest)


# ─────────────────────────────────────────────────────────────────────
#  Synthetic prompt construction
# ─────────────────────────────────────────────────────────────────────


def build_synthetic_prompt(channel: str, payload: dict[str, Any]) -> str:
    """One-line summary the brain reads as a `[webhook:<channel>]` prompt."""
    if channel == "github":
        event = payload.get("__event_type", "event")
        repo = ((payload.get("repository") or {}).get("full_name")) or "<repo>"
        sender = ((payload.get("sender") or {}).get("login")) or "<sender>"
        if event == "push":
            commits = len(payload.get("commits") or [])
            ref = payload.get("ref", "")
            return (
                f"[webhook:github] {sender} pushed {commits} commit(s) to {repo} {ref}"
            )
        if event == "pull_request":
            action = payload.get("action", "?")
            title = ((payload.get("pull_request") or {}).get("title")) or ""
            return f"[webhook:github] {sender} {action} PR on {repo}: {title}"
        if event == "issues":
            action = payload.get("action", "?")
            title = ((payload.get("issue") or {}).get("title")) or ""
            return f"[webhook:github] {sender} {action} issue on {repo}: {title}"
        return f"[webhook:github] {event} on {repo} by {sender}"
    if channel == "tasker":
        message = payload.get("message") or payload.get("text") or "(no payload)"
        return f"[webhook:tasker] {message}"
    if channel == "manual":
        # Phone-notification mirror: when the on-phone bridge POSTs a
        # `phone_notif` payload, surface the app name + title + body
        # in a clean, brain-readable prompt.
        if isinstance(payload, dict) and payload.get("kind") == "phone_notif":
            app = payload.get("app") or "?"
            title = payload.get("title") or ""
            body = payload.get("body") or ""
            tail = f": {body[:200]}" if body else ""
            return f"[webhook:phone] notif from {app}: {title}{tail}"
        message = payload.get("message") or payload.get("text") or "(no payload)"
        return f"[webhook:manual] {message}"
    if channel == "stripe":
        event_type = payload.get("type", "event")
        return f"[webhook:stripe] {event_type}"
    return f"[webhook:{channel}] (unknown channel)"


# ─────────────────────────────────────────────────────────────────────
#  Audit log
# ─────────────────────────────────────────────────────────────────────


def _append_audit(
    path: Path,
    *,
    channel: str,
    delivery_id: str,
    event_type: str,
    source_ip: str,
    accepted: bool,
    reject_reason: Optional[str] = None,
) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "channel": channel,
            "delivery_id": delivery_id,
            "event_type": event_type,
            "source_ip": source_ip,
            "accepted": accepted,
        }
        if reject_reason:
            record["reject_reason"] = reject_reason
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    except Exception as exc:  # pragma: no cover
        log.debug("webhook audit failed: %s", exc)


# ─────────────────────────────────────────────────────────────────────
#  FastAPI app builder
# ─────────────────────────────────────────────────────────────────────


def build_app(
    *,
    secrets: Optional[dict[str, str]] = None,
    audit_path: Path = DEFAULT_AUDIT_PATH,
    brain_callback: Optional[Any] = None,
):
    """Build the FastAPI app. ``brain_callback`` defaults to the real brain."""
    from fastapi import FastAPI, Response
    from starlette.requests import Request as StarletteRequest

    cfg_secrets = secrets if secrets is not None else _load_secrets()
    dedupe = _DedupeBuffer()
    accept_count = {"total": 0}

    async def _dispatch_to_brain(prompt: str, channel: str) -> None:
        if brain_callback is not None:
            try:
                res = brain_callback(prompt, channel)
                # Allow sync or async callback
                if hasattr(res, "__await__"):
                    await res
            except Exception as exc:
                log.warning("brain callback failed: %s", exc)
            return
        # Default brain dispatch — never block the webhook reply
        try:
            import asyncio

            from core.aria_brain import process  # type: ignore

            asyncio.create_task(process(prompt, source=f"webhook:{channel}"))
        except Exception as exc:
            log.warning("default brain dispatch failed: %s", exc)

    app = FastAPI(title="ARIA Webhook Listener", version="1.0")

    @app.get("/health")
    async def health():
        return {
            "ok": True,
            "channels": list(cfg_secrets.keys()),
            "accepted_total": accept_count["total"],
        }

    async def webhook_endpoint(req: StarletteRequest):
        channel = req.path_params.get("channel", "")
        if channel not in SUPPORTED_CHANNELS:
            return Response(status_code=404, content="unknown channel")

        secret = cfg_secrets.get(channel, "")
        body = await req.body()
        source_ip = req.client.host if req.client else "?"
        delivery_id = (
            req.headers.get("X-GitHub-Delivery")
            or req.headers.get("X-Delivery-Id")
            or hashlib.sha256(body).hexdigest()[:16]
        )

        # Verify
        if channel == "github":
            sig = req.headers.get("X-Hub-Signature-256", "")
            ok = verify_github_signature(secret, sig, body)
            event_type = req.headers.get("X-GitHub-Event", "unknown")
        elif channel == "stripe":
            sig = req.headers.get("Stripe-Signature", "")
            ok = verify_stripe_signature(secret, sig, body)
            event_type = "stripe_event"
        else:  # tasker / manual
            ok = verify_bearer(secret, req.headers.get("Authorization", ""))
            event_type = "bearer"

        if not secret:
            _append_audit(
                audit_path,
                channel=channel,
                delivery_id=delivery_id,
                event_type=event_type,
                source_ip=source_ip,
                accepted=False,
                reject_reason="no_secret_configured",
            )
            return Response(status_code=503, content="channel not configured")

        if not ok:
            _append_audit(
                audit_path,
                channel=channel,
                delivery_id=delivery_id,
                event_type=event_type,
                source_ip=source_ip,
                accepted=False,
                reject_reason="signature_mismatch",
            )
            return Response(status_code=401, content="invalid signature")

        if dedupe.seen(channel, delivery_id):
            _append_audit(
                audit_path,
                channel=channel,
                delivery_id=delivery_id,
                event_type=event_type,
                source_ip=source_ip,
                accepted=False,
                reject_reason="duplicate_delivery",
            )
            return Response(status_code=200, content="duplicate ignored")

        try:
            payload = json.loads(body) if body else {}
            if isinstance(payload, dict):
                payload["__event_type"] = event_type
        except Exception:
            payload = {
                "__event_type": event_type,
                "raw": body.decode("utf-8", errors="replace"),
            }

        prompt = build_synthetic_prompt(channel, payload)
        await _dispatch_to_brain(prompt, channel)

        _append_audit(
            audit_path,
            channel=channel,
            delivery_id=delivery_id,
            event_type=event_type,
            source_ip=source_ip,
            accepted=True,
        )
        accept_count["total"] += 1
        return Response(status_code=202, content="accepted")

    # Register at the Starlette level — FastAPI's add_api_route does
    # Pydantic introspection that fails on Python 3.14's lazy
    # annotations for closure-captured Request types. Starlette's
    # add_route bypasses that.
    app.router.add_route(
        "/webhook/{channel}",
        webhook_endpoint,
        methods=["POST"],
        name="webhook",
    )

    return app


# ─────────────────────────────────────────────────────────────────────
#  Entrypoint
# ─────────────────────────────────────────────────────────────────────


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="aria webhook listener")
    parser.add_argument("--bind", default=DEFAULT_BIND)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    try:
        import uvicorn
    except ImportError:
        print("uvicorn not installed; pip install uvicorn", file=os.sys.stderr)
        return 1

    app = build_app()
    uvicorn.run(app, host=args.bind, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
