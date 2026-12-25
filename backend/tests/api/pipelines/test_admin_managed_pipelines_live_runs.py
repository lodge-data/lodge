"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

from backend.models.base import utcnow
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.project_branches import ProjectBranch
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]


@pytest.fixture(autouse=True)
def _acting_person(project, admin_client):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def test_stream_run_start_reuses_existing_open_run_without_reenqueueing(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "live_prices",
                        "trigger_type": "stream",
                        "display_name": "Live prices",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()

    enqueued: list[str] = []

    enqueued_branches: list[uuid.UUID | None] = []

    def _enqueue_once(
        *,
        run_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        tenant_id: uuid.UUID | None,
        project_branch_id: uuid.UUID | None,
    ) -> None:
        assert tenant_id == project.tenant_id
        enqueued.append(str(run_id))
        enqueued_branches.append(project_branch_id)

    monkeypatch.setattr(
        "backend.api.managed_pipelines.runs.enqueue_managed_pipeline_advance",
        _enqueue_once,
    )

    first = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"trigger_key": "live_prices"},
    )
    assert first.status_code == 202, first.text
    first_body = first.json()
    assert first_body["trigger_reason"] == "stream"
    assert first_body["status"] == ManagedPipelineRunStatus.PENDING.value
    assert enqueued == [first_body["id"]]

    second = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"trigger_key": "live_prices"},
    )
    assert second.status_code == 202, second.text
    assert second.json()["id"] == first_body["id"]
    assert enqueued == [first_body["id"]]

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Live stream branch {uuid.uuid4()}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    branch_starts = [
        admin_client.post(
            f"/api/admin/pipelines/definitions/{definition.id}/runs",
            json={"trigger_key": "live_prices"},
            headers={"X-Lodge-Branch-Id": str(branch.id)},
        )
        for _ in range(2)
    ]
    assert [start.status_code for start in branch_starts] == [202, 202]
    branch_run_id = branch_starts[0].json()["id"]
    assert branch_run_id != first_body["id"]
    assert branch_starts[1].json()["id"] == branch_run_id
    assert enqueued == [first_body["id"], branch_run_id]
    assert enqueued_branches == [None, branch.id]


def test_stream_run_start_enforces_project_capacity(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "live_primary",
                        "trigger_type": "stream",
                        "display_name": "Live primary",
                        "config": {"connector_id": str(connector.id)},
                    },
                    {
                        "trigger_key": "live_secondary",
                        "trigger_type": "stream",
                        "display_name": "Live secondary",
                        "config": {"connector_id": str(connector.id)},
                    },
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    first_trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(
            ManagedPipelineTrigger.definition_id == definition.id,
            ManagedPipelineTrigger.trigger_key == "live_primary",
        )
    ).one()
    db_session.add(
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            definition_version=definition.active_version,
            trigger_id=first_trigger.id,
            run_key=f"stream:{uuid.uuid4()}",
            trigger_reason="stream",
            status=ManagedPipelineRunStatus.RUNNING.value,
            actor_id=admin_user.id,
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.start.settings."
        "managed_pipeline_stream_max_active_per_project",
        1,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.start.settings."
        "managed_pipeline_stream_max_active_global",
        8,
    )
    monkeypatch.setattr(
        "backend.api.managed_pipelines.runs.enqueue_managed_pipeline_advance",
        lambda **_kwargs: None,
    )

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"trigger_key": "live_secondary"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == (
        "project live stream capacity is full (1 active streams); "
        "pause a live stream before starting another"
    )


