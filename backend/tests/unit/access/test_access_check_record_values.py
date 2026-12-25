"""The property values a persona check sends to tell records of one type apart."""

from __future__ import annotations

from backend.modules.permissions.view_as.check_records import (
    _MAX_PROPERTIES,
    _MAX_VALUE_CHARS,
    _short_scalars,
)


def test_only_short_scalar_values_are_sent():
    properties = {
        "subject": "Spring renewal call",
        "attendees": 4,
        "billable": True,
        "notes": "x" * (_MAX_VALUE_CHARS + 1),
        "tags": ["renewal"],
        "address": {"city": "Austin"},
        "missing": None,
    }

    assert _short_scalars(properties, []) == {
        "subject": "Spring renewal call",
        "attendees": 4,
        "billable": True,
    }


def test_the_cap_never_drops_a_field_the_card_chose():
    properties = {f"field_{index}": index for index in range(_MAX_PROPERTIES + 5)}
    properties["channel"] = "Email"

    kept = _short_scalars(properties, ["channel", "absent"])

    assert len(kept) == _MAX_PROPERTIES
    assert next(iter(kept)) == "channel"
