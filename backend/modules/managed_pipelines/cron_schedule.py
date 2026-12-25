"""Timezone-aware cron next-fire computation.

Both the dispatch loop (recomputing after each fire) and the definition
service (seeding the first fire on create/edit/enable) must evaluate a
cron expression the SAME way, or a schedule fires at one time initially
and a different time thereafter. This is the single implementation they
share: the cron is evaluated in the trigger's IANA zone (so "9am" is 9am
local, DST included) and the result is normalized to UTC for storage.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter  # type: ignore[import-untyped]

logger = logging.getLogger(__name__)


def cron_zone(name: str) -> tzinfo:
    """Resolve a cron trigger's stored timezone to a tzinfo, defaulting to
    UTC. A bad/legacy value (e.g. the old freeform "CST", which is not an
    IANA zone) must never raise: this runs inside the scheduler's trigger
    sweep, where an exception would abort every trigger, not just this one.
    Save-time validation rejects bad zones; this is the runtime backstop for
    legacy rows and direct-DB writes."""
    if not name or name == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("cron trigger has unknown timezone %r; firing in UTC", name)
        return timezone.utc


def cron_next_fire_at(schedule: str, timezone_name: str, now: datetime) -> datetime:
    """The next UTC instant a cron expression fires, evaluated in its zone.

    ``now`` is treated as UTC when naive. croniter returns a datetime in the
    same zone as its tz-aware base, so we anchor on now-in-zone and convert
    the result back to UTC.
    """
    base = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    local_now = base.astimezone(cron_zone(timezone_name))
    return croniter(schedule, local_now).get_next(datetime).astimezone(timezone.utc)
