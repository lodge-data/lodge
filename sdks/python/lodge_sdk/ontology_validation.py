"""Validation and page shapes shared by Python ontology reads."""

import re
from datetime import datetime
from typing import Any, Optional, Sequence

_UUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I
)
_GRANULARITIES = {"raw", "minute", "hour", "day", "month", "year"}


class OntologyRequestError(ValueError):
    """An option failed validation before any request was sent."""


def _uuid(value: Any, name: str) -> str:
    text = str(value)
    if not _UUID.match(text):
        raise OntologyRequestError(f"{name} must be a UUID.")
    return text


def _uuid_list(values: Sequence[Any], name: str) -> list[str]:
    if not values:
        raise OntologyRequestError(f"{name} must contain at least one UUID.")
    return [_uuid(value, name) for value in values]


def _text(value: Optional[str], name: str) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise OntologyRequestError(f"{name} must be a string.")
    return value


def _strings(values: Optional[Sequence[str]], name: str) -> list[str]:
    if values is None:
        return []
    for item in values:
        if not isinstance(item, str) or not item:
            raise OntologyRequestError(f"Each {name} value must be a non-empty string.")
    return list(values)


def _integer(value: Optional[int], name: str, fallback: int, minimum: int) -> int:
    """Shape check only; the server owns the upper bounds and answers 422."""

    if value is None:
        return fallback
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise OntologyRequestError(f"{name} must be an integer of at least {minimum}.")
    return value


def _optional_iso(value: Any, name: str) -> Optional[str]:
    return None if value is None else _iso(value, name)


def _iso(value: Any, name: str) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    text = _text(value, name)
    if text is None:
        raise OntologyRequestError(f"{name} must be an ISO 8601 date.")
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise OntologyRequestError(f"{name} must be an ISO 8601 date.") from exc
    return text


def _view(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if value not in ("full", "summary"):
        raise OntologyRequestError("view must be full or summary.")
    return value


def _page(items: list[Any], limit: int, offset: int) -> dict[str, Any]:
    has_more = len(items) > limit
    return {
        "items": items[:limit],
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "next_offset": offset + limit if has_more else None,
    }
