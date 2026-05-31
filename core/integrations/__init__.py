"""ARIA v12 Phase F — Native integrations.

Each adapter implements ``services.auto_fetch.SourceAdapter`` and is
registered with the running ``AutoFetcher``. Adapters use credentials
already filed in the operator's vault (``identity.yaml`` for tokens
and ``vault/token_<addr>.json`` for OAuth refresh tokens).

Gmail and GitHub ship in v12.0; Calendar / Drive / Notion / Slack /
LinkedIn ride later phases (each needs a separate OAuth scope or
operator-side setup).
"""

from __future__ import annotations

__all__ = [
    "build_gmail_adapter",
    "build_github_adapter",
]


def build_gmail_adapter(*args, **kwargs):
    """Lazy import to avoid pulling googleapiclient at module load."""
    from core.integrations.gmail_adapter import build_gmail_adapter as _impl

    return _impl(*args, **kwargs)


def build_github_adapter(*args, **kwargs):
    """Lazy import to keep the package light at startup."""
    from core.integrations.github_adapter import build_github_adapter as _impl

    return _impl(*args, **kwargs)
