from __future__ import annotations

import pytest

from backend.modules.ontology.tabular_mapping.materialization.row_values import (
    mapped_property_value as _mapped_property_value,
)


def test_json_mapping_decodes_table_text_into_complete_property_value() -> None:
    value = _mapped_property_value(
        '{"geometry":{"type":"LineString","coordinates":[[-111.6,35.2],[-97.7,30.2]]}}',
        {"property": "planned_route", "type": "json"},
    )

    assert value == {
        "geometry": {
            "type": "LineString",
            "coordinates": [[-111.6, 35.2], [-97.7, 30.2]],
        }
    }


def test_json_mapping_rejects_invalid_source_text() -> None:
    with pytest.raises(ValueError, match="planned_route.*invalid JSON"):
        _mapped_property_value(
            "not-json",
            {"property": "planned_route", "type": "json"},
        )


def test_non_json_mapping_preserves_plain_text() -> None:
    assert (
        _mapped_property_value(
            '{"looks":"structured"}',
            {"property": "note", "type": "string"},
        )
        == '{"looks":"structured"}'
    )


@pytest.mark.parametrize("raw", [None, ""])
@pytest.mark.parametrize("property_type", ["string", "json", "number", "boolean"])
def test_empty_source_values_explicitly_clear_mapped_properties(raw, property_type) -> None:
    assert _mapped_property_value(raw, {"property": "value", "type": property_type}) is None


@pytest.mark.parametrize("raw", [False, 0, [], {}])
def test_false_and_empty_structures_remain_source_values(raw) -> None:
    assert _mapped_property_value(raw, {"property": "value", "type": "json"}) == raw