def test_stream_run_start_enforces_global_capacity(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "live_primary",
                        "trigger_type": "stream",
                        "display_name": "Live primary",
                        "config": {"connector_id": str(connector.id)},
                    },
                    {
                        "trigger_key": "live_secondary",
                        "trigger_type": "stream",
                        "display_name": "Live secondary",
                        "config": {"connector_id": str(connector.id)},
                    },
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    first_trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(
            ManagedPipelineTrigger.definition_id == definition.id,
            ManagedPipelineTrigger.trigger_key == "live_primary",
        )
    ).one()
    db_session.add(
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            definition_version=definition.active_version,
            trigger_id=first_trigger.id,
            run_key=f"stream:{uuid.uuid4()}",
            trigger_reason="stream",
            status=ManagedPipelineRunStatus.RUNNING.value,
            actor_id=admin_user.id,
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.start.settings."
        "managed_pipeline_stream_max_active_global",
        1,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.start.settings."
        "managed_pipeline_stream_max_active_per_project",
        8,
    )
    monkeypatch.setattr(
        "backend.api.managed_pipelines.runs.enqueue_managed_pipeline_advance",
        lambda **_kwargs: pytest.fail("run must not enqueue when global capacity is full"),
    )

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={"trigger_key": "live_secondary"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == (
        "live stream capacity is full (1 active streams); "
        "pause a live stream before starting another"
    )


def test_pause_live_run_disables_trigger_and_cancels_active_runs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "live_prices",
                        "trigger_type": "stream",
                        "display_name": "Live prices",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(
            ManagedPipelineTrigger.definition_id == definition.id,
            ManagedPipelineTrigger.trigger_key == "live_prices",
        )
    ).one()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=definition.active_version,
        trigger_id=trigger.id,
        run_key=f"stream:{uuid.uuid4()}",
        trigger_reason="stream",
        status=ManagedPipelineRunStatus.RUNNING.value,
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        ManagedPipelineRunNode(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            run_id=run.id,
            node_key="publish_market",
            node_type="transform_run",
            status=ManagedPipelineRunStatus.PENDING.value,
        )
    )
    db_session.commit()

    response = admin_client.post(f"/api/admin/pipelines/runs/{run.id}/pause-live")

    assert response.status_code == 202, response.text
    assert response.json()["status"] == "paused"
    db_session.refresh(trigger)
    db_session.refresh(run)
    assert trigger.enabled is False
    assert run.status == ManagedPipelineRunStatus.CANCELLED.value
    node = run_nodes_for_run(db_session, run.id)[0]
    assert node.status == ManagedPipelineRunStatus.CANCELLED.value


def test_resume_live_trigger_enables_trigger_and_enqueues_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "live_prices",
                        "trigger_type": "stream",
                        "display_name": "Live prices",
                        "config": {"connector_id": str(connector.id)},
                        "enabled": False,
                    }
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(
            ManagedPipelineTrigger.definition_id == definition.id,
            ManagedPipelineTrigger.trigger_key == "live_prices",
        )
    ).one()
    assert trigger.enabled is False
    enqueued: list[str] = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.run_live_controls.enqueue_managed_pipeline_advance",
        lambda *, run_id, actor_id, tenant_id: enqueued.append(str(run_id)),
    )

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/triggers/{trigger.id}/resume-live"
    )

    assert response.status_code == 202, response.text
    body = response.json()
    db_session.refresh(trigger)
    assert trigger.enabled is True
    assert body["trigger_reason"] == "stream"
    assert body["trigger_id"] == str(trigger.id)
    assert enqueued == [body["id"]]

    again = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/triggers/{trigger.id}/resume-live"
    )
    assert again.status_code == 202, again.text
    assert again.json()["id"] == body["id"]
    assert enqueued == [body["id"]]


def test_resume_live_trigger_keeps_trigger_disabled_when_capacity_is_full(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "live_primary",
                        "trigger_type": "stream",
                        "display_name": "Live primary",
                        "config": {"connector_id": str(connector.id)},
                    },
                    {
                        "trigger_key": "live_paused",
                        "trigger_type": "stream",
                        "display_name": "Live paused",
                        "enabled": False,
                        "config": {"connector_id": str(connector.id)},
                    },
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    primary_trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(
            ManagedPipelineTrigger.definition_id == definition.id,
            ManagedPipelineTrigger.trigger_key == "live_primary",
        )
    ).one()
    paused_trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(
            ManagedPipelineTrigger.definition_id == definition.id,
            ManagedPipelineTrigger.trigger_key == "live_paused",
        )
    ).one()
    db_session.add(
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            definition_version=definition.active_version,
            trigger_id=primary_trigger.id,
            run_key=f"stream:{uuid.uuid4()}",
            trigger_reason="stream",
            status=ManagedPipelineRunStatus.RUNNING.value,
            actor_id=admin_user.id,
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.start.settings."
        "managed_pipeline_stream_max_active_per_project",
        1,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.start.settings."
        "managed_pipeline_stream_max_active_global",
        8,
    )
    monkeypatch.setattr(
        "backend.api.managed_pipelines.run_live_controls.enqueue_managed_pipeline_advance",
        lambda **_kwargs: pytest.fail("resume must not enqueue when capacity is full"),
    )

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/triggers/{paused_trigger.id}/resume-live"
    )

    assert response.status_code == 409, response.text
    db_session.refresh(paused_trigger)
    assert paused_trigger.enabled is False
