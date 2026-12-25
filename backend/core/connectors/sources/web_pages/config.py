"""Configuration parsing for adaptive web-page retrieval."""

from __future__ import annotations

import os
import uuid
from typing import Any
from urllib.parse import urlsplit

from backend.modules.web_corpus.url import UrlRejected, canonicalize_url
from backend.modules.web_corpus.url_safety import public_fetch_target_allowed

DEFAULT_FIRECRAWL_BASE_URL = os.getenv(
    "LODGE_FIRECRAWL_DEFAULT_BASE_URL", "http://firecrawl:3002"
).rstrip("/")
MAX_URLS_PER_SYNC = 25_000


class WebPagesConfigError(ValueError):
    """The Web Pages connector configuration is invalid."""


def bounded_int(value: Any, *, field: str, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise WebPagesConfigError(f"{field} must be an integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise WebPagesConfigError(f"{field} must be an integer") from exc
    if not minimum <= parsed <= maximum:
        raise WebPagesConfigError(f"{field} must be between {minimum} and {maximum}")
    return parsed


def uuid_value(value: Any, *, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise WebPagesConfigError(f"{field} must be a UUID") from exc


def public_url(
    value: str,
    *,
    host_decisions: dict[str, tuple[bool, str]] | None = None,
) -> str:
    try:
        canonical = canonicalize_url(value)
    except UrlRejected as exc:
        raise WebPagesConfigError(f"invalid web page URL: {exc}") from exc
    host = (urlsplit(canonical.url).hostname or "").lower()
    decision = host_decisions.get(host) if host_decisions is not None else None
    if decision is None:
        decision = public_fetch_target_allowed(canonical)
        if host_decisions is not None:
            host_decisions[host] = decision
    allowed, reason = decision
    if not allowed:
        raise WebPagesConfigError(f"web page URL is not a public fetch target: {reason}")
    return canonical.url
