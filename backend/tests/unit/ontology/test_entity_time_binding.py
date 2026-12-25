"""The type-level valid-time binding: validation, parsing, and the window."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from backend.modules.ontology.entity_types.time_binding import (
    TimeBinding,
    parse_instant,
    time_binding_from_config,
    valid_window,
)
from backend.modules.ontology.entity_types.validation import (
    InvalidPropertyError,
    validate_time_binding,
)

_PROPS = [
    {"name": "onset", "type": "date"},
    {"name": "expires", "type": "date"},
    {"name": "headline", "type": "string"},
    {"name": "severity", "type": "number"},
]


def test_a_binding_needs_at_least_one_declared_date_property() -> None:
    validate_time_binding({}, properties=_PROPS)
    validate_time_binding({"valid_from_property": "onset"}, properties=_PROPS)
    validate_time_binding({"valid_to_property": "expires"}, properties=_PROPS)
    validate_time_binding(
        {"valid_from_property": "onset", "valid_to_property": "expires"}, properties=_PROPS
    )
    with pytest.raises(InvalidPropertyError, match="unknown key"):
        validate_time_binding({"srid": 4326}, properties=_PROPS)


def test_a_binding_refuses_unknown_keys_strings_and_the_same_property_twice() -> None:
    with pytest.raises(InvalidPropertyError, match="unknown key"):
        validate_time_binding({"valid_from_property": "onset", "kind": "x"}, properties=_PROPS)
    # A string IS accepted: an ingested ISO timestamp lands as one, and
    # nothing coerces a ``date`` value either, so the parse is the real gate.
    validate_time_binding({"valid_from_property": "headline"}, properties=_PROPS)
    with pytest.raises(InvalidPropertyError, match="declared type 'number'"):
        validate_time_binding({"valid_from_property": "severity"}, properties=_PROPS)
    with pytest.raises(InvalidPropertyError, match="not a declared property"):
        validate_time_binding({"valid_to_property": "ends"}, properties=_PROPS)
    with pytest.raises(InvalidPropertyError, match="different properties"):
        validate_time_binding(
            {"valid_from_property": "onset", "valid_to_property": "onset"}, properties=_PROPS
        )
    with pytest.raises(InvalidPropertyError, match="must be an object"):
        validate_time_binding("onset", properties=_PROPS)  # type: ignore[arg-type]


def test_instants_parse_as_utc_and_junk_is_unbounded() -> None:
    assert parse_instant("2026-09-16T14:00:00Z") == datetime(2026, 9, 16, 14, tzinfo=timezone.utc)
    assert parse_instant("2026-09-16T09:00:00-05:00") == datetime(
        2026, 9, 16, 14, tzinfo=timezone.utc
    )
    assert parse_instant("2026-09-16") == datetime(2026, 9, 16, tzinfo=timezone.utc)
    assert parse_instant(date(2026, 9, 16)) == datetime(2026, 9, 16, tzinfo=timezone.utc)
    assert parse_instant(datetime(2026, 9, 16, 1)) == datetime(2026, 9, 16, 1, tzinfo=timezone.utc)
    # Epochs: seconds, milliseconds, as numbers or digit strings; the feed
    # that stamps a quake in milliseconds needs no conversion step.
    assert parse_instant(1789567200) == datetime(2026, 9, 16, 14, tzinfo=timezone.utc)
    assert parse_instant(1789567200000) == datetime(2026, 9, 16, 14, tzinfo=timezone.utc)
    assert parse_instant("1789567200") == datetime(2026, 9, 16, 14, tzinfo=timezone.utc)
    assert parse_instant(1789567200.5) == datetime(
        2026, 9, 16, 14, 0, 0, 500000, tzinfo=timezone.utc
    )
    # Below the floor a number is a year, a yyyymmdd or a count, never a date.
    for junk in ("", "soon", 2026, 20260916, 0, -5, True, None, {"at": "2026"}, float("nan")):
        assert parse_instant(junk) is None


def test_the_window_reads_only_the_bound_sides() -> None:
    binding = TimeBinding(valid_from_property="onset", valid_to_property="expires")
    start, end = valid_window(binding, {"onset": "2026-09-16", "expires": "2026-09-17T00:00Z"})
    assert (start, end) == (
        datetime(2026, 9, 16, tzinfo=timezone.utc),
        datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    assert valid_window(TimeBinding(valid_to_property="expires"), {"onset": "2026-09-16"}) == (
        None,
        None,
    )
    assert time_binding_from_config({}) is None
    assert time_binding_from_config({"valid_from_property": " "}) is None
    assert time_binding_from_config({"valid_to_property": "expires"}) == TimeBinding(
        valid_to_property="expires"
    )
