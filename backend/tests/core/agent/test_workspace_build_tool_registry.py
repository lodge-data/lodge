from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.managed_pipelines import (
    archive_pipeline_definition,
    create_pipeline_definition,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def test_lists_registry_capabilities(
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

    result = run_tool(tool, {"action": "list_capabilities"})

    transform = next(cap for cap in result["capabilities"] if cap["workspace_kind"] == "transform")
    assert transform["control_tools"] == ["control_transform_workspace"]
    transform_detail = run_tool(
        tool, {"action": "list_capabilities", "workspace_kind": "transform"}
    )
    assert "schedule sets schedule_cron" in transform_detail["capabilities"][0]["command_shape"]
    pipeline = next(
        cap
        for cap in result["capabilities"]
        if cap.get("control_tool") == "pipeline_connector_downstream_transform"
    )
    assert pipeline["capability_kind"] == "pipeline"
    pipeline_detail = run_tool(
        tool,
        {
            "action": "list_capabilities",
            "control_tool": "pipeline_connector_downstream_transform",
        },
    )
    command_shape = pipeline_detail["capabilities"][0]["command_shape"]
    assert "connector_id, transform_id, and definition_id" in command_shape


def test_lists_existing_workspaces_by_kind(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    workspace = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="GLP-1 transform target",
        kind="sql",
        source_code="select 1",
        inputs=[],
    )
    db_session.add(workspace)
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
            "action": "list_workspaces",
            "workspace_kind": "transform",
        },
    )

    assert result["render_hint"] == "workspace_list"
    assert result["workspace_kind"] == "transform"
    assert {
        "id": str(workspace.id),
        "name": "GLP-1 transform target",
        "workspace_kind": "transform",
        "updated_at": workspace.updated_at.isoformat() if workspace.updated_at else None,
    } in result["workspaces"]


def test_list_workflow_automation_omits_legacy_admin_pipelines(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    legacy = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Legacy admin pipeline",
        workspace_kind=None,
    )
    automation = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Weekly report pipeline",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    db_session.add(legacy)
    db_session.commit()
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
            "action": "list_workspaces",
            "workspace_kind": "workflow_automation",
        },
    )

    ids = {row["id"] for row in result["workspaces"]}
    assert str(automation.id) in ids
    assert str(legacy.id) not in ids


def test_list_workflow_automation_omits_archived_definitions(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A deleted (archived) automation must not appear in the agent's workspace
    list, so it is not reported back to the operator as still existing."""
    live = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Live pipeline",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    archived = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Deleted pipeline",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    archive_pipeline_definition(
        db_session,
        project=project,
        definition_id=archived.id,
        actor_id=admin_user.id,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.commit()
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
            "action": "list_workspaces",
            "workspace_kind": "workflow_automation",
        },
    )

    ids = {row["id"] for row in result["workspaces"]}
    assert str(live.id) in ids
    assert str(archived.id) not in ids


def test_open_workflow_automation_by_existing_label_reuses_definition(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    existing = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Crypto Market Data Join Workflow",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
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
            "action": "open_workspace",
            "workspace_kind": "workflow_automation",
            "label": "Crypto Market Data Join Workflow",
            "set_active": True,
        },
    )

    assert "error" not in result
    assert result["opened_tab"]["workspace_kind"] == "workflow_automation"
    assert result["opened_tab"]["workspace_id"] == str(existing.id)


def test_open_document_workspace_creates_docx_backed_editable_workspace(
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
            "action": "open_workspace",
            "workspace_kind": "document_workspace",
            "label": "weekly_audit_report.docx",
        },
    )

    assert "error" not in result
    workspace_id = uuid.UUID(result["opened_tab"]["workspace_id"])
    workspace = db_session.get(DocumentWorkspace, workspace_id)
    assert workspace is not None
    assert workspace.content_format == "docx"
    assert workspace.blob_key
    assert workspace.format == "docx"
