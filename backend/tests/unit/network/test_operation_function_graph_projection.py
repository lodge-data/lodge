from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.function_graph_snapshot import (
    validate_graph_snapshot_config,
)


def _seed_projected_graph(session: Session, project: Project):
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="decision_study",
            display_name="Decision study",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "draft",
                "states": [{"name": "draft", "display_name": "Draft"}],
            },
        )
    )
    study = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="decision_study",
        canonical_name="Vehicle trade",
        properties={"internal_note": "not an evaluator input"},
    )
    parameter = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="engineering_parameter",
        canonical_name="Wheel radius",
        properties={
            "value": 0.1625,
            "unit": "m",
            "source_url": "https://example.test/wheel",
        },
    )
    session.add_all([study, parameter])
    session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=study.id,
        to_entity_id=parameter.id,
        relationship_type="depends_on",
        review_status="manual_asserted",
        properties={"role": "mobility_input", "internal_note": "omit"},
    )
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Evaluate projected trade",
        source_code='def main(context):\n    return {"outputs": []}\n',
    )
    session.add_all([relationship, function])
    session.flush()
    return study, parameter, relationship, function


@pytest.mark.parametrize("root_fields", [None, {"*": ["internal_note"]}, {"*": []}])
def test_function_graph_snapshot_projects_properties_without_losing_topology(
    db_session: Session, project: Project, admin_user, monkeypatch, root_fields
) -> None:
    study, _parameter, relationship, function = _seed_projected_graph(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="evaluate_projected_vehicle_trade",
        display_name="Evaluate projected vehicle trade",
        target_entity_type="decision_study",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={
            "function_id": str(function.id),
            "graph_snapshot": {
                "relationship_types": ["depends_on"],
                "max_hops": 2,
                **({"root_entity_property_fields": root_fields} if root_fields is not None else {}),
                "entity_property_fields": {
                    "*": [],
                    "engineering_parameter": ["value"],
                },
                "relationship_property_fields": {"*": []},
            },
        },
        actor_id=admin_user.id,
    )
    captured = {}

    def evaluate(_session, *, inputs, **_kwargs):
        captured["snapshot"] = inputs[1]
        captured["target"] = inputs[0]
        return {"outputs": []}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        evaluate,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=study,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )

    snapshot = captured["snapshot"]
    entities = {row["entity_type"]: row for row in snapshot["entities"]}
    assert entities["decision_study"]["properties"] == (
        {"internal_note": "not an evaluator input"}
        if root_fields == {"*": ["internal_note"]}
        else {}
    )
    assert entities["engineering_parameter"]["properties"] == {"value": 0.1625}
    assert snapshot["relationships"][0]["id"] == str(relationship.id)
    assert snapshot["relationships"][0]["properties"] == {}
    assert snapshot["traversal"]["entity_property_fields"] == {
        "*": [],
        "engineering_parameter": ["value"],
    }
    assert snapshot["traversal"]["relationship_property_fields"] == {"*": []}
    assert snapshot["traversal"].get("root_entity_property_fields") == root_fields
    assert captured["target"]["properties"] == entities["decision_study"]["properties"]


def test_function_graph_snapshot_property_projection_config_is_bounded() -> None:
    invalid = [
        {"entity_property_fields": []},
        {"root_entity_property_fields": []},
        {"root_entity_property_fields": {"*": ["value", "value"]}},
        {"entity_property_fields": {"engineering_parameter": ["value", "value"]}},
        {"relationship_property_fields": {"depends_on": [""]}},
        {"entity_property_fields": {str(index): [] for index in range(129)}},
    ]
    for config in invalid:
        try:
            validate_graph_snapshot_config(config)
        except OperationValidationError as exc:
            assert "property" in str(exc) or "type selectors" in str(exc)
        else:
            raise AssertionError(f"invalid property projection was accepted: {config!r}")
