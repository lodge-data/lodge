"""Authoring-time shape checks for pinned node outputs.

A malformed fixture should be refused when the scenario is saved, not
discovered halfway through a run.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.models.pipelines.schemas import ManagedPipelineDefinitionUpdate

pytestmark = pytest.mark.unit


def _scenario(node_fixtures: Any = None) -> dict[str, Any]:
    scenario: dict[str, Any] = {
        "id": "s1",
        "name": "Scenario",
        "trigger_payload": {},
        "assertions": [
            {
                "id": "a1",
                "label": "propose ran",
                "node_key": "propose_draft",
                "metric": "row_count",
                "operator": "at_least",
                "expected": 1,
            }
        ],
    }
    if node_fixtures is not None:
        scenario["node_fixtures"] = node_fixtures
    return scenario


def _validate(node_fixtures: Any) -> None:
    ManagedPipelineDefinitionUpdate(test_scenarios=[_scenario(node_fixtures)])


def test_a_scenario_without_fixtures_is_still_valid() -> None:
    """Fixtures are optional; existing scenarios keep working."""
    ManagedPipelineDefinitionUpdate(test_scenarios=[_scenario()])


def test_a_well_formed_fixture_is_accepted() -> None:
    _validate({"agent_task": {"rows": [{"campaign_entity_id": "abc"}]}})


def test_an_empty_fixture_row_list_is_accepted_at_authoring_time() -> None:
    """Whether zero rows is wrong depends on the graph, so it is a run-time
    contract decision, not a shape error."""
    _validate({"agent_task": {"rows": []}})


def test_fixtures_must_be_an_object() -> None:
    with pytest.raises(ValueError):
        _validate([{"agent_task": {"rows": []}}])


def test_a_fixture_must_be_an_object() -> None:
    with pytest.raises(ValueError):
        _validate({"agent_task": "rows"})


def test_a_fixture_requires_a_rows_list() -> None:
    with pytest.raises(ValueError):
        _validate({"agent_task": {"role": "x"}})


def test_fixture_rows_must_be_objects() -> None:
    with pytest.raises(ValueError):
        _validate({"agent_task": {"rows": ["not-a-row"]}})


def test_a_blank_node_key_is_rejected() -> None:
    with pytest.raises(ValueError):
        _validate({"   ": {"rows": []}})


def test_too_many_rows_are_rejected() -> None:
    with pytest.raises(ValueError):
        _validate({"agent_task": {"rows": [{"a": 1}] * 501}})


def test_too_many_fixtured_nodes_are_rejected() -> None:
    with pytest.raises(ValueError):
        _validate({f"node_{index}": {"rows": []} for index in range(51)})


def test_a_table_reference_mock_needs_no_inline_rows() -> None:
    """Mocking a step whose real output is a materialized table: the rows come
    from the referenced table, so requiring an inline list would make the case
    unexpressible."""
    _validate({"materialize": {"asset_id": "b6f1c1de-0000-4000-8000-000000000000"}})


def test_a_mock_with_neither_rows_nor_asset_id_is_still_rejected() -> None:
    with pytest.raises(ValueError):
        _validate({"agent_task": {"display_name": "x"}})
