"""The property writeback node: its definition, its settings, and the thin
dispatch around the writer. The writer itself is exercised against the
database in ``tests/integration/test_property_writeback_runtime.py``."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest

import backend.modules.managed_pipelines.property_writeback_runtime as runtime
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.node_roles import (
    PROPERTY_WRITEBACK_ROWS_ROLE,
    consumed_roles,
    emitted_roles,
)
from backend.modules.managed_pipelines.nodes.registry import list_node_definitions
from backend.modules.managed_pipelines.property_writeback_lookup import match_key
from backend.modules.managed_pipelines.typed_io.common import (
    DOWNSTREAM_CONSUMER_KINDS,
    UPSTREAM_PRODUCER_KINDS,
)


def test_the_node_is_registered_as_an_operation_that_reads_and_emits_rows() -> None:
    by_key = {definition.key: definition for definition in list_node_definitions()}
    definition = by_key["ontology:property_writeback"]
    assert definition.node_type == ManagedPipelineNodeType.PROPERTY_WRITEBACK.value
    assert definition.category == "operation"
    assert definition.runtime_handler == "property_writeback"
    assert definition.executable_required_config == {"entity_type", "property_name", "value_field"}
    assert definition.draft_config_schema["properties"]["match_by"]["enum"] == [
        "entity_id",
        "name",
        "property",
    ]
    assert "match_property" in definition.draft_config_schema["properties"]
    assert [port.key for port in definition.input_ports] == ["rows"]
    assert [port.key for port in definition.output_ports] == ["rows"]
    assert "property_writeback" in UPSTREAM_PRODUCER_KINDS
    assert "property_writeback" in DOWNSTREAM_CONSUMER_KINDS
    assert emitted_roles("property_writeback", {}) == (PROPERTY_WRITEBACK_ROWS_ROLE,)
    assert consumed_roles("property_writeback", {}) is None


def test_settings_name_every_missing_key_at_once() -> None:
    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        runtime.settings_from_config({"entity_type": "country"})
    assert "property_name, value_field" in str(excinfo.value)


def test_settings_reject_an_unknown_match_mode() -> None:
    with pytest.raises(ManagedPipelineValidationError):
        runtime.settings_from_config(
            {
                "entity_type": "country",
                "property_name": "score",
                "value_field": "score",
                "match_by": "alias",
            }
        )


def test_the_match_column_defaults_to_the_match_mode() -> None:
    by_name = runtime.settings_from_config(
        {"entity_type": "country", "property_name": "score", "value_field": "s", "match_by": "name"}
    )
    assert by_name.match_field == "name"
    by_id = runtime.settings_from_config(
        {"entity_type": "country", "property_name": "score", "value_field": "s"}
    )
    assert by_id.match_by == "entity_id"
    assert by_id.match_field == "entity_id"

    by_property = runtime.settings_from_config(
        {
            "entity_type": "player_season",
            "property_name": "rating",
            "value_field": "rating",
            "match_by": "property",
            "match_property": "season_stint_id",
        }
    )
    assert by_property.match_field == "season_stint_id"
    assert by_property.match_property == "season_stint_id"


def test_property_match_requires_an_identity_property() -> None:
    with pytest.raises(ManagedPipelineValidationError, match="match_property"):
        runtime.settings_from_config(
            {
                "entity_type": "player_season",
                "property_name": "rating",
                "value_field": "rating",
                "match_by": "property",
            }
        )


@pytest.mark.parametrize(
    "raw,value_type,expected",
    [
        (12, "number", 12),
        (12.5, "number", 12.5),
        (" 74 ", "number", 74.0),
        (" Gold ", "enum", "Gold"),
        (3, "string", 3),
        (True, "boolean", True),
    ],
)
def test_values_coerce_by_the_property_type(raw: Any, value_type: str, expected: Any) -> None:
    assert runtime.coerce_property_value(raw, value_type) == expected


@pytest.mark.parametrize("raw", ["twelve", True, {"n": 1}, [1]])
def test_a_number_property_refuses_non_numbers(raw: Any) -> None:
    with pytest.raises(ValueError):
        runtime.coerce_property_value(raw, "number")


def test_a_new_property_is_a_number_only_when_every_value_reads_as_one() -> None:
    assert runtime.inferred_value_type([1, "2.5", None, ""]) == "number"
    assert runtime.inferred_value_type([1, "high"]) == "string"
    assert runtime.inferred_value_type([True]) == "string"
    assert runtime.inferred_value_type([]) == "string"


def test_a_dotted_field_reads_into_nested_row_objects() -> None:
    row = {"entity_id": "x", "properties": {"risk_score": 12, "a.b": 1}, "a.b": 2}
    assert runtime.cell(row, "properties.risk_score") == 12
    assert runtime.cell(row, "entity_id") == "x"
    assert runtime.cell(row, "a.b") == 2
    assert runtime.cell(row, "properties.missing") is None
    assert runtime.cell(row, "entity_id.deeper") is None
    hydrated = {"properties": '{"risk_score": 12, "nested": {"n": 1}}'}
    assert runtime.cell(hydrated, "properties.risk_score") == 12
    assert runtime.cell(hydrated, "properties.nested.n") == 1
    assert runtime.cell({"properties": "not json"}, "properties.x") is None


def test_match_keys_normalise_ids_and_names() -> None:
    entity_id = uuid.uuid4()
    assert match_key(f" {entity_id} ", "entity_id") == str(entity_id)
    assert match_key("not-a-uuid", "entity_id") is None
    assert match_key(" Illinois ", "name") == "illinois"
    assert match_key(" Season:WI:2025 ", "property") == "Season:WI:2025"
    assert match_key("", "name") is None


class _RecordingSession:
    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        pass


def test_dispatch_marks_the_node_and_publishes_the_written_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [{"name": "Illinois", "score": 12}, {"name": "Nowhere", "score": 1}]
    monkeypatch.setattr(runtime, "upstream_output_rows", lambda *args, **kwargs: rows)
    seen: dict[str, Any] = {}

    def fake_write(session: Any, *, project: Any, settings: Any, rows: Any, producer: Any) -> Any:
        seen["settings"] = settings
        seen["node_key"] = producer.node_key
        seen["inputs"] = producer.inputs
        return runtime.PropertyWritebackResult(
            rows=[
                {**rows[0], runtime.OUTCOME_COLUMN: "written"},
                {**rows[1], runtime.OUTCOME_COLUMN: "unmatched"},
            ],
            written=1,
            unchanged=0,
            unmatched=1,
            ambiguous=0,
            skipped=0,
            not_applied=0,
            row_errors=0,
            entities_touched=1,
            error_samples=[],
        )

    monkeypatch.setattr(runtime, "write_property_values", fake_write)
    session = _RecordingSession()
    run_node = ManagedPipelineRunNode(
        id=uuid.uuid4(),
        tenant_id=None,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="write_score",
        node_type=ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
    )
    definition_node = ExecutionNode(
        node_key="write_score",
        node_type=ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
        config={
            "entity_type": "state",
            "property_name": "risk_score",
            "value_field": "score",
            "match_by": "name",
        },
        dependencies=[{"node_key": "score_rows"}],
        enabled=True,
    )
    runtime.dispatch_property_writeback_node(
        session,  # type: ignore[arg-type]
        project=object(),  # type: ignore[arg-type]
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={},
        ordered_nodes=[definition_node],
        actor_id=None,
        now=datetime.now(timezone.utc),
    )
    assert seen["settings"].property_name == "risk_score"
    assert seen["node_key"] == "write_score"
    # No upstream ontology query: the step read no entities.
    assert seen["inputs"] == []
    assert run_node.status == "succeeded"
    assert run_node.counts["written"] == 1
    assert run_node.counts["unmatched"] == 1
    (asset,) = run_node.output_assets
    assert asset["role"] == PROPERTY_WRITEBACK_ROWS_ROLE
    assert asset["row_count"] == 2
    assert all(item is run_node for item in session.added)


@pytest.mark.parametrize(
    ("stored", "value", "same"),
    [
        (12, 12.0, True),
        (12.5, 12.5, True),
        ("3", "3", True),
        (True, True, True),
        (1, True, False),
        (True, 1, False),
        (0, False, False),
        ("12", 12, False),
        (12, "12", False),
        (None, 0, False),
        ("a", "b", False),
        (3, 4, False),
    ],
)
def test_stored_value_equality_follows_json_types(stored: Any, value: Any, same: bool) -> None:
    assert runtime.stores_same_value({"p": stored}, "p", value) is same


def test_a_missing_property_always_differs() -> None:
    assert runtime.stores_same_value({}, "p", 0) is False
