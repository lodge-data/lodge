"""time_series_properties[].shadow is validated against the reduction set."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.validation.fields import (
    _validate_time_series_properties,
)

pytestmark = pytest.mark.unit

_TABLE = SimpleNamespace(
    columns=[
        {"name": "player_id", "type": "BIGINT"},
        {"name": "game_date", "type": "DATE"},
        {"name": "pts", "type": "BIGINT"},
        {"name": "note", "type": "TEXT"},
    ]
)


def _validate(entry: dict) -> list[dict]:
    return _validate_time_series_properties(
        {"aggregation": "time_series", "time_series_properties": [entry]},
        datatable=_TABLE,
        aggregation="time_series",
        identity_columns=["player_id"],
        property_mappings=[],
        name_column=None,
    )


def test_shadow_defaults_to_latest_and_accepts_reductions() -> None:
    base = {
        "property": "pts",
        "timestamp_column": "game_date",
        "value_column": "pts",
        "value_type": "number",
    }
    assert _validate(base)[0]["shadow"] == "latest"
    assert _validate({**base, "shadow": "mean"})[0]["shadow"] == "mean"


def test_numeric_shadow_requires_number_and_unknown_shadow_is_rejected() -> None:
    text_prop = {
        "property": "note",
        "timestamp_column": "game_date",
        "value_column": "note",
        "value_type": "string",
    }
    with pytest.raises(MappingValidationError, match="needs value_type 'number'"):
        _validate({**text_prop, "shadow": "mean"})
    with pytest.raises(MappingValidationError, match="shadow 'median' not in"):
        _validate({**text_prop, "value_column": "pts", "value_type": "number", "shadow": "median"})


def test_only_a_datetime_series_may_read_its_own_timestamp_column() -> None:
    """``observed_at`` on hourly readings is the latest stamp of the group, and
    a datetime series over its own timestamp column is the one way to say so."""
    (spec,) = _validate(
        {
            "property": "observed_at",
            "timestamp_column": "game_date",
            "value_column": "game_date",
            "value_type": "datetime",
        }
    )
    assert spec["shadow"] == "latest"
    with pytest.raises(MappingValidationError, match="unless value_type is 'datetime'"):
        _validate(
            {
                "property": "played_on",
                "timestamp_column": "game_date",
                "value_column": "game_date",
                "value_type": "string",
            }
        )
