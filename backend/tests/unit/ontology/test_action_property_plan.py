"""How an action's property values are checked and split before anything is written."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.modules.ontology.property_writes.action_writes import plan_with_schema
from backend.modules.ontology.property_writes.schema import WriteSchema
from backend.modules.ontology.property_writes.values import PropertyWriteError

EXECUTED = datetime(2026, 11, 18, 15, 0, tzinfo=timezone.utc)
SCHEMA = WriteSchema(
    entity_type="vendor_case",
    properties={
        "approved": {"name": "approved", "type": "boolean"},
        "score": {"name": "score", "type": "number"},
        "stage": {"name": "stage", "type": "string", "temporal": True},
    },
    temporal={"stage": "string"},
)


def test_flat_values_are_stored_as_the_type_stores_them() -> None:
    plan = plan_with_schema(
        SCHEMA, {"approved": "true", "score": "4.5", "free": "x"}, effective_at=EXECUTED
    )

    assert plan.flat == {"approved": True, "score": 4.5, "free": "x"}
    assert plan.dated == {}


def test_a_value_the_type_cannot_hold_is_refused() -> None:
    with pytest.raises(PropertyWriteError, match=r"'approved'.*\"Yes\".*boolean"):
        plan_with_schema(SCHEMA, {"approved": "Yes"}, effective_at=EXECUTED)


def test_a_time_varying_value_holds_from_execution_unless_the_effect_dates_it() -> None:
    plain = plan_with_schema(SCHEMA, {"stage": "Review"}, effective_at=EXECUTED)
    dated = plan_with_schema(
        SCHEMA,
        {"stage": {"value": "Review", "valid_from": "2026-03-02"}},
        effective_at=EXECUTED,
    )

    assert plain.flat == {} and plain.dated["stage"].valid_from == EXECUTED
    assert dated.dated["stage"].valid_from == datetime(2026, 3, 2, tzinfo=timezone.utc)
    assert dated.dated["stage"].value == "Review"


def test_a_dated_binding_for_a_single_valued_property_is_refused() -> None:
    with pytest.raises(PropertyWriteError, match="'approved'.*not time-varying"):
        plan_with_schema(
            SCHEMA,
            {"approved": {"value": True, "valid_from": "2026-03-02"}},
            effective_at=EXECUTED,
        )


def test_an_unreadable_valid_from_is_refused() -> None:
    with pytest.raises(PropertyWriteError, match="stage.valid_from"):
        plan_with_schema(
            SCHEMA,
            {"stage": {"value": "Review", "valid_from": "someday"}},
            effective_at=EXECUTED,
        )


def test_null_never_blanks_a_value_the_history_holds() -> None:
    cleared = plan_with_schema(SCHEMA, {"stage": None}, effective_at=EXECUTED)
    assert cleared.flat == {"stage": None} and cleared.history_clears == {"stage"}

    with pytest.raises(PropertyWriteError, match="'stage'.*dated history"):
        plan_with_schema(
            SCHEMA, {"stage": None}, effective_at=EXECUTED, shadowed=frozenset({"stage"})
        )


DATED = {"value": {"parameter": "stage"}, "valid_from": {"run": "executed_at"}}


@pytest.mark.parametrize(
    "effect",
    [
        {"kind": "update_target_properties", "properties": {"stage": DATED}},
        {"kind": "create_entity", "entity_type": "vendor_case", "properties": {"stage": DATED}},
        {"kind": "update_entity", "entity_ref": "target", "properties": {"stage": DATED}},
    ],
)
def test_entity_property_maps_accept_a_dated_binding(effect: dict) -> None:
    from backend.modules.ontology.operations.effect_shapes import validate_effect_shape

    validate_effect_shape({"version": 1, "effects": [effect]})


@pytest.mark.parametrize(
    "effect",
    [
        {
            "kind": "create_relationship",
            "relationship_type": "case_part",
            "from_ref": "target",
            "to_ref": "param:part_id",
            "properties": {"stage": DATED},
        },
        {
            "kind": "create_entity",
            "entity_type": "vendor_case",
            "canonical_name": DATED,
            "properties": {},
        },
    ],
)
def test_a_dated_binding_is_refused_where_nothing_honors_the_date(effect: dict) -> None:
    from backend.modules.ontology.operations.effect_shapes import validate_effect_shape
    from backend.modules.ontology.operations.errors import OperationValidationError

    with pytest.raises(OperationValidationError):
        validate_effect_shape({"version": 1, "effects": [effect]})
