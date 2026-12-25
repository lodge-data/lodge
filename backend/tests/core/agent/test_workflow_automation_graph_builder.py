from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.core.agent.workflow_automation.graph_builder import workflow_nodes
from backend.core.agent.workflow_automation.tool_schema_agent_nodes import (
    _agent_nodes_schema,
)
from backend.core.agent.workflow_automation.tool_schema_functions import (
    _functions_schema,
)


def _generated_record(name: str) -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), name=name, status="draft")


def test_agent_referenced_by_operation_remains_upstream_without_dependency_cycle() -> None:
    operations = {
        "validate_results": _generated_record("Validate results"),
    }
    operation_specs = [
        {
            "key": "validate_results",
            "dependencies": ["research_records"],
        }
    ]
    agent_tasks = {
        "research_records": _generated_record("Research records"),
        "materialize_ontology": _generated_record("Materialize ontology"),
    }
    agent_specs = [
        {
            "key": "research_records",
            "name": "Research records",
        },
        {
            "key": "materialize_ontology",
            "name": "Materialize ontology",
            "dependencies": ["validate_results"],
        },
    ]

    nodes = workflow_nodes(
        {},
        operations,
        operation_specs,
        agent_tasks,
        agent_specs,
    )
    nodes_by_key = {node.node_key: node for node in nodes}

    assert nodes_by_key["agent-research_records"].dependencies == []
    assert [
        dependency.node_key
        for dependency in nodes_by_key["validate_results"].dependencies
    ] == ["agent-research_records"]
    assert [
        dependency.node_key
        for dependency in nodes_by_key["agent-materialize_ontology"].dependencies
    ] == ["validate_results"]


def test_explicit_empty_dependencies_define_a_root_node() -> None:
    operations = {
        "first": _generated_record("First"),
        "independent": _generated_record("Independent"),
    }
    operation_specs = [
        {"key": "first"},
        {"key": "independent", "dependencies": []},
    ]

    nodes = workflow_nodes({}, operations, operation_specs)
    nodes_by_key = {node.node_key: node for node in nodes}

    assert nodes_by_key["first"].dependencies == []
    assert nodes_by_key["independent"].dependencies == []


def test_static_input_asset_contract_requires_asset_id_for_operations_and_agents() -> None:
    operation_asset_schema = _functions_schema()["items"]["properties"]["input_assets"][
        "items"
    ]
    agent_asset_schema = _agent_nodes_schema()["items"]["properties"]["input_assets"][
        "items"
    ]

    assert operation_asset_schema["required"] == ["asset_kind", "asset_id"]
    assert agent_asset_schema["required"] == ["asset_kind", "asset_id"]
    assert "id" not in operation_asset_schema["properties"]
    assert "id" not in agent_asset_schema["properties"]
