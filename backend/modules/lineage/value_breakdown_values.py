"""Read stored values as numbers, dates and categories for a breakdown.

Apps store the same kind of value many ways ("1200", 1200, "$1,200.00";
"2026-08-14", "2026-08-14 00:00:00"), so a property's kind is the declared
ontology type when there is one and is otherwise sniffed from its values.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any, Literal

ValueKind = Literal["number", "date", "boolean", "text", "other"]

#: A sniffed property is a number or a date when this share of values parse.
SNIFF_SHARE = 0.8

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_NUMBER = re.compile(r"^[-+]?[$€£¥]?\s*[-+]?\d[\d,]*(\.\d+)?$")


def number_of(value: Any) -> float | None:
    """A finite number from a stored value, including "$1,200.50"; else ``None``."""

    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        text = value.strip()
        if not text or not _NUMBER.match(text):
            return None
        try:
            number = float(re.sub(r"[$€£¥,\s]", "", text))
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def date_of(value: Any) -> str | None:
    """The ISO calendar date (``YYYY-MM-DD``) a stored value names, else ``None``."""

    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and _DATE.match(value.strip()):
        head = value.strip()[:10]
        try:
            return date.fromisoformat(head).isoformat()
        except ValueError:
            return None
    return None


def text_of(value: Any) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return format(value, "g")
    return None


def present(value: Any) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def property_kind(name: str, values: Sequence[Any], declared: str | None) -> ValueKind:
    """What a property holds: declared when the ontology says, else sniffed."""

    if declared == "number":
        return "number"
    if declared == "date":
        return "date"
    if declared == "boolean":
        return "boolean"
    if declared in ("string", "enum"):
        return "text"
    if declared is not None:
        return "other"
    found = [value for value in values if present(value)]
    if not found:
        return "other"
    if all(isinstance(value, bool) for value in found):
        return "boolean"
    if sum(date_of(value) is not None for value in found) >= SNIFF_SHARE * len(found):
        return "date"
    if sum(number_of(value) is not None for value in found) >= SNIFF_SHARE * len(found):
        return "number"
    if all(isinstance(value, (str, int, float)) for value in found):
        return "text"
    return "other"


def humanize(name: str) -> str:
    text = re.sub(r"[_\-]+", " ", name).strip()
    return text[:1].upper() + text[1:] if text else name


__all__ = ["ValueKind", "date_of", "humanize", "number_of", "present", "property_kind", "text_of"]
