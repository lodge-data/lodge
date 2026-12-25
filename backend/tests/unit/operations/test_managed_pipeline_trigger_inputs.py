from __future__ import annotations

import pytest

from backend.models.pipelines import ManagedPipelineTrigger
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.external_triggers import MAX_EXTERNAL_EVENT_BYTES
from backend.modules.managed_pipelines.trigger_events import validate_trigger_inputs

SCHEMA = {
    "type": "object",
    "properties": {
        "video_id": {"type": "string", "format": "uuid"},
        "espn_event_id": {"type": "string"},
        "league": {"type": "string", "enum": ["mens", "womens"]},
        "period_count": {"type": "integer"},
    },
    "required": ["video_id", "espn_event_id", "league"],
}
VALID = {
    "video_id": "a0000137-0000-4000-9000-000000000137",
    "espn_event_id": "401638580",
    "league": "mens",
}


def _trigger(schema: dict | None) -> ManagedPipelineTrigger:
    config = {"payload_schema": schema} if schema is not None else {}
    return ManagedPipelineTrigger(trigger_key="game", trigger_type="webhook", config=config)


def _problem(payload: dict, schema: dict | None = SCHEMA) -> str:
    with pytest.raises(ManagedPipelineValidationError) as exc:
        validate_trigger_inputs(_trigger(schema), payload)
    return str(exc.value)


def test_valid_inputs_pass() -> None:
    validate_trigger_inputs(_trigger(SCHEMA), {**VALID, "period_count": 2})


def test_every_missing_required_field_is_named() -> None:
    message = _problem({"video_id": VALID["video_id"]})

    assert "missing required field 'espn_event_id', 'league'" in message


def test_undeclared_field_is_refused_by_name() -> None:
    message = _problem({**VALID, "home_team": "Duke"})

    assert "unknown field 'home_team'" in message


def test_wrong_type_and_enum_name_their_fields() -> None:
    message = _problem({**VALID, "league": "coed", "period_count": "two"})

    assert "field 'league'" in message
    assert "field 'period_count'" in message


def test_schema_that_allows_extra_fields_accepts_them() -> None:
    validate_trigger_inputs(
        _trigger({**SCHEMA, "additionalProperties": True}),
        {**VALID, "home_team": "Duke"},
    )


def test_schema_that_forbids_extra_fields_reports_each_once() -> None:
    message = _problem(
        {**VALID, "home_team": "Duke"},
        {**SCHEMA, "additionalProperties": False},
    )

    assert message.count("home_team") == 1


def test_extra_fields_still_meet_an_additional_properties_schema() -> None:
    message = _problem(
        {**VALID, "attempts": "three"},
        {**SCHEMA, "additionalProperties": {"type": "integer"}},
    )

    assert "'three' is not of type 'integer'" in message


def test_titled_fields_are_named_by_title_and_key() -> None:
    schema = {
        **SCHEMA,
        "properties": {
            **SCHEMA["properties"],
            "period_count": {"type": "integer", "title": "Periods", "minimum": 1},
            "espn_event_id": {"type": "string", "title": "ESPN event id"},
        },
    }

    message = _problem({"video_id": VALID["video_id"], "league": "mens", "period_count": 0}, schema)

    assert "missing required field ESPN event id ('espn_event_id')" in message
    assert "field Periods ('period_count'): 0 is less than the minimum of 1" in message


def test_trigger_without_schema_takes_no_inputs() -> None:
    assert "does not declare its inputs" in _problem(VALID, schema=None)


def test_oversized_inputs_are_refused() -> None:
    schema = {"type": "object", "properties": {"notes": {"type": "string"}}}

    message = _problem({"notes": "x" * MAX_EXTERNAL_EVENT_BYTES}, schema)

    assert "too large" in message
