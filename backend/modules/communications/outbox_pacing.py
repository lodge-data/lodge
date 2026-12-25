"""Compute a sender queue's next delivery opportunity in its local time zone."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

#: Automatic mailbox warmup ramp: 5/day on days 0-3, +5 every 4 local days up to target limit.
WARMUP_START_LIMIT = 5
WARMUP_STEP_SIZE = 5
WARMUP_STEP_DAYS = 4


def effective_daily_limit(
    daily_limit: int,
    *,
    warmup_started_at: datetime | None,
    now: datetime,
    tz: ZoneInfo,
) -> int:
    """Today's daily send cap for one mailbox, honoring an optional warmup ramp."""
    if daily_limit < 1:
        raise ValueError("Daily limit must be positive")
    if now.tzinfo is None:
        raise ValueError("Current timestamp must carry a time zone")
    if warmup_started_at is None:
        return daily_limit
    if warmup_started_at.tzinfo is None:
        raise ValueError("Warmup timestamp must carry a time zone")
    start_day = warmup_started_at.astimezone(tz).date()
    current_day = now.astimezone(tz).date()
    elapsed_days = max(0, (current_day - start_day).days)
    ramped = WARMUP_START_LIMIT + (elapsed_days // WARMUP_STEP_DAYS) * WARMUP_STEP_SIZE
    return min(daily_limit, ramped)


@dataclass(frozen=True)
class SendWindow:
    timezone: ZoneInfo
    starts_at: time
    ends_at: time
    daily_limit: int
    weekdays: frozenset[int]

    def __post_init__(self) -> None:
        if self.starts_at.tzinfo or self.ends_at.tzinfo or self.starts_at >= self.ends_at:
            raise ValueError("Provide a same-day sending window in the sender's local time")
        if not self.weekdays or not self.weekdays <= frozenset(range(7)):
            raise ValueError("Select at least one valid sending day")
        if self.daily_limit < 1:
            raise ValueError("Daily limit must be positive")

    def bounds(self, day: date) -> tuple[datetime, datetime]:
        start = datetime.combine(day, self.starts_at, self.timezone).astimezone(timezone.utc)
        end = datetime.combine(day, self.ends_at.replace(fold=1), self.timezone).astimezone(
            timezone.utc
        )
        return start, end

    def next_attempt(
        self,
        *,
        now: datetime,
        attempts_today: int,
        last_attempt_at: datetime | None,
        queued_today: int | None = None,
    ) -> datetime:
        """Earliest allowable claim. Read and reserve the attempt atomically.

        A provider attempt counts even if delivery cannot be confirmed. Within
        an active day's window, spacing flexes to fit the remaining sends
        evenly across the time left before ``ends_at`` (floored at 1 minute),
        so approvals later in the day still deliver the full daily queue while
        an interrupted worker resumes at most one message instead of bursting.
        """
        if now.tzinfo is None or (last_attempt_at is not None and last_attempt_at.tzinfo is None):
            raise ValueError("Attempt timestamps must carry a time zone")
        if attempts_today < 0:
            raise ValueError("Attempt count cannot be negative")
        if queued_today is not None and queued_today < 0:
            raise ValueError("Queued count cannot be negative")

        instant = now.astimezone(timezone.utc)
        current_day = instant.astimezone(self.timezone).date()
        last_attempt = (
            last_attempt_at.astimezone(timezone.utc) if last_attempt_at is not None else None
        )
        day = (
            max(current_day, last_attempt.astimezone(self.timezone).date())
            if last_attempt
            else current_day
        )
        while True:
            start, end = self.bounds(day)
            if day.weekday() in self.weekdays and start < end:
                reserved = attempts_today if day == current_day else 0
                remaining_limit = self.daily_limit - reserved
                if remaining_limit > 0:
                    remaining = (
                        min(remaining_limit, max(1, queued_today))
                        if day == current_day and queued_today is not None
                        else remaining_limit
                    )
                    if last_attempt is not None and last_attempt >= start:
                        remaining_window = max(timedelta(0), end - last_attempt)
                        spacing = max(
                            timedelta(minutes=1),
                            remaining_window / (remaining + 1),
                        )
                        earliest = max(start, instant, last_attempt + spacing)
                    elif last_attempt is not None:
                        earliest = max(start, instant, last_attempt + timedelta(minutes=1))
                    else:
                        earliest = max(start, instant)
                    if earliest < end:
                        return earliest
            day += timedelta(days=1)
