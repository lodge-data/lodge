from __future__ import annotations

import asyncio

import pytest
from sqlmodel import Session, select

from backend.core.agent.workflow_automation.tool import (
    QueryWorkflowAutomationTool,
)
from backend.models.access.users import User
from backend.models.automation import (
    FunctionPackageAccessRequest,
)
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    auth_user,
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


def test_control_workflow_automation_creates_separate_package_request_for_new_version(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            package_name="python-docx",
            version_specifier="==1.1.1",
            status="approved",
            requested_by=admin_user.id,
            reviewed_by=admin_user.id,
        )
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
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "package_requirements": ["python-docx==1.1.2"],
                    }
                ],
            },
        },
    )

    assert "error" not in result
    requests = db_session.exec(
        select(FunctionPackageAccessRequest).where(
            FunctionPackageAccessRequest.project_id == project.id
        )
    ).all()
    versions = {
        (request.package_name, request.version_specifier, request.status) for request in requests
    }
    assert ("python-docx", "==1.1.1", "approved") in versions
    assert ("python-docx", "==1.1.2", "requested") in versions


def test_query_workflow_automation_package_requests_are_version_scoped(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            package_name="python-docx",
            version_specifier="==1.1.1",
            status="approved",
            requested_by=admin_user.id,
            reviewed_by=admin_user.id,
        )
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
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "package_requirements": ["python-docx==1.1.2"],
                    }
                ],
            },
        },
    )
    assert "error" not in result

    query_tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        fallback_workspace_id=str(definition.id),
    )
    operation = asyncio.run(query_tool.execute({}))["functions"][0]

    assert operation["package_requests"] == [
        {
            "id": result["package_requests"][0]["id"],
            "package_name": "python-docx",
            "version_specifier": "==1.1.2",
            "status": "requested",
        }
    ]
