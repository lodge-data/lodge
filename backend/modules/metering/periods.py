"""UTC period boundary helpers shared by core metering and enterprise quotas."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.models.tenants.quotas import (
    QUOTA_PERIOD_DAILY,
    QUOTA_PERIOD_HOURLY,
    QUOTA_PERIOD_MONTHLY,
    QUOTA_PERIOD_TOTAL,
    QUOTA_PERIODS,
)


class UnknownPeriodError(ValueError):
    """Raised when a metering or quota period name is not recognized."""


def period_cutoff(period: str, now: datetime) -> datetime:
    """Return the UTC start-of-period cutoff for ``aggregate_usage``.

    ``now`` must be timezone-aware.
    """
    if now.tzinfo is None:
        raise ValueError(
            "period_cutoff requires tz-aware datetime; "
            "callers must normalise via astimezone(timezone.utc) first"
        )
    if period == QUOTA_PERIOD_MONTHLY:
        return datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    if period == QUOTA_PERIOD_DAILY:
        return datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    if period == QUOTA_PERIOD_HOURLY:
        return datetime(now.year, now.month, now.day, now.hour, tzinfo=timezone.utc)
    if period == QUOTA_PERIOD_TOTAL:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    raise UnknownPeriodError(f"unknown period {period!r}; must be one of {sorted(QUOTA_PERIODS)!r}")
