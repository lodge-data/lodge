"""Generation-payload coverage for the ontology_nodes section.

The chat agent emits governed ontology operation chains
(ontology_query -> operation_propose -> operation_execute -> operation_report,
plus geocode/web_enrich enrichment) through generate_workflow's
``ontology_nodes`` payload section. These tests cover normalization,
validation, graph wiring (dependencies + upstream_node_key), and the
raw-``nodes`` rejection guidance.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.agent.workflow_automation.generation_validation import (
    normalize_generation_payload,
)
from backend.core.agent.workflow_automation.graph_builder import workflow_nodes
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.modules.ontology.operations import create_operation_type
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = pytest.mark.integration


def _automation_definition_body(project: Project) -> ManagedPipelineDefinitionCreate:
    return ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name="Blank",
        workspace_kind="workflow_automation",
    )


def _seed_operation_type(
    session: Session,
    project: Project,
) -> OntologyOperationTypeDefinition:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "review_sent", "display_name": "Review Sent"},
                ],
            },
        )
    )
    session.commit()
    operation_type = create_operation_type(
        session,
        project=project,
        name="send_review",
        display_name="Send review",
        target_entity_type="church",
        allowed_source_states=["new"],
        resulting_state="review_sent",
        approval_policy={"requires_approval": True, "required_role": "editor"},
    )
    session.commit()
    return operation_type


def _make_workflow_tool(session_factory, db_session, project, admin_user):
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )
    return definition, tool


def _generate(tool, payload: dict) -> dict:
    return run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {"action": "generate_workflow", **payload},
        },
    )


def _control(tool, payload: dict) -> dict:
    return run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": payload,
        },
    )


def test_normalize_generation_payload_normalizes_ontology_shorthand() -> None:
    normalized = normalize_generation_payload(
        {
            "ontology_nodes": [
                {
                    "type": "ontology_query",
                    "name": "Find churches",
                    "settings": {"entity_types": ["church"]},
                },
                {
                    "node_key": "propose-outreach",
                    "node_type": "operation_propose",
                    "config": {"operation_type_id": "ignored-here"},
                    "dependencies": ["Find-churches"],
                },
            ]
        }
    )

    first, second = normalized["ontology_nodes"]
    assert first["node_type"] == "ontology_query"
    assert first["node_key"] == "Find-churches"
    assert first["display_name"] == "Find churches"
    assert first["config"] == {"entity_types": ["church"]}
    assert second["node_key"] == "propose-outreach"
    assert second["dependencies"] == ["Find-churches"]










def test_dependencies_may_reference_existing_definition_nodes() -> None:
    """Incremental edits hang new nodes off steps already on the canvas."""
    from backend.core.agent.workflow_automation.generation_validation import (
        validate_generation_identity,
    )

    payload = {
        "ontology_nodes": [
            {
                "node_key": "propose_send",
                "node_type": "operation_propose",
                "config": {"operation_type_id": "5f0a1a3c-0000-4000-8000-000000000001"},
                "dependencies": ["agent_task"],
            }
        ]
    }
    validate_generation_identity(
        payload, [], existing_node_keys={"run_query", "agent_task"}
    )

    with pytest.raises(ValueError, match="references unknown node"):
        validate_generation_identity(payload, [], existing_node_keys={"run_query"})


def test_ontology_nodes_do_not_infer_order_from_list_position() -> None:
    """Ontology/action node order must be carried by dependencies, not array order."""

    payload_a = {
        "ontology_nodes": [
            {
                "node_key": "propose_send",
                "node_type": "operation_propose",
                "config": {"operation_type_id": "5f0a1a3c-0000-4000-8000-000000000001"},
            },
            {"node_key": "run_query", "node_type": "ontology_query", "config": {}},
        ]
    }
    nodes_a = workflow_nodes(
        payload_a, {}, [], existing_node_keys={"run_query", "agent_task"}
    )
    by_key_a = {node.node_key: node for node in nodes_a}
    assert by_key_a["propose_send"].dependencies == []
    assert by_key_a["run_query"].dependencies == []

    payload_b = {
        "ontology_nodes": [
            {"node_key": "q1", "node_type": "ontology_query", "config": {}},
            {
                "node_key": "p1",
                "node_type": "operation_propose",
                "config": {"operation_type_id": "5f0a1a3c-0000-4000-8000-000000000001"},
                "dependencies": ["q1"],
            },
            {"node_key": "r1", "node_type": "operation_report", "config": {}},
        ]
    }
    nodes_b = workflow_nodes(payload_b, {}, [], existing_node_keys=set())
    by_key_b = {node.node_key: node for node in nodes_b}
    assert by_key_b["q1"].dependencies == []
    assert [dep.node_key for dep in by_key_b["p1"].dependencies] == ["q1"]
    assert by_key_b["r1"].dependencies == []



def test_generated_ontology_upstream_key_must_match_dependency() -> None:
    from backend.core.agent.workflow_automation.generation_validation import (
        validate_generation_identity,
    )

    payload = {
        "ontology_nodes": [
            {"node_key": "q1", "node_type": "ontology_query", "config": {}},
            {"node_key": "gate", "node_type": "operation_report", "config": {}},
            {
                "node_key": "p1",
                "node_type": "operation_propose",
                "config": {
                    "operation_type_id": "5f0a1a3c-0000-4000-8000-000000000001",
                    "upstream_node_key": "q1",
                },
                "dependencies": ["gate"],
            },
        ]
    }

    with pytest.raises(ValueError, match="must include config.upstream_node_key"):
        validate_generation_identity(payload, [], existing_node_keys=set())



def test_persist_validation_skips_disabled_placeholders(db_session, project) -> None:
    """A disabled configuration_required placeholder saves; validation
    resumes when enabled."""
    from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
    from backend.modules.managed_pipelines.validation.service import (
        validate_pipeline_graph,
    )

    placeholder = ManagedPipelineNodeSpec(
        node_key="notify",
        node_type="notification",
        config={
            "destination": "email",
            "configuration_required": True,
            "missing_config": "delivery_destination",
        },
        enabled=False,
    )
    validate_pipeline_graph(
        db_session, project=project, nodes=[placeholder], triggers=[]
    )
