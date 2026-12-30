"""Tell the AI what day it is for the person it works for.

"Every Monday at 8" means the person's own Monday. The browser sends its time
zone with a message, and the AI reads one line about it, added only when the
day or the zone changed, so a chat's saved history keeps its prefix.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PREFIX = "<person_clock>"
SUFFIX = "</person_clock>"


def person_clock_message(
    messages: list[dict[str, Any]], time_zone: str | None, *, now: datetime | None = None
) -> dict[str, str] | None:
    """The line to add before the person's message, or None when it is known already."""

    if not time_zone:
        return None
    try:
        local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(time_zone))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    day = f"It is {local:%A}, {local:%B} {local.day}, {local.year} for this person."
    zone = (
        f"Their time zone is {time_zone}; use it for times they mention unless they say otherwise."
    )
    content = f"{PREFIX}{day} {zone}{SUFFIX}"
    for message in reversed(messages):
        earlier = message.get("content")
        if isinstance(earlier, str) and earlier.startswith(PREFIX):
            return None if earlier == content else {"role": "user", "content": content}
    return {"role": "user", "content": content}


__all__ = ["person_clock_message"]
