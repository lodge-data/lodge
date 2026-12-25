"""Manual pipeline starts cannot bypass saved test scenarios."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.pipelines import ManagedPipelineDefinitionCreate, ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.service import create_pipeline_definition

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def test_manual_start_rejects_legacy_test_run_flag(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name=f"Test run request {uuid.uuid4().hex}",
            status="draft",
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"test_run": True},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["body", "test_run"]
    assert not db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).all()
