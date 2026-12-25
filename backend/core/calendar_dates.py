"""Calendar-date parsing and Google Sheets serial-date conversion.

Only unambiguous calendar dates are accepted: ISO ``YYYY-MM-DD`` strings,
midnight UTC/naive ISO timestamps (``00:00:00``), ``datetime.date``, and
midnight ``datetime.datetime``. Non-midnight timestamps and non-UTC offsets
return ``None`` so time-of-day information is never silently dropped.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from typing import Any

#: Google Sheets serial epoch: serial ``N`` is ``_SHEETS_EPOCH + N days``.
_SHEETS_EPOCH = date(1899, 12, 30)
_MAX_SHEETS_SERIAL = (date(9999, 12, 31) - _SHEETS_EPOCH).days
_CALENDAR_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T ]00:00:00(?:\.0+)?(?:Z|[+-]00:?00)?)?$")


def calendar_date_iso(value: Any) -> str | None:
    """Return ``YYYY-MM-DD`` when ``value`` is an unambiguous calendar date, else ``None``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        if value.hour or value.minute or value.second or value.microsecond:
            return None
        if value.tzinfo is not None and value.utcoffset() != timedelta(0):
            return None
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return None
    match = _CALENDAR_DATE_RE.match(value.strip())
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1)).isoformat()
    except ValueError:
        return None


def sheets_serial_to_iso_date(serial: Any) -> str | None:
    """Convert an integer-valued Google Sheets date serial number to ``YYYY-MM-DD``."""
    if isinstance(serial, bool) or not isinstance(serial, (int, float)):
        return None
    if not math.isfinite(serial):
        return None
    whole = round(serial)
    if abs(serial - whole) > 1e-9 or not 1 <= whole <= _MAX_SHEETS_SERIAL:
        return None
    return (_SHEETS_EPOCH + timedelta(days=whole)).isoformat()


def iso_date_to_sheets_serial(value: Any) -> int | None:
    """Convert a calendar date to a Google Sheets integer serial number, or ``None``."""
    iso = calendar_date_iso(value)
    if iso is None:
        return None
    delta = (date.fromisoformat(iso) - _SHEETS_EPOCH).days
    return delta if 1 <= delta <= _MAX_SHEETS_SERIAL else None


__all__ = [
    "calendar_date_iso",
    "iso_date_to_sheets_serial",
    "sheets_serial_to_iso_date",
]
