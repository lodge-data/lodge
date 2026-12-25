"""Parse raw extracted property strings into typed values.

Values arrive verbatim from open-vocab extraction ("1,200 students",
"c. 1871", "Yes"); the declared value_type on the property definition decides
which typed column the parsed form lands in. Parse failures PARK
(``parse_status='unparsed'``, typed columns NULL, raw kept filterable as
text) - a dirty value is pipeline data, never a drop.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Mapping, Optional, Sequence

from backend.models.knowledge.ontology_property_values import (
    PARSE_STATUS_PARSED,
    PARSE_STATUS_UNPARSED,
)

_NUMBER_TOKEN = re.compile(r"[-+]?\$?\s*\d[\d,]*(?:\.\d+)?%?")
_YEAR_ONLY = re.compile(r"^\s*(?:c\.?|circa|~)?\s*(\d{4})\s*$", re.IGNORECASE)
# Shared with property_filters so filter-side boolean parsing accepts exactly
# the words the writer accepts (a filter that rejects what the sync parsed
# makes stored values unreachable).
BOOLEAN_TRUE_WORDS = frozenset({"true", "yes", "y", "1"})
BOOLEAN_FALSE_WORDS = frozenset({"false", "no", "n", "0"})


@dataclass(frozen=True)
class ParsedPropertyValue:
    value_type: str
    raw_text: str
    parse_status: str
    value_text: Optional[str] = None
    value_number: int | float | Decimal | None = None
    value_boolean: Optional[bool] = None
    value_date: Optional[date] = None
    #: The instant the text named, when it carried a time of day.
    value_timestamp: Optional[datetime] = None


def numeric_storage_value(value: int | float | Decimal | None) -> Decimal | None:
    """Match the exact decimal representation written by COPY and NUMERIC."""
    return Decimal(str(value)) if value is not None else None


def _raw_to_text(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, (list, tuple)):
        return "; ".join(str(item) for item in raw)
    return str(raw)


def _parse_number(text: str) -> Optional[float]:
    match = _NUMBER_TOKEN.search(text)
    if match is None:
        return None
    token = match.group(0).replace("$", "").replace(",", "").replace("%", "").strip()
    try:
        return float(token)
    except ValueError:
        return None


def _parse_boolean(text: str) -> Optional[bool]:
    low = text.strip().lower()
    if low in BOOLEAN_TRUE_WORDS:
        return True
    if low in BOOLEAN_FALSE_WORDS:
        return False
    return None


# Values longer than this cannot plausibly be a date; skip the parser (the
# value parks with raw_text intact) instead of feeding it adversarial input.
_MAX_DATE_INPUT = 64
#: A bare calendar day, with no time of day to keep.
_DAY_ONLY_RE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}")


def _parse_date(text: str) -> Optional[date]:
    parsed = _parse_instant(text)
    return parsed[0] if parsed is not None else None


def _parse_instant(text: str) -> Optional[tuple[date, Optional[datetime]]]:
    """The day the text names, and the instant when it carried a time.

    The instant is ``None`` for a bare day ("2026-09-19") and for a bare
    year, so a value that never named a time is not given a midnight it
    does not have.
    """

    if len(text) > _MAX_DATE_INPUT:
        return None
    year_match = _YEAR_ONLY.match(text)
    if year_match is not None:
        year = int(year_match.group(1))
        if 1 <= year <= 9999:
            return date(year, 1, 1), None
        return None
    try:
        from dateutil import parser as date_parser

        parsed = date_parser.parse(text, dayfirst=False, fuzzy=False)
    except (ValueError, OverflowError):
        return None
    if _DAY_ONLY_RE.fullmatch(text.strip()) is not None:
        return parsed.date(), None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.date(), parsed


def _normalize_enum(
    text: str, enum_values: Sequence[str], value_aliases: Mapping[str, Any]
) -> Optional[str]:
    stripped = text.strip()
    for alias, canonical in (value_aliases or {}).items():
        if stripped.lower() == str(alias).strip().lower():
            return str(canonical)
    for candidate in enum_values or []:
        if stripped.lower() == str(candidate).strip().lower():
            return str(candidate)
    return None


def parse_property_value(
    raw: Any,
    *,
    value_type: str,
    enum_values: Sequence[str] | None = None,
    value_aliases: Mapping[str, Any] | None = None,
) -> ParsedPropertyValue:
    """Parse one raw value against its declared type; park on failure."""

    raw_text = _raw_to_text(raw)
    stripped = raw_text.strip()

    def _unparsed() -> ParsedPropertyValue:
        return ParsedPropertyValue(
            value_type=value_type,
            raw_text=raw_text,
            parse_status=PARSE_STATUS_UNPARSED,
            value_text=stripped or None,
        )

    if not stripped:
        return _unparsed()

    if value_type == "number":
        number: int | float | Decimal | None
        if isinstance(raw, Decimal):
            number = raw if raw.is_finite() else None
        elif isinstance(raw, int) and not isinstance(raw, bool):
            number = raw
        elif isinstance(raw, float):
            number = raw if math.isfinite(raw) else None
        else:
            number = _parse_number(stripped)
        if number is None:
            return _unparsed()
        return ParsedPropertyValue(
            value_type=value_type,
            raw_text=raw_text,
            parse_status=PARSE_STATUS_PARSED,
            value_text=stripped,
            value_number=number,
        )
    if value_type == "boolean":
        parsed_bool = _parse_boolean(stripped)
        if parsed_bool is None:
            return _unparsed()
        return ParsedPropertyValue(
            value_type=value_type,
            raw_text=raw_text,
            parse_status=PARSE_STATUS_PARSED,
            value_text=stripped,
            value_boolean=parsed_bool,
        )
    if value_type == "date":
        parsed_instant = _parse_instant(stripped)
        if parsed_instant is None:
            return _unparsed()
        parsed_date, parsed_timestamp = parsed_instant
        return ParsedPropertyValue(
            value_type=value_type,
            raw_text=raw_text,
            parse_status=PARSE_STATUS_PARSED,
            value_text=stripped,
            value_date=parsed_date,
            value_timestamp=parsed_timestamp,
        )
    if value_type == "enum":
        canonical = _normalize_enum(stripped, enum_values or [], value_aliases or {})
        if canonical is None:
            return _unparsed()
        return ParsedPropertyValue(
            value_type=value_type,
            raw_text=raw_text,
            parse_status=PARSE_STATUS_PARSED,
            value_text=canonical,
        )
    # string / url (and any unknown declared type): normalized text form.
    # value_aliases apply here too - "Wisconsin" -> "WI" for a string-typed
    # `state` - so the FILTER surface (value_text) is canonical while the
    # display model (JSONB + raw_text) keeps what the document said.
    aliased = None
    for alias, canonical in (value_aliases or {}).items():
        if stripped.lower() == str(alias).strip().lower():
            aliased = str(canonical)
            break
    return ParsedPropertyValue(
        value_type=value_type,
        raw_text=raw_text,
        parse_status=PARSE_STATUS_PARSED,
        value_text=aliased if aliased is not None else stripped,
    )


__all__ = [
    "BOOLEAN_FALSE_WORDS",
    "BOOLEAN_TRUE_WORDS",
    "ParsedPropertyValue",
    "parse_property_value",
]
