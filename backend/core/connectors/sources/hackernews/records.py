"""Hacker News item row normalization."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional


def _unix_to_iso(value: Any) -> Optional[str]:
    if not isinstance(value, int) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def _row_from_item(
    *,
    stream: str,
    item_id: int,
    rank: int,
    item: dict[str, Any],
    synced_at: str,
) -> dict[str, Any]:
    kids = item.get("kids")
    return {
        "stream": stream,
        "item_id": item_id,
        "rank": rank,
        "type": item.get("type"),
        "by": item.get("by"),
        "time": item.get("time"),
        "time_iso": _unix_to_iso(item.get("time")),
        "title": item.get("title"),
        "url": item.get("url"),
        "score": item.get("score"),
        "descendants": item.get("descendants"),
        "text": item.get("text"),
        "kids_count": len(kids) if isinstance(kids, list) else None,
        "dead": bool(item.get("dead", False)),
        "deleted": bool(item.get("deleted", False)),
        "synced_at": synced_at,
    }
