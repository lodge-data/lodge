"""Regression coverage for temporal ontology modeling guidance."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def test_ontology_capability_forbids_period_only_entities() -> None:
    capability_path = (
        Path(__file__).parents[3]
        / "core"
        / "agent"
        / "workspace_capabilities"
        / "definitions"
        / "ontology.py"
    )
    guidance = " ".join(
        capability_path.read_text(encoding="utf-8").lower().replace('"', " ").split()
    )

    assert "never create a period-only entity type" in guidance
    assert "do not create an entity type whose identity is only a time period" in guidance
    assert "aggregation='time_series'" in guidance
    assert "valid_from_column/valid_to_column" in guidance
    assert "operator explicitly requests" in guidance


def test_control_schema_repeats_temporal_invariant_in_tool_description() -> None:
    agent_path = Path(__file__).parents[3] / "core" / "agent"
    schema_path = agent_path / "ontology_workspace" / "control_schema.py"
    schema_source = " ".join(
        schema_path.read_text(encoding="utf-8").lower().replace('"', " ").split()
    )

    assert "modeling invariant" in schema_source
    assert "never create an entity type whose identity is" in schema_source
    assert "do not create a period entity to hold that history" in schema_source
