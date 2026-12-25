"""Read Google API error bodies the same way for every Google connector.

Google reports a per-user or per-project quota as HTTP 403, not only as 429,
so a status code alone cannot tell "you may not read this" from "slow down".
The reason codes in the error body can.
"""

from __future__ import annotations

import json
from typing import Any

#: Error reasons Google uses for quota and rate limits. A sync that sees one
#: should wait and retry, never ask the person to reconnect.
GOOGLE_RATE_LIMIT_REASONS = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED", "quotaExceeded"}
)


def google_error_reasons(payload: Any) -> list[str]:
    """Every reason code in a Google error body, old and new formats."""
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return []
    entries: list[Any] = []
    for key in ("errors", "details"):
        listed = error.get(key)
        if isinstance(listed, list):
            entries.extend(listed)
    return [
        str(entry["reason"])
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("reason"), str)
    ]


def is_google_rate_limited(payload: Any) -> bool:
    """True when a Google error body reports a quota or rate limit."""
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict) and "quota exceeded" in str(error.get("message") or "").lower():
        return True
    return any(reason in GOOGLE_RATE_LIMIT_REASONS for reason in google_error_reasons(payload))


def http_error_payload(exc: BaseException) -> dict[str, Any]:
    """The JSON body of a googleapiclient ``HttpError``, or {} when it has none."""
    content = getattr(exc, "content", None)
    if isinstance(content, bytes):
        try:
            content = content.decode("utf-8")
        except UnicodeDecodeError:
            return {}
    if not isinstance(content, str) or not content:
        return {}
    try:
        payload = json.loads(content)
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


__all__ = [
    "GOOGLE_RATE_LIMIT_REASONS",
    "google_error_reasons",
    "http_error_payload",
    "is_google_rate_limited",
]
