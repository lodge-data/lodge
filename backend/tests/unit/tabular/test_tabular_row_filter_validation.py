"""row_filter is validated as column: scalar and applied to source rows."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    normalized_row_filter,
    row_filter_key,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    MappingValidationError,
    _validate_row_filter,
)

pytestmark = pytest.mark.unit

_TABLE = SimpleNamespace(
    columns=[{"name": "team_id", "type": "TEXT"}, {"name": "is_offense", "type": "BOOLEAN"}]
)


def test_row_filter_accepts_scalar_column_constraints() -> None:
    assert _validate_row_filter({"row_filter": {"is_offense": True}}, datatable=_TABLE) == {
        "is_offense": True
    }
    assert _validate_row_filter({}, datatable=_TABLE) == {}


@pytest.mark.parametrize(
    "raw",
    [{}, [], {"missing": 1}, {"is_offense": {"eq": True}}, {"": 1}],
)
def test_row_filter_rejects_malformed_values(raw: object) -> None:
    with pytest.raises(MappingValidationError):
        _validate_row_filter({"row_filter": raw}, datatable=_TABLE)


def test_row_matches_compares_every_constraint() -> None:
    validation = MappingValidation(
        entity_type="basketball_team",
        identity_columns=["team_id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        row_filter={"is_offense": True},
    )
    assert validation.row_matches({"team_id": "duke", "is_offense": True})
    assert not validation.row_matches({"team_id": "duke", "is_offense": False})
    assert not validation.row_matches({"team_id": "duke"})


@pytest.mark.parametrize(
    ("left", "right"),
    [(True, "true"), (275, 275.0), (275, "275"), ("275.0", 275), ("Duke", "duke"), (None, None)],
)
def test_row_filter_key_folds_typed_and_text_forms(left: object, right: object) -> None:
    assert row_filter_key(left) == row_filter_key(right)


def test_row_filter_key_keeps_distinct_values_apart() -> None:
    assert row_filter_key(True) != row_filter_key(False)
    assert row_filter_key(275) != row_filter_key(276)
    assert row_filter_key("1") != row_filter_key(True)


def test_normalized_row_filter_makes_sibling_configs_comparable() -> None:
    assert normalized_row_filter({"row_filter": {"is_offense": "true"}}) == normalized_row_filter(
        {"row_filter": {"is_offense": True}}
    )
    assert normalized_row_filter({}) == {}
