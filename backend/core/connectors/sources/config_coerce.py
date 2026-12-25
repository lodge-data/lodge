"""Shared config-validation helpers for connector ``__init__`` paths.

Every connector's constructor parses its ``config`` dict with the same
shapes: an integer in a bounded range, a UUID string, a non-empty list
of strings, a list of http(s) URLs. The duplicated implementations
across 10+ sources got just unique enough (different exception
classes, slightly different error messages, occasional extra checks)
that lifting them required either a callback-shaped helper or an
``error_class`` parameter -- the latter is simpler and what this
module uses.

Each helper accepts ``error_class: type[ValueError]`` defaulting to
``ValueError``. Connectors with their own ``XConfigError(ValueError)``
exception pass it through so the raised error type matches the
connector's published API (and existing tests pass without rewriting
exception assertions).
"""

from __future__ import annotations

import uuid
from typing import Any


def coerce_int(
    value: Any,
    *,
    field: str,
    default: int,
    minimum: int,
    maximum: int,
    error_class: type[ValueError] = ValueError,
) -> int:
    """Validate an int config field with default + range.

    ``bool`` is rejected explicitly because ``isinstance(True, int)``
    is ``True`` in Python and operator config that pastes ``true`` as
    a boolean should not silently become 1.
    """

    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise error_class(f"config.{field} must be an integer.")
    if not minimum <= value <= maximum:
        raise error_class(f"config.{field} must be between {minimum} and {maximum}.")
    return value


def coerce_uuid(
    value: Any,
    *,
    field: str,
    error_class: type[ValueError] = ValueError,
) -> uuid.UUID:
    """Accept ``UUID`` or its string form; reject everything else."""

    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str) or not value.strip():
        raise error_class(f"config.{field} must be a UUID string.")
    try:
        return uuid.UUID(value.strip())
    except ValueError as exc:
        raise error_class(f"config.{field} is not a valid UUID: {value!r}") from exc


def coerce_string_list(
    value: Any,
    *,
    field: str,
    allow_empty: bool = False,
    error_class: type[ValueError] = ValueError,
) -> list[str]:
    """Strip blank entries from a list of strings.

    Returns the cleaned list (stripped, dedupe-ordered by first-seen).
    Raises ``error_class`` when:
    - ``value`` is not a list
    - any entry is non-string
    - the cleaned list is empty AND ``allow_empty=False``
    """

    if value is None and allow_empty:
        return []
    if not isinstance(value, list):
        raise error_class(f"config.{field} must be a list of strings.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for entry in value:
        if not isinstance(entry, str):
            raise error_class(f"config.{field} contains non-string entry: {entry!r}")
        stripped = entry.strip()
        if not stripped:
            continue
        if stripped not in seen:
            seen.add(stripped)
            cleaned.append(stripped)
    if not cleaned and not allow_empty:
        raise error_class(f"config.{field} must contain at least one entry.")
    return cleaned


def coerce_url_list(
    value: Any,
    *,
    field: str,
    allow_empty: bool = False,
    error_class: type[ValueError] = ValueError,
) -> list[str]:
    """Like ``coerce_string_list`` but requires each entry to be an http(s) URL."""

    cleaned = coerce_string_list(
        value, field=field, allow_empty=allow_empty, error_class=error_class
    )
    for entry in cleaned:
        if not (entry.startswith("http://") or entry.startswith("https://")):
            raise error_class(
                f"config.{field} entry must start with http:// or https://: {entry!r}"
            )
    return cleaned


__all__ = [
    "coerce_int",
    "coerce_string_list",
    "coerce_url_list",
    "coerce_uuid",
]
