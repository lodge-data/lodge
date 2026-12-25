"""Check one property value against its declared type, normalizing what is unambiguous.

Coerced: a numeric string to a number, ``"true"``/``"false"`` to a boolean, a
date or datetime to ISO 8601, a WKT or GeoJSON geometry to WKT, a number to a
string for a ``string`` property. A ``json`` property stores any JSON value as
given; a string stays a string and is never parsed. Refused: anything that
would need a guess (``"yes"``, ``"01/02/2020"``, ``"12 kg"``), an enum value
outside ``enum_values``, a URL that is not http(s), a non-whole number for an
``integer`` property, a ``json`` value JSON cannot hold (``NaN``, a set).
``None`` always passes: it clears a value.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from backend.core.geometry_values import parse_geometry_value
from backend.core.utils.datetime import parse_iso_instant, to_aware_utc
from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_INTEGER,
    PROPERTY_TYPE_BOOLEAN,
    PROPERTY_TYPE_DATE,
    PROPERTY_TYPE_ENUM,
    PROPERTY_TYPE_GEOMETRY,
    PROPERTY_TYPE_JSON,
    PROPERTY_TYPE_NUMBER,
    PROPERTY_TYPE_STRING,
    PROPERTY_TYPE_URL,
)

_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_YEAR = re.compile(r"^\d{4}$")
_YEAR_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_EXAMPLES = {
    PROPERTY_TYPE_STRING: '"Madison, WI"',
    PROPERTY_TYPE_NUMBER: "42 or 3.5",
    PROPERTY_TYPE_BOOLEAN: "true or false",
    PROPERTY_TYPE_DATE: '"2024-03-15" or "2024-03-15T09:30:00Z"',
    PROPERTY_TYPE_URL: '"https://example.com/page"',
    PROPERTY_TYPE_GEOMETRY: '"POINT (-89.4 43.07)" or a GeoJSON geometry object',
    PROPERTY_TYPE_JSON: '{"stops": ["A", "B"]} or any other JSON value',
}


class PropertyWriteError(ValueError):
    """A property in an entity write that cannot be stored as given (422)."""


def coerce_property_value(
    name: str, definition: Mapping[str, Any], value: Any, *, entity_type: str
) -> Any:
    """``value`` as stored for ``definition``'s type, or :class:`PropertyWriteError`."""

    if value is None:
        return None
    declared = str(definition.get("type") or PROPERTY_TYPE_STRING)
    coerce = _COERCERS.get(declared, _string)
    result = coerce(value, definition)
    if result is _REFUSED:
        raise PropertyWriteError(
            refusal_message(name, declared, value, entity_type=entity_type, definition=definition)
        )
    return result


def refusal_message(
    name: str,
    declared: str,
    value: Any,
    *,
    entity_type: str,
    definition: Mapping[str, Any],
) -> str:
    try:
        shown = json.dumps(value, default=str)
    except (ValueError, RecursionError):
        shown = f"a {type(value).__name__} that cannot be shown as JSON"
    if len(shown) > _SHOWN_LIMIT:
        # A refused route plan can be hundreds of kilobytes; the message names
        # the property and the type, which is what the writer acts on.
        shown = f"{shown[:_SHOWN_LIMIT]}... ({len(shown)} characters)"
    if declared == PROPERTY_TYPE_ENUM:
        allowed = ", ".join(json.dumps(v) for v in definition.get("enum_values") or [])
        example = f"one of {allowed}"
    elif declared == PROPERTY_TYPE_NUMBER and definition.get(PROPERTY_INTEGER) is True:
        example = "a whole number such as 42"
    else:
        example = _EXAMPLES.get(declared, '"text"')
    return (
        f"Property {name!r} on entity type {entity_type!r} is declared {declared!r}"
        f"{' (whole numbers only)' if definition.get(PROPERTY_INTEGER) is True else ''}, "
        f"and the value {shown} is not a valid {declared}. Send a value such as {example}."
    )


_REFUSED = object()
_SHOWN_LIMIT = 300


def _string(value: Any, _definition: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        return value
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value) if isinstance(value, int) or math.isfinite(value) else _REFUSED
    return _REFUSED


def _number(value: Any, definition: Mapping[str, Any]) -> Any:
    if isinstance(value, bool):
        return _REFUSED
    number: int | float | Decimal
    if isinstance(value, int | float):
        number = value
    elif isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
        number = Decimal(value.strip())
    else:
        return _REFUSED
    try:
        finite = math.isfinite(float(number))
    except (OverflowError, ValueError):
        return _REFUSED
    if not finite:
        return _REFUSED
    if isinstance(number, int):
        return number
    if definition.get(PROPERTY_INTEGER) is True:
        if number != int(number):
            return _REFUSED
        return int(number)
    if isinstance(number, Decimal) and number == number.to_integral_value():
        return int(number)
    result = float(number)
    return result if math.isfinite(result) else _REFUSED


def _boolean(value: Any, _definition: Mapping[str, Any]) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return _REFUSED


def _date(value: Any, _definition: Mapping[str, Any]) -> Any:
    if isinstance(value, datetime):
        return to_aware_utc(value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return _REFUSED
    text = value.strip()
    if _YEAR.match(text) or _YEAR_MONTH.match(text):
        return text
    if len(text) == 10:
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return _REFUSED
    try:
        return parse_iso_instant(text).isoformat()
    except ValueError:
        return _REFUSED


def _url(value: Any, _definition: Mapping[str, Any]) -> Any:
    if not isinstance(value, str):
        return _REFUSED
    text = value.strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        return _REFUSED
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or " " in text:
        return _REFUSED
    return text


def _enum(value: Any, definition: Mapping[str, Any]) -> Any:
    allowed = definition.get("enum_values") or []
    return value if isinstance(value, str) and value in allowed else _REFUSED


def _geometry(value: Any, _definition: Mapping[str, Any]) -> Any:
    if not isinstance(value, str | Mapping):
        return _REFUSED
    geometry = parse_geometry_value(value)
    if geometry is None or geometry.is_empty:
        return _REFUSED
    return geometry.wkt


def _json(value: Any, _definition: Mapping[str, Any]) -> Any:
    # The stored value lands in JSONB, which holds no NaN or Infinity and no
    # non-JSON container; anything json.dumps refuses (including nesting too
    # deep to serialize) is refused here, before the database does it
    # mid-transaction.
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return _REFUSED
    return value


_COERCERS = {
    PROPERTY_TYPE_STRING: _string,
    PROPERTY_TYPE_NUMBER: _number,
    PROPERTY_TYPE_BOOLEAN: _boolean,
    PROPERTY_TYPE_DATE: _date,
    PROPERTY_TYPE_URL: _url,
    PROPERTY_TYPE_ENUM: _enum,
    PROPERTY_TYPE_GEOMETRY: _geometry,
    PROPERTY_TYPE_JSON: _json,
}


__all__ = ["PropertyWriteError", "coerce_property_value"]
