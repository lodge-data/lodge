from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.automation import (
    Function,
    FunctionPackageAccessRequest,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.pipelines import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.models.transforms.storage import Transform
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def test_build_workspace_asset_tool_imports_without_workflow_cycle() -> None:
    from backend.core.agent.workspace_build.tool import BuildWorkspaceAssetTool

    assert BuildWorkspaceAssetTool.__name__ == "BuildWorkspaceAssetTool"


def test_invokes_transform_create_and_opens_tab(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "transform",
            "control_tool": "control_transform_workspace",
            "payload": {
                "action": "create",
                "display_name": "Agent SQL transform",
                "kind": "sql",
                "source": "SELECT 1 AS n",
                "schedule_cron": "*/15 * * * *",
            },
        },
    )

    assert result["created"] is True
    assert result["transform"]["display_name"] == "Agent SQL transform"
    assert result["tabs"]
    assert result["opened_tab"]["workspace_kind"] == "transform"
    transform_id = uuid.UUID(result["transform"]["id"])
    row = db_session.get(Transform, transform_id)
    assert row is not None
    assert row.schedule_cron == "*/15 * * * *"
    assert row.source_code == "SELECT 1 AS n"


def test_invokes_transform_schedule(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Needs schedule",
        kind="sql",
        source_code="SELECT 1 AS n",
        inputs=[],
        created_by=admin_user.id,
    )
    db_session.add(transform)
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "transform",
            "control_tool": "control_transform_workspace",
            "payload": {
                "action": "schedule",
                "transform_id": str(transform.id),
                "schedule_cron": "*/15 * * * *",
            },
        },
    )

    assert result["changed"] is True
    assert result["schedule_cron"] == "*/15 * * * *"
    db_session.refresh(transform)
    assert transform.schedule_cron == "*/15 * * * *"
    assert transform.version == 2


def test_invokes_unique_control_without_workspace_kind(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Inferred transform",
        kind="sql",
        source_code="SELECT 1 AS n",
        inputs=[],
        created_by=admin_user.id,
    )
    db_session.add(transform)
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "control_tool": "control_transform_workspace",
            "payload": {
                "action": "schedule",
                "transform_id": str(transform.id),
                "schedule_cron": "0 9 * * 1",
            },
        },
    )

    assert result["changed"] is True
    db_session.refresh(transform)
    assert transform.schedule_cron == "0 9 * * 1"


def test_invokes_network_control_with_project_entity_context(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    entity = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="clinical_trial",
        canonical_name="Network router target",
        mention_count=3,
    )
    db_session.add(entity)
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "network",
            "control_tool": "control_network_workspace",
            "payload": {
                "pane_index": 0,
                "center_entity_id": str(entity.id),
                "hops": 2,
                "max_nodes": 5000,
            },
        },
    )

    assert result == {
        "render_hint": "workspace_command",
        "command": {
            "pane_index": 0,
            "center_entity_id": str(entity.id),
            "hops": 2,
            "max_nodes": 5000,
        },
    }


def test_invokes_pipeline_downstream_transform_control(
    session_factory,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Email metadata transform",
        kind="sql",
        source_code="SELECT 1 AS n",
        inputs=[],
        created_by=admin_user.id,
    )
    db_session.add(transform)
    db_session.commit()
    # The caller names the pipeline to extend; the control never creates one.
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Mail sync",
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="manual", trigger_type="manual", display_name="Manual run"
                )
            ],
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )
    payload = {"connector_id": str(connector.id), "transform_id": str(transform.id)}

    def attach(payload: dict) -> dict:
        return run_tool(
            tool,
            {
                "action": "invoke_control",
                "capability_kind": "pipeline",
                "control_tool": "pipeline_connector_downstream_transform",
                "payload": payload,
            },
        )

    assert "definition_id is required" in attach(payload)["error"]
    result = attach({**payload, "definition_id": str(definition.id)})

    assert "error" not in result, result
    assert result["render_hint"] == "pipeline_downstream_transform"
    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    assert result["connector_id"] == str(connector.id)
    assert result["transform_id"] == str(transform.id)
    node_types = {node["node_type"] for node in result["nodes"]}
    assert node_types == {"connector_sync", "transform_run"}
    trigger_types = {trigger["trigger_type"] for trigger in result["triggers"]}
    assert trigger_types == {"manual", "connector_completion"}


def test_invokes_pipeline_generate_workflow_control(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "capability_kind": "pipeline",
            "control_tool": "pipeline_generate_workflow",
            "payload": {
                "name": "Audit report workflow",
                "description": "Compile carrier audit packet",
                "activate": True,
                "schedule_cron": "0 8 * * 1",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile audit report",
                        "status": "approved",
                        "source_code": (
                            "def run(context):\n"
                            "    return {'outputs': [{'asset_kind': "
                            "'document_workspace', 'asset_id': None}]}\n"
                        ),
                        "settings_schema": {"type": "object", "properties": {}},
                        "input_schema": [{"asset_kind": "datatable", "name": "claims"}],
                        "output_schema": [
                            {"asset_kind": "document_workspace", "role": "audit_report"}
                        ],
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow"
    # Generated Functions run as soon as they exist; the project branch is
    # the isolation boundary, and merging it is the review.
    node_types = {node["node_type"] for node in result["nodes"]}
    assert node_types == {"function_run"}
    trigger_types = {trigger["trigger_type"] for trigger in result["triggers"]}
    assert trigger_types == {"manual", "cron"}

    function_id = uuid.UUID(result["functions"][0]["id"])
    function = db_session.get(Function, function_id)
    assert function is not None
    assert function.name == "Compile audit report"
    assert function.output_schema[0]["asset_kind"] == "document_workspace"


def test_pipeline_generate_workflow_records_package_requests(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "control_tool": "pipeline_generate_workflow",
            "payload": {
                "name": "Tax workflow",
                "functions": [
                    {
                        "key": "parse_pdf",
                        "name": "Parse K-1 packet",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "package_requirements": ["pypdf==5.0.0"],
                    }
                ],
            },
        },
    )

    assert result["package_requests"][0]["package_name"] == "pypdf"
    request = db_session.get(
        FunctionPackageAccessRequest,
        uuid.UUID(result["package_requests"][0]["id"]),
    )
    assert request is not None
    assert request.status == "requested"
