from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineRun,
    ManagedPipelineRunStatus,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.service import (
    create_pipeline_definition,
)
from backend.modules.managed_pipelines.runs.execution import start_pipeline_run
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import (
    pipeline_project_scope as pipeline_project_scope,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_project_scope")]


def _definition(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID,
) -> ManagedPipelineDefinition:
    definition = create_pipeline_definition(
        session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name=f"Single owner test {uuid.uuid4().hex}",
            status="draft",
            workspace_kind="workflow_automation",
        ),
        actor_id=actor_id,
    )
    session.commit()
    session.refresh(definition)
    return definition


@pytest.mark.parametrize(
    "open_status",
    [
        ManagedPipelineRunStatus.PENDING.value,
        ManagedPipelineRunStatus.RUNNING.value,
        ManagedPipelineRunStatus.AWAITING_APPROVAL.value,
    ],
)
def test_manual_start_creates_a_new_run_while_another_is_open(
    db_session: Session,
    project: Project,
    admin_user: User,
    open_status: str,
) -> None:
    definition = _definition(
        db_session,
        project=project,
        actor_id=admin_user.id,
    )

    first = start_pipeline_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_reason="manual",
        actor_id=admin_user.id,
        advance_immediately=False,
    )
    first.status = open_status
    db_session.add(first)
    db_session.commit()
    second = start_pipeline_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_reason="manual",
        actor_id=admin_user.id,
        advance_immediately=False,
    )
    db_session.commit()

    assert second.id != first.id
    runs = list(
        db_session.exec(
            select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
        ).all()
    )
    assert {run.id for run in runs} == {first.id, second.id}


def test_terminal_manual_run_allows_fresh_runs(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = _definition(
        db_session,
        project=project,
        actor_id=admin_user.id,
    )
    first = start_pipeline_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_reason="manual",
        actor_id=admin_user.id,
        advance_immediately=False,
    )
    first.status = ManagedPipelineRunStatus.CANCELLED.value
    db_session.add(first)
    db_session.commit()

    second = start_pipeline_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_reason="manual",
        actor_id=admin_user.id,
        advance_immediately=False,
    )
    db_session.commit()
    repeated = start_pipeline_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_reason="manual",
        actor_id=admin_user.id,
        advance_immediately=False,
    )
    db_session.commit()

    assert second.id != first.id
    assert repeated.id not in {first.id, second.id}


def test_repeated_http_manual_starts_create_distinct_runs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    definition = _definition(
        db_session,
        project=project,
        actor_id=admin_user.id,
    )
    monkeypatch.setattr(
        "backend.api.managed_pipelines.runs.enqueue_managed_pipeline_advance",
        lambda **_kwargs: None,
    )
    path = f"/api/admin/pipelines/definitions/{definition.id}/runs"

    first = admin_client.post(path, json={})
    repeated = admin_client.post(path, json={})

    assert first.status_code == 202, first.text
    assert repeated.status_code == 202, repeated.text
    assert repeated.json()["id"] != first.json()["id"]
    runs = list(
        db_session.exec(
            select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
        ).all()
    )
    assert {str(run.id) for run in runs} == {first.json()["id"], repeated.json()["id"]}


def test_global_admin_manual_start_queues_the_project_tenant(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A global administrator's empty scope must not reach tenant file IO."""
    from backend.core.auth.tokens import issue_token_pair
    from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
    from backend.workers.managed_pipelines import advance_managed_pipeline_run

    admin_user.tenant_id = None
    db_session.add(admin_user)
    db_session.commit()
    admin_client.headers["Authorization"] = "Bearer " + issue_token_pair(admin_user).access_token
    definition = _definition(db_session, project=project, actor_id=admin_user.id)
    captured = []
    ambient = []

    def send(**options):
        ambient.append(get_tenant_id())
        captured.append(options)

    monkeypatch.setattr(advance_managed_pipeline_run, "send_with_options", send)
    from backend.workers import managed_pipelines as pipeline_worker

    monkeypatch.setattr(
        "backend.api.managed_pipelines.runs.enqueue_managed_pipeline_advance",
        pipeline_worker.enqueue_managed_pipeline_advance,
    )
    with tenant_scope(None):
        assert get_tenant_id() is None
        response = admin_client.post(
            f"/api/admin/pipelines/definitions/{definition.id}/runs", json={}
        )

    assert response.status_code == 202, response.text
    assert ambient == [project.tenant_id]
    assert len(captured) == 1
    assert captured[0]["args"][0] == response.json()["id"]
    assert captured[0]["tenant_id"] == str(project.tenant_id)


def test_manual_run_is_offered_even_if_the_response_cannot_be_rendered(
    admin_client, db_session, project, admin_user, monkeypatch
):
    from fastapi import HTTPException

    from backend.api.managed_pipelines import runs as api

    definition = _definition(db_session, project=project, actor_id=admin_user.id)
    offers = []
    monkeypatch.setattr(api, "enqueue_managed_pipeline_advance", lambda **kw: offers.append(kw))

    def unavailable(*_args, **_kwargs):
        raise HTTPException(status_code=503, detail="response unavailable")

    monkeypatch.setattr(api, "_run_read", unavailable)
    response = admin_client.post(f"/api/admin/pipelines/definitions/{definition.id}/runs", json={})
    assert response.status_code == 503
    assert len(offers) == 1
    assert db_session.get(ManagedPipelineRun, offers[0]["run_id"]) is not None
