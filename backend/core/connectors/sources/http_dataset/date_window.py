"""Dated file drops for ``http_dataset``: one request per calendar date.

Many public publishers do not expose a query API at all. They drop one file per
day at a URL that embeds the date (``.../20260922_report.csv``), post
tomorrow's file some time today, and keep yesterday's around. Reading such a
feed means requesting a small window of dates around the sync time, and
tolerating the newest date's file not existing yet.

A ``date_window`` expands ``{date}`` / ``{date:<strftime>}`` placeholders in the
dataset URL (and in string values of the request body) once per calendar date
in ``[today + start_offset_days, today + end_offset_days]``, where "today" is
the sync time in the configured timezone. The dates are an outer axis around
any parameter sweep and pagination walk.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# One request (or one paginated walk) per date. The cap keeps a typo in an
# offset from turning into years of requests; a longer backfill is several
# connectors, or several syncs with a moving window.
MAX_WINDOW_DATES = 400
# Offsets further than this are almost certainly a unit mistake (hours, or a
# year number) rather than a real window.
MAX_OFFSET_DAYS = 36_500
MISSING_POLICIES = ("fail", "skip")
# Status codes that mean "this date's file does not exist (yet)". Everything
# else -- 401, 403, 429, 5xx -- still fails, because it says nothing about
# whether the file was published.
MISSING_FILE_STATUSES = frozenset({404, 410})
DEFAULT_DATE_FORMAT = "%Y-%m-%d"
_PLACEHOLDER_RE = re.compile(r"\{date(?::([^{}]+))?\}")


class DateWindowConfigError(ValueError):
    """Raised for a ``date_window`` block that cannot describe real requests."""


@dataclass(frozen=True)
class DateWindow:
    timezone: str
    start_offset_days: int
    end_offset_days: int
    missing: Literal["fail", "skip"] = "fail"
    # Column recording the ISO date (yyyy-mm-dd) on every row that date's
    # file produced, so rows from different days stay distinguishable.
    label: Optional[str] = None

    def dates(self, now: datetime) -> tuple[date, ...]:
        """Every calendar date in the window, oldest first, for sync time ``now``."""
        today = now.astimezone(ZoneInfo(self.timezone)).date()
        return tuple(
            today + timedelta(days=offset)
            for offset in range(self.start_offset_days, self.end_offset_days + 1)
        )

    def skips(self, status_code: int) -> bool:
        return self.missing == "skip" and status_code in MISSING_FILE_STATUSES


def _offset(raw: dict[str, Any], key: str) -> int:
    value = raw.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int):
        raise DateWindowConfigError(f"date_window.{key} must be an integer number of days")
    if abs(value) > MAX_OFFSET_DAYS:
        raise DateWindowConfigError(
            f"date_window.{key} must be between -{MAX_OFFSET_DAYS} and {MAX_OFFSET_DAYS}"
        )
    return value


def parse_date_window(raw: Any) -> Optional[DateWindow]:
    """Build a :class:`DateWindow` from the ``date_window`` config block."""
    if raw in (None, "", {}):
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DateWindowConfigError(f"date_window is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise DateWindowConfigError("date_window must be a JSON object")
    unknown = sorted(
        set(raw) - {"timezone", "start_offset_days", "end_offset_days", "label", "missing"}
    )
    if unknown:
        raise DateWindowConfigError(f"date_window has unknown fields: {', '.join(unknown)}")

    timezone_name = str(raw.get("timezone") or "UTC").strip()
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise DateWindowConfigError(
            f"date_window.timezone {timezone_name!r} is not an IANA timezone "
            "(for example 'UTC' or 'America/New_York')"
        ) from exc
    start = _offset(raw, "start_offset_days")
    end = _offset(raw, "end_offset_days")
    if start > end:
        raise DateWindowConfigError(
            "date_window.start_offset_days must not be after end_offset_days"
        )
    count = end - start + 1
    if count > MAX_WINDOW_DATES:
        raise DateWindowConfigError(
            f"date_window covers {count} dates, above the limit of {MAX_WINDOW_DATES}. "
            "Narrow the offsets, or backfill in several syncs."
        )
    missing = str(raw.get("missing") or "fail").strip()
    if missing not in MISSING_POLICIES:
        raise DateWindowConfigError(
            f"date_window.missing must be one of {', '.join(MISSING_POLICIES)}, got {missing!r}"
        )
    label = raw.get("label")
    if label is not None and (not isinstance(label, str) or not label.strip()):
        raise DateWindowConfigError("date_window.label must be a non-empty column name")
    return DateWindow(
        timezone=timezone_name,
        start_offset_days=start,
        end_offset_days=end,
        missing=missing,  # type: ignore[arg-type]
        label=label.strip() if label else None,
    )


def has_placeholder(value: Any) -> bool:
    """Whether a URL or JSON body carries at least one date placeholder."""
    if isinstance(value, str):
        return _PLACEHOLDER_RE.search(value) is not None
    if isinstance(value, dict):
        return any(has_placeholder(item) for item in value.values())
    if isinstance(value, list):
        return any(has_placeholder(item) for item in value)
    return False


def render(value: Any, day: date) -> Any:
    """Substitute ``day`` into every placeholder of a string or JSON body."""
    if isinstance(value, str):
        return _PLACEHOLDER_RE.sub(
            lambda match: day.strftime(match.group(1) or DEFAULT_DATE_FORMAT), value
        )
    if isinstance(value, dict):
        return {key: render(item, day) for key, item in value.items()}
    if isinstance(value, list):
        return [render(item, day) for item in value]
    return value


def strip_placeholders(value: str) -> str:
    return _PLACEHOLDER_RE.sub("", value)


__all__ = [
    "MAX_WINDOW_DATES",
    "DateWindow",
    "DateWindowConfigError",
    "has_placeholder",
    "parse_date_window",
    "render",
    "strip_placeholders",
]
