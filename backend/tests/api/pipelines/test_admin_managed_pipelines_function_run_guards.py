"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

from backend.models.automation import (
    Function,
    FunctionPackageAccessRequest,
)
from backend.models.pipelines.definitions import ManagedPipelineNode
from backend.modules.managed_pipelines.definitions.state import graph_fingerprint
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis", "acting_admin")]


def _corrupt_function_node_settings(
    db_session: Session,
    *,
    definition_id: uuid.UUID,
    node_key: str,
    config: dict,
) -> None:
    node = db_session.exec(
        select(ManagedPipelineNode)
        .where(ManagedPipelineNode.definition_id == definition_id)
        .where(ManagedPipelineNode.node_key == node_key)
    ).one()
    node.config = config
    db_session.add(node)
    version = db_session.exec(
        select(ManagedPipelineDefinitionVersion)
        .where(ManagedPipelineDefinitionVersion.definition_id == definition_id)
        .where(ManagedPipelineDefinitionVersion.version == 1)
    ).one()
    snapshot = dict(version.snapshot)
    nodes = list(snapshot["nodes"])
    snapshot["nodes"] = [
        {**item, "config": config} if item["node_key"] == node_key else item for item in nodes
    ]
    version.snapshot = snapshot
    version.graph_fingerprint = graph_fingerprint(snapshot)
    db_session.add(version)


def test_start_run_blocks_function_with_pending_package_request(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Compile report",
        source_code="import docx\n\ndef run(context):\n    return {'outputs': []}\n",
        package_requirements=["python-docx==1.1.2"],
        created_by=admin_user.id,
    )
    db_session.add(function)
    other_project = Project(
        name="Other package project",
        description="must not approve this project",
        owner_id=admin_user.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(other_project)
    db_session.flush()
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            package_name="python-docx",
            version_specifier="==1.1.2",
            status="requested",
            requested_by=admin_user.id,
        )
    )
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=other_project.id,
            package_name="python-docx",
            version_specifier="==1.1.2",
            status="approved",
            requested_by=admin_user.id,
            reviewed_by=admin_user.id,
        )
    )
    db_session.flush()
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Audit report automation",
                "status": "active",
                "workspace_kind": "workflow_automation",
                "nodes": [
                    {
                        "node_key": "compile_report",
                        "node_type": "function_run",
                        "config": {"function_id": str(function.id)},
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"run_key": f"manual:pending-package:{uuid.uuid4()}"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == (
        "function requires project package approval for: python-docx==1.1.2"
    )
    runs = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).all()
    assert runs == []


def test_start_run_blocks_function_with_invalid_settings(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Compile report",
        source_code="def run(context):\n    return {'outputs': []}\n",
        package_requirements=[],
        settings_schema={
            "type": "object",
            "required": ["report_type"],
            "properties": {
                "report_type": {"type": "string"},
            },
            "additionalProperties": False,
        },
        created_by=admin_user.id,
    )
    db_session.add(function)
    db_session.flush()
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Audit report automation",
                "status": "active",
                "workspace_kind": "workflow_automation",
                "nodes": [
                    {
                        "node_key": "compile_report",
                        "node_type": "function_run",
                        "config": {
                            "function_id": str(function.id),
                            "settings": {"report_type": "audit"},
                        },
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    _corrupt_function_node_settings(
        db_session,
        definition_id=definition.id,
        node_key="compile_report",
        config={"function_id": str(function.id), "settings": {}},
    )
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"run_key": f"manual:invalid-settings:{uuid.uuid4()}"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == ("function settings: 'report_type' is a required property")
    runs = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).all()
    assert runs == []


def test_start_run_validates_each_function_node_settings(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    first_function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Compile report",
        source_code="def run(context):\n    return {'outputs': []}\n",
        package_requirements=[],
        settings_schema={
            "type": "object",
            "required": ["report_type"],
            "properties": {"report_type": {"type": "string"}},
            "additionalProperties": False,
        },
        created_by=admin_user.id,
    )
    second_function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Publish report",
        source_code="def run(context):\n    return {'outputs': []}\n",
        package_requirements=[],
        settings_schema={
            "type": "object",
            "required": ["destination"],
            "properties": {"destination": {"type": "string"}},
            "additionalProperties": False,
        },
        created_by=admin_user.id,
    )
    db_session.add(first_function)
    db_session.add(second_function)
    db_session.flush()
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Multi-step audit automation",
                "status": "active",
                "workspace_kind": "workflow_automation",
                "nodes": [
                    {
                        "node_key": "compile_report",
                        "node_type": "function_run",
                        "config": {
                            "function_id": str(first_function.id),
                            "settings": {"report_type": "audit"},
                        },
                    },
                    {
                        "node_key": "publish_report",
                        "node_type": "function_run",
                        "dependencies": [{"node_key": "compile_report"}],
                        "config": {
                            "function_id": str(second_function.id),
                            "settings": {"destination": "audit-share"},
                        },
                    },
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    _corrupt_function_node_settings(
        db_session,
        definition_id=definition.id,
        node_key="compile_report",
        config={"function_id": str(first_function.id), "settings": {}},
    )
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"run_key": f"manual:multi-invalid-settings:{uuid.uuid4()}"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == ("function settings: 'report_type' is a required property")
    runs = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).all()
    assert runs == []


def test_start_run_blocks_function_with_wrong_package_version(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Compile report",
        source_code="import docx\n\ndef run(context):\n    return {'outputs': []}\n",
        package_requirements=["python-docx==1.1.2"],
        created_by=admin_user.id,
    )
    db_session.add(function)
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            package_name="python-docx",
            version_specifier="==1.1.1",
            requested_by=admin_user.id,
            reviewed_by=admin_user.id,
        )
    )
    db_session.flush()
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Audit report automation",
                "status": "active",
                "workspace_kind": "workflow_automation",
                "nodes": [
                    {
                        "node_key": "compile_report",
                        "node_type": "function_run",
                        "config": {"function_id": str(function.id)},
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"run_key": f"manual:wrong-package-version:{uuid.uuid4()}"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == (
        "function requires project package approval for: python-docx==1.1.2"
    )
    runs = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).all()
    assert runs == []
