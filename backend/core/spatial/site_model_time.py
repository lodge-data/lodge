"""Canonical observation time handling for immutable site-model revisions."""

from __future__ import annotations

from datetime import datetime, timezone


def site_model_observed_at(value: object | None) -> datetime:
    """Return one timezone-aware UTC observation time, defaulting to now."""

    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            raise ValueError("site-model observation time is empty")
        try:
            value = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("site-model observation time is not valid ISO 8601") from exc
    if not isinstance(value, datetime):
        raise ValueError("site-model observation time must be an ISO 8601 timestamp")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("site-model observation time must include a timezone")
    return value.astimezone(timezone.utc)


__all__ = ["site_model_observed_at"]
