from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.automation import (
    Function,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition, definition_to_parts
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def _automation_definition_body(
    project: Project,
    *,
    name: str = "Blank",
    **kwargs,
) -> ManagedPipelineDefinitionCreate:
    return ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=name,
        workspace_kind="workflow_automation",
        **kwargs,
    )


def test_control_workflow_automation_rejects_network_function_code(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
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

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "fetch_prices",
                        "name": "Fetch prices",
                        "source_code": (
                            "import requests\n\n"
                            "def run(context):\n"
                            "    return requests.get('https://api.coingecko.com').json()\n"
                        ),
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == (
        "functions[0].source_code cannot use network, filesystem, process, "
        "database, or cloud I/O "
        "(import requests); use connector_nodes with existing "
        "first-party connectors for ingestion, writeback_nodes for output "
        "delivery, and keep function source code to transforms over workflow inputs."
    )


def test_control_workflow_automation_rejects_connector_dependency_on_function_without_writes(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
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

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "sync_claims",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                        "dependencies": ["normalize_claims"],
                    }
                ],
                "functions": [
                    {
                        "key": "normalize_claims",
                        "name": "Normalize claims",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"].startswith(
        "connector_nodes[0].dependencies[0] references unknown node or function"
    )
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []
    assert db_session.exec(select(Function)).all() == []


def test_control_workflow_automation_rejects_duplicate_function_keys_without_writes(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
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

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "shape",
                        "name": "Shape source",
                        "source_code": "def run(context):\n    return context\n",
                    },
                    {
                        "key": "shape",
                        "name": "Shape again",
                        "source_code": "def run(context):\n    return context\n",
                    },
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == "duplicate functions key/name 'shape'"
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []
    assert db_session.exec(select(Function)).all() == []


def test_control_workflow_automation_rejects_function_node_key_collisions(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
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

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "shape prices",
                        "name": "Shape prices",
                        "source_code": "def run(context):\n    return context\n",
                    },
                    {
                        "key": "shape-prices",
                        "name": "Shape prices duplicate",
                        "source_code": "def run(context):\n    return context\n",
                    },
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == "duplicate function node_key 'shape-prices'"
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []
    assert db_session.exec(select(Function)).all() == []


def test_control_workflow_automation_rejects_connector_dependency_alias_collision(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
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

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "normalize_claims",
                        "node_type": "connector_sync",
                        "display_name": "Sync claims",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
                "functions": [
                    {
                        "key": "normalize_claims",
                        "name": "Normalize claims",
                        "source_code": "def run(context):\n    return context\n",
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert (
        result["message"]
        == "generated function node_key 'normalize_claims' collides with a boundary node"
    )
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []
    assert db_session.exec(select(Function)).all() == []


def test_control_workflow_automation_rejects_connector_in_writeback_nodes(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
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

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "shape",
                        "name": "Shape source",
                        "source_code": "def run(context):\n    return context\n",
                    }
                ],
                "writeback_nodes": [
                    {
                        "node_key": "wrong_boundary",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "writeback_nodes[0].node_type must be one of:" in result["message"]


def test_control_workflow_automation_normalizes_unconfigured_delivery_as_disabled_draft_node(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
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

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "shape",
                        "name": "Shape source",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
                "writeback_nodes": [
                    {
                        "node_key": "publish_rows",
                        "node_type": "notification",
                        "config": {},
                    }
                ],
            },
        },
    )

    assert "managed_pipeline" in result, result
    nodes, _triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert nodes_by_key["publish_rows"].enabled is False
    assert nodes_by_key["publish_rows"].config["configuration_required"] is True
    assert nodes_by_key["publish_rows"].config["missing_config"] == "delivery_destination"
    assert "channel_id" not in nodes_by_key["publish_rows"].config
    assert len(db_session.exec(select(Function)).all()) == 1


def test_control_workflow_automation_rejects_generic_nodes_escape_hatch(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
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

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "shape",
                        "name": "Shape source",
                        "source_code": "def run(context):\n    return context\n",
                    }
                ],
                "nodes": [
                    {
                        "node_key": "raw_sync",
                        "node_type": "connector_sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == (
        "nodes is not accepted for Pipeline workflow generation; "
        "use connector_nodes for first-party ingestion, functions[] for "
        "generated transform code, agent_nodes for durable Lodge agent "
        "tasks, analytics_nodes for stream analytics, ontology_nodes for "
        "ontology reads (ontology_query) and row enrichment (geocode, "
        "web_enrich), and writeback_nodes for managed outputs"
    )
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []
