"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_downstream_connector_dispatches_with_upstream_datatable_binding(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    output_id = _patch_transform_executor(monkeypatch, row_count=3)
    dispatched: dict[str, Any] = {}

    def _fake_lock(_connector_id: uuid.UUID) -> bool:
        return True

    def _fake_dispatch(
        _session: Session,
        _connector: ConnectorConfig,
        *,
        started_by: uuid.UUID | None = None,
        config_overrides: dict[str, Any] | None = None,
        dispatch_context: dict[str, Any] | None = None,
        background: bool = False,
        job_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        job_id = job_id or uuid.uuid4()
        dispatched.update(
            {
                "job_id": job_id,
                "started_by": started_by,
                "background": background,
                "config_overrides": config_overrides or {},
                "dispatch_context": dispatch_context or {},
            }
        )
        return job_id

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector.acquire_dispatch_lock",
        _fake_lock,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector.dispatch_connector_sync",
        _fake_dispatch,
    )

    payload = {
        "project_id": str(project.id),
        "name": f"Downstream connector {uuid.uuid4()}",
        "status": "active",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "make_queries",
                "node_type": "transform_run",
                "display_name": "Make queries",
                "config": {"transform_id": str(transform.id)},
            },
            {
                "node_key": "firecrawl_evidence",
                "node_type": "connector_sync",
                "display_name": "Firecrawl evidence",
                "config": {
                    "connector_id": str(connector.id),
                    "dispatch_mode": "pipeline",
                    "input_bindings": [
                        {
                            "upstream_node_key": "make_queries",
                            "asset_kind": "datatable",
                            "config_field": "seed_datatable_id",
                            "role": "transform_output",
                        }
                    ],
                },
                "dependencies": [{"node_key": "make_queries"}],
            },
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual run",
                "config": {},
            }
        ],
    }
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert created.status_code == 201, created.text

    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/runs",
        json={"run_key": "manual:downstream-connector"},
    )

    assert started.status_code == 202, started.text
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=started.json()["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{started.json()['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == ManagedPipelineRunStatus.RUNNING.value
    node_statuses = {node["node_key"]: node["status"] for node in body["nodes"]}
    assert node_statuses["make_queries"] == ManagedPipelineRunStatus.SUCCEEDED.value
    assert node_statuses["firecrawl_evidence"] == ManagedPipelineRunStatus.RUNNING.value
    assert dispatched["config_overrides"]["seed_datatable_id"] == str(output_id)
    assert dispatched["config_overrides"]["seed_mode"] == "datatable"
    assert dispatched["dispatch_context"]["pipeline_node_key"] == "firecrawl_evidence"


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_pipeline_connector_dispatch_without_actor_uses_project_owner(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched: dict[str, Any] = {}

    def _fake_lock(_connector_id: uuid.UUID) -> bool:
        return True

    def _fake_dispatch(
        _session: Session,
        _connector: ConnectorConfig,
        *,
        started_by: uuid.UUID | None = None,
        config_overrides: dict[str, Any] | None = None,
        dispatch_context: dict[str, Any] | None = None,
        background: bool = False,
        job_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        job_id = job_id or uuid.uuid4()
        dispatched.update(
            {
                "job_id": job_id,
                "started_by": started_by,
                "background": background,
                "config_overrides": config_overrides or {},
                "dispatch_context": dispatch_context or {},
            }
        )
        return job_id

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector.acquire_dispatch_lock",
        _fake_lock,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector.dispatch_connector_sync",
        _fake_dispatch,
    )

    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": f"Owner attributed connector dispatch {uuid.uuid4()}",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "sync_evidence",
                        "node_type": "connector_sync",
                        "display_name": "Sync evidence",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "manual",
                        "trigger_type": "manual",
                        "display_name": "Manual run",
                        "config": {},
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key=f"service-owned-dispatch:{uuid.uuid4()}",
        trigger_reason="connector_completion",
        actor_id=None,
        service_identity="connector_sync",
    )
    db_session.flush()

    advanced = advance_pipeline_run(db_session, project=project, run_id=run.id)

    assert advanced.status == ManagedPipelineRunStatus.RUNNING.value
    assert dispatched["background"] is True
    assert dispatched["started_by"] == project.owner_id
    assert dispatched["dispatch_context"]["pipeline_node_key"] == "sync_evidence"


def test_cancel_pending_pipeline_connector_job_releases_dispatch_lock(
    admin_client: TestClient,
    db_session: Session,
    redis_client,
    project: Project,
    connector: ConnectorConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.workers.ingest as ingest

    sent_messages: list[dict[str, str]] = []
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send",
        lambda **kwargs: sent_messages.append(kwargs),
    )
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr("backend.core.jobs.cancel_flag.get_redis", lambda: redis_client)

    payload = {
        "project_id": str(project.id),
        "name": f"Cancelable pending connector {uuid.uuid4()}",
        "status": "active",
        "nodes": [
            {
                "node_key": "sync_evidence",
                "node_type": "connector_sync",
                "display_name": "Sync evidence",
                "config": {
                    "connector_id": str(connector.id),
                    "dispatch_mode": "pipeline",
                },
            }
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual run",
                "config": {},
            }
        ],
    }
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert created.status_code == 201, created.text

    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/runs",
        json={"run_key": f"manual:cancel-pending:{uuid.uuid4()}"},
    )
    assert started.status_code == 202, started.text
    run_id = uuid.UUID(started.json()["id"])
    _advance_run_for_assertions(db_session, project=project, run_id=started.json()["id"])
    assert sent_messages
    assert redis_client.exists(connector_lock_key(connector.id)) == 1

    cancel = admin_client.post(f"/api/admin/pipelines/runs/{run_id}/cancel")
    assert cancel.status_code == 202, cancel.text

    # The cancel endpoint only sets the Redis flag and enqueues an advance
    # (stubbed in tests); the engine honours the flag on the next advance.
    _advance_run_for_assertions(db_session, project=project, run_id=str(run_id))

    run = db_session.get(ManagedPipelineRun, run_id)
    assert run is not None
    assert run.status == ManagedPipelineRunStatus.CANCELLED.value
    nodes = {node.node_key: node for node in run_nodes_for_run(db_session, run_id)}
    assert nodes["sync_evidence"].status == ManagedPipelineRunStatus.CANCELLED.value
    job_id = uuid.UUID(nodes["sync_evidence"].output_assets[0]["asset_id"])
    job = db_session.get(IngestionJob, job_id)
    assert job is not None
    assert job.status == "cancelled"
    assert redis_client.exists(connector_lock_key(connector.id)) == 0


def test_cancel_retry_waiting_connector_job_releases_dispatch_lock(
    admin_client: TestClient,
    db_session: Session,
    redis_client,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr("backend.core.jobs.cancel_flag.get_redis", lambda: redis_client)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={"phase": "retrying_transient_failure"},
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)
    redis_client.set(connector_lock_key(connector.id), str(job.id), ex=14400)
    redis_client.setex(f"lodge:job_cancel:{job.id}", 86400, "1")

    cancel = admin_client.post(f"/api/jobs/{job.id}/cancel")

    assert cancel.status_code == 202, cancel.text
    assert cancel.json()["status"] == "cancelled"
    db_session.expire(job)
    refreshed = db_session.get(IngestionJob, job.id)
    assert refreshed is not None
    assert refreshed.status == "cancelled"
    assert refreshed.completed_at is not None
    assert refreshed.error_message == "cancelled before connector retry started"
    assert redis_client.exists(connector_lock_key(connector.id)) == 0
    assert redis_client.exists(f"lodge:job_cancel:{job.id}") == 0


def _connector_step_pipeline(
    db_session: Session, project: Project, connector: ConnectorConfig, admin_user: User
):
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": f"Resume through pipeline {uuid.uuid4()}",
                "nodes": [
                    {
                        "node_key": "sync_evidence",
                        "node_type": "connector_sync",
                        "display_name": "Sync evidence",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "manual",
                        "trigger_type": "manual",
                        "display_name": "Manual run",
                        "config": {},
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key=f"original:{uuid.uuid4()}",
        trigger_reason="manual",
        actor_id=admin_user.id,
    )
    db_session.flush()
    return definition, run


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_resume_dead_lettered_pending_connector_job_reruns_its_pipeline_step(
    admin_client: TestClient,
    db_session: Session,
    redis_client,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    import backend.workers.ingest as ingest
    from backend.core.connectors.jobs.dispatch import connector_dead_letter_messages_key

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr("backend.core.jobs.cancel_flag.get_redis", lambda: redis_client)
    sent_messages: list[dict[str, str]] = []
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send",
        lambda **kwargs: sent_messages.append(kwargs),
    )
    offered: list[uuid.UUID] = []
    monkeypatch.setattr(
        "backend.workers.managed_pipelines.enqueue_managed_pipeline_advance",
        lambda **kwargs: offered.append(kwargs["run_id"]),
    )
    definition, original_run = _connector_step_pipeline(db_session, project, connector, admin_user)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="pending",
        pipeline_run_id=original_run.id,
        pipeline_node_key="sync_evidence",
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)
    redis_client.set(connector_lock_key(connector.id), str(job.id), ex=14400)
    redis_client.hset(
        connector_dead_letter_messages_key(),
        "redis-message-id",
        json.dumps(
            {
                "queue_name": "connectors",
                "actor_name": "process_connector_sync",
                "args": [],
                "kwargs": {
                    "job_id": str(job.id),
                    "connector_id": str(connector.id),
                },
            }
        ),
    )

    response = admin_client.post(f"/api/jobs/{job.id}/resume")

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["previous_job_id"] == str(job.id)
    assert body["pipeline_definition_id"] == str(definition.id)
    assert body["pipeline_node_key"] == "sync_evidence"
    new_run_id = uuid.UUID(body["pipeline_run_id"])
    assert new_run_id != original_run.id
    db_session.expire_all()
    previous_job = db_session.get(IngestionJob, job.id)
    assert previous_job is not None
    assert previous_job.status == "failed"
    assert previous_job.result_details["dispatch_recovery"] == "dead_lettered_before_start"
    new_run = db_session.get(ManagedPipelineRun, new_run_id)
    assert new_run is not None
    assert new_run.definition_id == definition.id
    assert new_run.trigger_reason == "manual"
    assert new_run.actor_id == admin_user.id
    assert new_run.input_fingerprints["start_node_keys"] == ["sync_evidence"]
    # The rerun starts the new sync when its step runs, never as a bare sync.
    assert sent_messages == []
    assert offered == [new_run_id]
    assert redis_client.exists(connector_lock_key(connector.id)) == 0


def test_resume_refuses_a_sync_that_ran_outside_any_pipeline(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.workers.ingest as ingest

    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send",
        lambda **_kwargs: pytest.fail("resume must not start a bare sync"),
    )
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="failed",
    )
    db_session.add(job)
    db_session.commit()

    response = admin_client.post(f"/api/jobs/{job.id}/resume")

    assert response.status_code == 409, response.text
    assert "pipeline" in response.json()["detail"]
    assert db_session.exec(select(ManagedPipelineRun)).all() == []


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_resume_refuses_when_the_step_no_longer_syncs_the_connection(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    definition, original_run = _connector_step_pipeline(db_session, project, connector, admin_user)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="failed",
        pipeline_run_id=original_run.id,
        pipeline_node_key="a_step_that_is_gone",
    )
    db_session.add(job)
    db_session.commit()

    response = admin_client.post(f"/api/jobs/{job.id}/resume")

    assert response.status_code == 409, response.text
    assert "no longer syncs this connection" in response.json()["detail"]


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_resume_of_a_sync_from_before_steps_were_recorded_uses_the_only_pipeline(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.managed_pipelines.enqueue_managed_pipeline_advance",
        lambda **_kwargs: None,
    )
    definition, _run = _connector_step_pipeline(db_session, project, connector, admin_user)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="failed",
    )
    db_session.add(job)
    db_session.commit()

    response = admin_client.post(f"/api/jobs/{job.id}/resume")

    assert response.status_code == 202, response.text
    assert response.json()["pipeline_definition_id"] == str(definition.id)
    assert response.json()["pipeline_node_key"] == "sync_evidence"


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_resume_of_a_legacy_sync_reads_its_step_from_the_saved_dispatch_context(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.managed_pipelines.enqueue_managed_pipeline_advance",
        lambda **_kwargs: None,
    )
    definition, original_run = _connector_step_pipeline(db_session, project, connector, admin_user)
    # A second pipeline syncs the same connection, so only the job's own record
    # can say which step to rerun.
    _connector_step_pipeline(db_session, project, connector, admin_user)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="failed",
        result_details={
            "dispatch_context": {
                "source": "managed_pipeline",
                "pipeline_run_id": str(original_run.id),
                "pipeline_node_key": "sync_evidence",
            }
        },
    )
    db_session.add(job)
    db_session.commit()

    response = admin_client.post(f"/api/jobs/{job.id}/resume")

    assert response.status_code == 202, response.text
    assert response.json()["pipeline_definition_id"] == str(definition.id)
    assert response.json()["pipeline_node_key"] == "sync_evidence"
