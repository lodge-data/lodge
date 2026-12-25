"""Agent guidance describes where graph writes belong and how validation behaves."""

from __future__ import annotations

import pytest

from backend.core.agent.ontology_workspace.control_schema import (
    CONTROL_ONTOLOGY_WORKSPACE_SCHEMA,
)
from backend.models.knowledge.ontology_operations import OPERATION_ADAPTERS

pytestmark = pytest.mark.unit


def _property(name: str) -> dict:
    return CONTROL_ONTOLOGY_WORKSPACE_SCHEMA["parameters"]["properties"][name]


def test_execution_adapter_is_constrained_to_real_values() -> None:
    """The DB enforces this set; the tool schema should too, so the model cannot
    emit an adapter that is guaranteed to be rejected."""
    assert _property("execution_adapter")["enum"] == list(OPERATION_ADAPTERS)
    assert "update_target_properties" not in OPERATION_ADAPTERS


def test_execution_adapter_guidance_rules_out_the_effect_kind_mistake() -> None:
    """Reaching for an effect kind as an adapter is the mistake that produced a
    silently-no-op enrichment operation: the adapter slot was blamed for an
    empty applied[] that it cannot cause."""
    description = _property("execution_adapter")["description"]

    # The adapter is the external channel only, and does not write the graph.
    assert "never write entity" in description
    # Graph-only operations keep noop rather than hunting for another adapter.
    assert "noop" in description
    # Name the specific confusion.
    assert "update_target_properties" in description
    assert "effect kinds" in description.lower()


def test_effect_schema_guidance_states_the_shape_and_the_failure_mode() -> None:
    description = _property("effect_schema")["description"]

    # The required shape. Anything else yields applied == [].
    assert "'effects'" in description
    assert "ARRAY" in description
    assert "rejected" in description
    # parameter_schema declaring a property does not write it.
    assert "parameter_schema" in description
    # The common case is named, with the effect kind that serves it.
    assert "update_target_properties" in description
