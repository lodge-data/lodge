"""Declared property types on entity writes: what is normalized and what is refused."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.modules.ontology.entity_types.validation import (
    InvalidPropertyError,
    validate_properties,
)
from backend.modules.ontology.property_writes.schema import WriteSchema
from backend.modules.ontology.property_writes.values import (
    PropertyWriteError,
    coerce_property_value,
)
from backend.modules.ontology.property_writes.write_plan import (
    WriteContext,
    prepare_property_write,
    same_value,
)


def _coerce(definition: dict[str, Any], value: Any) -> Any:
    return coerce_property_value("field", definition, value, entity_type="thing")


@pytest.mark.parametrize(
    ("definition", "value", "expected"),
    [
        ({"type": "string"}, "Madison", "Madison"),
        ({"type": "string"}, 42, "42"),
        ({"type": "number"}, 7, 7),
        ({"type": "string"}, 10**400, str(10**400)),
        ({"type": "number", "integer": True}, "9007199254740993.0", 9007199254740993),
        ({"type": "number"}, 2.5, 2.5),
        ({"type": "number"}, " 12 ", 12),
        ({"type": "number"}, "-3.25", -3.25),
        ({"type": "number"}, "1e3", 1000.0),
        ({"type": "number", "integer": True}, "12", 12),
        ({"type": "number", "integer": True}, 12.0, 12),
        ({"type": "boolean"}, True, True),
        ({"type": "boolean"}, "TRUE", True),
        ({"type": "boolean"}, " false ", False),
        ({"type": "date"}, "2024-03-15", "2024-03-15"),
        ({"type": "date"}, "2024", "2024"),
        ({"type": "date"}, "2024-03", "2024-03"),
        ({"type": "date"}, "2024-03-15T09:30:00Z", "2024-03-15T09:30:00+00:00"),
        ({"type": "url"}, "https://example.com/a?b=1", "https://example.com/a?b=1"),
        ({"type": "url"}, "http://example.com", "http://example.com"),
        ({"type": "enum", "enum_values": ["open", "closed"]}, "open", "open"),
        ({"type": "geometry"}, "POINT (-89.4 43.07)", "POINT (-89.4 43.07)"),
        (
            {"type": "geometry"},
            {"type": "Point", "coordinates": [-89.4, 43.07]},
            "POINT (-89.4 43.07)",
        ),
        ({"type": "number"}, None, None),
    ],
)
def test_unambiguous_values_are_normalized(
    definition: dict[str, Any], value: Any, expected: Any
) -> None:
    assert _coerce(definition, value) == expected


@pytest.mark.parametrize(
    ("definition", "value"),
    [
        ({"type": "string"}, True),
        ({"type": "string"}, {"a": 1}),
        ({"type": "number"}, "12 kg"),
        ({"type": "number"}, "1,200"),
        ({"type": "number"}, True),
        ({"type": "number"}, "nan"),
        ({"type": "number"}, float("inf")),
        ({"type": "number", "integer": True}, 12.5),
        ({"type": "number", "integer": True}, "12.5"),
        ({"type": "number", "integer": True}, "9007199254740993.1"),
        ({"type": "number"}, "1.1e400"),
        ({"type": "number"}, 10**400),
        ({"type": "number", "integer": True}, "1e1000000000"),
        ({"type": "boolean"}, "yes"),
        ({"type": "boolean"}, 1),
        ({"type": "date"}, "01/02/2020"),
        ({"type": "date"}, "2024-13-01"),
        ({"type": "date"}, "next week"),
        ({"type": "date"}, 2024),
        ({"type": "url"}, "example.com"),
        ({"type": "url"}, "ftp://example.com/file"),
        ({"type": "url"}, "javascript:alert(1)"),
        ({"type": "enum", "enum_values": ["open", "closed"]}, "Open"),
        ({"type": "geometry"}, "POINT (1"),
        ({"type": "geometry"}, 42),
    ],
)
def test_ambiguous_or_invalid_values_are_refused(definition: dict[str, Any], value: Any) -> None:
    with pytest.raises(PropertyWriteError) as refused:
        _coerce(definition, value)
    message = str(refused.value)
    assert "'field'" in message and "'thing'" in message
    assert repr(definition["type"]) in message
    assert "Send a value such as" in message


_ROUTE = {
    "stops": ["Phoenix", "El Paso"],
    "geometry": {"type": "LineString", "coordinates": [[-111.6, 35.2], [-106.4, 31.8]]},
}


@pytest.mark.parametrize(
    "value",
    [_ROUTE, [1, "two", None], "plain text", '{"stays": "a string"}', 42, 2.5, True, {}],
)
def test_a_json_property_stores_any_json_value_as_given(value: Any) -> None:
    assert _coerce({"type": "json"}, value) == value


@pytest.mark.parametrize("value", [float("nan"), {"distance": float("inf")}, {1, 2}, object()])
def test_a_json_property_refuses_what_jsonb_cannot_hold(value: Any) -> None:
    with pytest.raises(PropertyWriteError, match="declared 'json'"):
        _coerce({"type": "json"}, value)


def test_a_json_property_refuses_nesting_too_deep_to_serialize() -> None:
    nested: Any = []
    for _ in range(100_000):
        nested = [nested]
    with pytest.raises(PropertyWriteError, match="declared 'json'"):
        _coerce({"type": "json"}, nested)


def test_a_string_property_still_refuses_an_object() -> None:
    with pytest.raises(PropertyWriteError, match="declared 'string'"):
        _coerce({"type": "string"}, _ROUTE)


def test_a_refused_large_value_is_quoted_only_in_part() -> None:
    route = {"coordinates": [[float(i), float("nan")] for i in range(5000)]}
    with pytest.raises(PropertyWriteError) as refusal:
        _coerce({"type": "json"}, route)
    message = str(refusal.value)
    assert "declared 'json'" in message
    assert len(message) < 1000
    assert "characters)" in message


def test_equal_structured_values_are_the_same_value() -> None:
    route = {"stops": ["Phoenix", "El Paso"], "eta_hours": 18}
    assert same_value(route, dict(route))
    assert not same_value(route, {**route, "eta_hours": 19})
    assert not same_value(1, True)


def test_enum_refusal_lists_the_allowed_values() -> None:
    with pytest.raises(PropertyWriteError, match='one of "open", "closed"'):
        _coerce({"type": "enum", "enum_values": ["open", "closed"]}, "pending")


def test_integer_refusal_says_whole_numbers() -> None:
    with pytest.raises(PropertyWriteError, match="whole numbers only"):
        _coerce({"type": "number", "integer": True}, 2.5)


def test_integer_flag_is_validated_on_the_type() -> None:
    validate_properties([{"name": "count", "type": "number", "integer": True}])
    with pytest.raises(InvalidPropertyError, match="only a 'number' property"):
        validate_properties([{"name": "count", "type": "string", "integer": True}])
    with pytest.raises(InvalidPropertyError, match="'integer' must be true or false"):
        validate_properties([{"name": "count", "type": "number", "integer": "yes"}])


SCHEMA = WriteSchema(
    entity_type="person",
    properties={
        "age": {"name": "age", "type": "number", "integer": True},
        "location": {"name": "location", "type": "string", "temporal": True},
        "headcount": {"name": "headcount", "type": "number", "temporal": True},
    },
    temporal={"location": "string", "headcount": "number"},
)
CONTEXT = WriteContext(entity_type="person", project_id=uuid.uuid4())


def test_the_plan_coerces_flat_and_dated_values() -> None:
    plan = prepare_property_write(
        {"age": "41", "headcount": [{"value": "12", "valid_from": "2020-01-01"}]},
        SCHEMA,
        context=CONTEXT,
    )
    assert plan.flat == {"age": 41}
    assert plan.dated["headcount"][0].value == 12


def test_an_undeclared_property_is_refused_on_every_type() -> None:
    timeless = WriteSchema(entity_type="person", properties={"age": SCHEMA.properties["age"]})
    for schema in (SCHEMA, timeless):
        with pytest.raises(PropertyWriteError) as refused:
            prepare_property_write({"nickname": "Ace"}, schema, context=CONTEXT)
        message = str(refused.value)
        assert "'nickname' is not declared on entity type 'person'" in message
        assert "update_entity_type" in message and "'temporal'" in message


def test_a_dated_value_is_type_checked_on_value() -> None:
    with pytest.raises(PropertyWriteError, match="'headcount'.*declared 'number'"):
        prepare_property_write(
            {"headcount": {"value": "a dozen", "valid_from": "2020-01-01"}},
            SCHEMA,
            context=CONTEXT,
        )


def test_an_unregistered_type_is_not_checked() -> None:
    plan = prepare_property_write({"anything": {"x": 1}}, None, context=CONTEXT)
    assert plan.flat == {"anything": {"x": 1}}


def _editing(current: dict[str, Any], *corrects: str) -> WriteContext:
    return WriteContext(
        entity_type="person",
        project_id=CONTEXT.project_id,
        entity_id=uuid.uuid4(),
        current=current,
        corrects=frozenset(corrects),
    )


def test_replacing_a_different_value_must_say_correction_or_change() -> None:
    with pytest.raises(PropertyWriteError) as refused:
        prepare_property_write({"age": 42}, SCHEMA, context=_editing({"age": 41}))
    message = str(refused.value)
    assert "'age'" in message and "'42'" in message
    # The replaced value is not echoed: the caller may not be cleared to read it.
    assert "41" not in message
    assert "'corrects'" in message and "record_entity_property_change" in message
    assert "changed_on" in message


def test_the_in_app_agent_is_told_its_own_two_ways_on() -> None:
    context = WriteContext(
        entity_type="person",
        project_id=CONTEXT.project_id,
        entity_id=uuid.uuid4(),
        agent_observation_tool="time_series_observations",
        current={"age": 41},
    )
    with pytest.raises(PropertyWriteError) as refused:
        prepare_property_write({"age": 42}, SCHEMA, context=context)
    message = str(refused.value)
    assert "'correction': true" in message and "time_series_observations" in message


def test_a_named_correction_replaces_the_value() -> None:
    plan = prepare_property_write({"age": 42}, SCHEMA, context=_editing({"age": 41}, "age"))
    assert plan.flat == {"age": 42}


def test_writing_what_is_already_there_or_filling_a_blank_is_not_a_replacement() -> None:
    for current in ({}, {"age": None}, {"age": ""}, {"age": 42}):
        plan = prepare_property_write({"age": "42"}, SCHEMA, context=_editing(current))
        assert plan.flat == {"age": 42}


def test_case_and_spacing_are_the_same_value_retyped() -> None:
    schema = WriteSchema(entity_type="person", properties={"title": {"type": "string"}})
    plan = prepare_property_write(
        {"title": "  head coach "}, schema, context=_editing({"title": "Head Coach"})
    )
    assert list(plan.flat) == ["title"]


def test_a_clear_and_a_create_are_never_replacements() -> None:
    assert prepare_property_write({"age": None}, SCHEMA, context=_editing({"age": 41})).flat == {
        "age": None
    }
    assert prepare_property_write({"age": 42}, SCHEMA, context=CONTEXT).flat == {"age": 42}


def test_a_name_the_record_already_holds_is_not_new() -> None:
    timeless = WriteSchema(entity_type="person", properties={})
    held = _editing({"nickname": "Ace", "_tabular": {"row": 1}})
    assert prepare_property_write({"nickname": "ace"}, timeless, context=held).flat == {
        "nickname": "ace"
    }
    with pytest.raises(PropertyWriteError, match="would replace it"):
        prepare_property_write({"nickname": "Bo"}, timeless, context=held)
    with pytest.raises(PropertyWriteError, match="'_tabular' is not declared"):
        prepare_property_write({"_tabular": {}}, timeless, context=held)


def test_a_mapped_name_is_declared_by_its_mapping() -> None:
    schema = WriteSchema(
        entity_type="recruit", properties={}, mapped={"score": "number", "blob": "json"}
    )
    plan = prepare_property_write({"score": "12", "blob": {"a": 1}}, schema, context=CONTEXT)
    assert plan.flat == {"score": 12, "blob": {"a": 1}}
    with pytest.raises(PropertyWriteError, match="'score'.*declared 'number'"):
        prepare_property_write({"score": "a dozen"}, schema, context=CONTEXT)
