"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from datetime import timezone

from backend.modules.managed_pipelines.dispatch.triggers import (
    STREAM_BACKPRESSURE_RETRY_SECONDS,
)
from backend.modules.managed_pipelines.dispatch.triggers import (
    dispatch_due_pipeline_triggers as dispatch_due_pipeline_triggers_with_start,
)
from backend.modules.managed_pipelines.dispatch.triggers import (
    dispatch_pipeline_triggers_for_connector_completion as dispatch_completion_with_start,
)
from backend.modules.managed_pipelines.runs.execution import start_pipeline_run
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403
from backend.tests.support.owner_privileges import schema_owner

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]

# Trigger dispatch belongs to the scheduler tick and the connector-completion
# worker, both of which run in the system worker scope.
dispatch_due_pipeline_triggers = as_pipeline_worker(dispatch_due_pipeline_triggers)
dispatch_due_pipeline_triggers_with_start = as_pipeline_worker(
    dispatch_due_pipeline_triggers_with_start
)
dispatch_pipeline_triggers_for_connector_completion = as_pipeline_worker(
    dispatch_pipeline_triggers_for_connector_completion
)
dispatch_completion_with_start = as_pipeline_worker(dispatch_completion_with_start)


def test_upstream_materialization_trigger_dispatches_matching_asset_once(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=4)
    upstream_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Contacts",
        source_path="contacts.csv",
        pg_table_name="dt_contacts",
        row_count=2,
    )
    db_session.add(upstream_table)
    db_session.commit()
    db_session.refresh(upstream_table)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "contacts_changed",
                        "trigger_type": "upstream_materialization",
                        "display_name": "Contacts changed",
                        "config": {
                            "asset_kind": "datatable",
                            "asset_id": str(upstream_table.id),
                        },
                    }
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    materialized_at = definition.created_at + timedelta(minutes=1)
    materialization = AssetMaterialization(
        tenant_id=project.tenant_id,
        asset_kind="datatable",
        asset_id=upstream_table.id,
        emitted_at=materialized_at,
    )
    db_session.add(materialization)
    db_session.commit()
    db_session.refresh(materialization)

    summary = dispatch_due_pipeline_triggers(
        db_session,
        now=materialized_at + timedelta(seconds=1),
    )
    db_session.commit()
    second_summary = dispatch_due_pipeline_triggers(
        db_session,
        now=materialized_at + timedelta(seconds=2),
    )
    db_session.commit()

    assert summary.dispatched_runs == 1
    assert summary.triggers_due == 1
    assert second_summary.dispatched_runs == 0
    run = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).one()
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(ManagedPipelineTrigger.definition_id == definition.id)
    ).one()
    assert run.run_key == f"upstream-materialization:{trigger.id}:{materialization.id}"
    assert run.input_fingerprints["asset_materialization_id"] == str(materialization.id)


def test_scheduled_occurrences_deduplicate_by_run_key(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=4)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "refresh",
                        "trigger_type": "interval",
                        "display_name": "Refresh",
                        "config": {"interval_minutes": 5},
                    }
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(ManagedPipelineTrigger.definition_id == definition.id)
    ).one()
    first = start_pipeline_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_id=trigger.id,
        trigger_reason="interval",
        actor_id=admin_user.id,
        run_key=f"scheduled:{trigger.id}:first",
        advance_immediately=False,
    )
    db_session.commit()

    second = start_pipeline_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_id=trigger.id,
        trigger_reason="interval",
        actor_id=admin_user.id,
        run_key=f"scheduled:{trigger.id}:second",
        advance_immediately=False,
    )

    # Interval occurrences have distinct keys. Only replaying the same
    # occurrence is idempotent; open-run coalescing belongs to live streams.
    assert second.id != first.id
    replay = start_pipeline_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_id=trigger.id,
        trigger_reason="interval",
        actor_id=admin_user.id,
        run_key=f"scheduled:{trigger.id}:first",
        advance_immediately=False,
    )
    assert replay.id == first.id
    runs = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.trigger_id == trigger.id)
    ).all()
    assert len(runs) == 2
    assert {run.run_key for run in runs} == {
        f"scheduled:{trigger.id}:first",
        f"scheduled:{trigger.id}:second",
    }


def test_transform_node_retries_transient_execution_failure(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    output_id = uuid.uuid4()
    calls = {"count": 0}

    def _flaky_execute(
        session: Session,
        transform: Transform,
        **_kwargs: object,
    ) -> TransformResult:
        calls["count"] += 1
        if calls["count"] == 1:
            raise TransformExecutionError("transient warehouse timeout")
        persist_transform_output(
            session,
            transform,
            output_id=output_id,
            pg_table_name="dt_retry_output",
            row_count=9,
        )
        return TransformResult(
            output_datatable_id=output_id,
            pg_table_name="dt_retry_output",
            row_count=9,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform",
        _flaky_execute,
    )
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(
            project,
            transform,
            retry_policy={"max_attempts": 2},
        ),
    ).json()

    started = admin_client.post(f"/api/admin/pipelines/definitions/{definition['id']}/runs")

    assert started.status_code == 202
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=started.json()["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{started.json()['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    _assert_unmapped_tables_noted(body)
    assert body["nodes"][0]["attempt_count"] == 2
    assert body["nodes"][0]["error_samples"][0]["message"] == "transient warehouse timeout"
    assert body["aggregate_counts"]["row_count"] == 9


def test_connector_completion_trigger_chains_downstream_without_resync(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    output_id = _patch_transform_executor(monkeypatch, row_count=5)
    payload = _connector_transform_payload(
        project,
        connector,
        transform,
        triggers=[
            {
                "trigger_key": "after_sync",
                "trigger_type": "connector_completion",
                "display_name": "After connector sync",
                "config": {"connector_id": str(connector.id)},
            }
        ],
    )
    payload["nodes"].append(
        {
            "node_key": "independent_audit",
            "node_type": "transform_run",
            "display_name": "Independent audit",
            "config": {"transform_id": str(transform.id)},
        }
    )
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(payload),
        actor_id=admin_user.id,
    )
    synced_table_id = uuid.uuid4()
    persist_stored_table(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        table_id=synced_table_id,
        display_name="Bitcoin market",
        pg_table_name="dt_synced_bitcoin",
        row_count=1,
    )
    job = IngestionJob(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status="complete",
        total_files=1,
        processed_files=1,
        result_details={
            "coingecko": {"tables": [{"id": str(synced_table_id), "coin_id": "bitcoin", "rows": 1}]}
        },
    )
    db_session.add(job)
    db_session.commit()

    summary = dispatch_pipeline_triggers_for_connector_completion(
        db_session,
        connector_id=connector.id,
        job_id=job.id,
    )
    db_session.commit()

    assert summary.dispatched_runs == 1
    run = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).one()
    _advance_run_for_assertions(
        db_session, project=project, run_id=str(run.id), actor_id=admin_user.id
    )
    assert run.input_fingerprints["start_node_keys"] == ["sync_market"]
    # The output table has no Data Map mapping yet: the run succeeds with a note.
    assert run.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run.aggregate_counts["ontology_unmapped_tables"] >= 1
    assert any(asset["asset_id"] == str(output_id) for asset in run.output_assets)
    nodes = {node.node_key: node for node in run_nodes_for_run(db_session, run.id)}
    assert nodes["sync_market"].status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["sync_market"].attempt_count == 1
    assert nodes["publish_market"].status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["independent_audit"].status == ManagedPipelineRunStatus.SKIPPED.value


def test_stream_trigger_bootstraps_durable_pipeline_run_without_overlap(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Durable market stream",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "capture_market",
                        "node_type": "connector_sync",
                        "display_name": "Capture market stream",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "stream_market",
                        "trigger_type": "stream",
                        "display_name": "Stream market",
                        "config": {
                            "connector_id": str(connector.id),
                            "start_node_keys": ["capture_market"],
                        },
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(ManagedPipelineTrigger.definition_id == definition.id)
    ).one()
    calls: list[dict] = []

    def _start_pipeline_run(session: Session, **kwargs: object) -> ManagedPipelineRun:
        calls.append(dict(kwargs))
        return create_pipeline_run_record(
            session,
            definition=definition,
            run_key=str(kwargs["run_key"]),
            trigger_reason=str(kwargs["trigger_reason"]),
            service_identity=str(kwargs["service_identity"]),
            trigger_id=trigger.id,
            input_fingerprints=dict(kwargs["input_fingerprints"]),
        )

    now = definition.created_at + timedelta(seconds=5)
    first = dispatch_due_pipeline_triggers_with_start(
        db_session,
        start_pipeline_run_fn=_start_pipeline_run,
        now=now,
    )
    second = dispatch_due_pipeline_triggers_with_start(
        db_session,
        start_pipeline_run_fn=_start_pipeline_run,
        now=now + timedelta(seconds=1),
    )

    assert first.dispatched_runs == 1
    assert first.triggers_due == 1
    assert second.dispatched_runs == 0
    db_session.refresh(trigger)
    assert trigger.next_fire_at == now.replace(tzinfo=timezone.utc) + timedelta(seconds=300)
    assert calls[0]["trigger_reason"] == "stream"
    assert calls[0]["service_identity"] == "stream_scheduler"
    assert calls[0]["start_node_keys"] == ["capture_market"]
    run = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).one()
    assert run.run_key == f"stream:{trigger.id}:{now.isoformat()}"
    assert run.input_fingerprints["stream_connector_id"] == str(connector.id)


def test_due_stream_capacity_conflict_defers_retry_without_failure(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from backend.modules.managed_pipelines.service import ManagedPipelineConflictError

    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Backpressured market stream",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "capture_market",
                        "node_type": "connector_sync",
                        "display_name": "Capture market stream",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "stream_market",
                        "trigger_type": "stream",
                        "display_name": "Stream market",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(ManagedPipelineTrigger.definition_id == definition.id)
    ).one()
    now = definition.created_at + timedelta(seconds=5)

    def _capacity_full(*_args: object, **_kwargs: object) -> None:
        raise ManagedPipelineConflictError("project live stream capacity is full")

    with caplog.at_level("INFO", logger="backend.modules.managed_pipelines.dispatch.triggers"):
        summary = dispatch_due_pipeline_triggers_with_start(
            db_session,
            start_pipeline_run_fn=_capacity_full,
            now=now,
        )

    assert summary.dispatched_runs == 0
    assert summary.failed_runs == 0
    db_session.commit()
    db_session.refresh(trigger)
    assert trigger.next_fire_at == now.replace(tzinfo=timezone.utc) + timedelta(
        seconds=STREAM_BACKPRESSURE_RETRY_SECONDS
    )
    assert "dispatch skipped: project live stream capacity is full" in caplog.text
    assert "dispatch failed" not in caplog.text


def test_stream_trigger_skips_bootstrap_while_connector_sync_is_open(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "No overlap market stream",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "capture_market",
                        "node_type": "connector_sync",
                        "display_name": "Capture market stream",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "stream_market",
                        "trigger_type": "stream",
                        "display_name": "Stream market",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    job = IngestionJob(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status="running",
    )
    db_session.add(job)
    db_session.commit()
    calls: list[dict] = []

    summary = dispatch_due_pipeline_triggers_with_start(
        db_session,
        start_pipeline_run_fn=lambda _session, **kwargs: calls.append(dict(kwargs)),
        now=definition.created_at + timedelta(seconds=5),
    )

    assert summary.dispatched_runs == 0
    assert summary.triggers_due == 0
    assert calls == []


def test_stream_trigger_restarts_after_connector_completion(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Restarting market stream",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "capture_market",
                        "node_type": "connector_sync",
                        "display_name": "Capture market stream",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "stream_market",
                        "trigger_type": "stream",
                        "display_name": "Stream market",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(ManagedPipelineTrigger.definition_id == definition.id)
    ).one()
    job = IngestionJob(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status="complete",
        total_files=1,
        processed_files=1,
    )
    db_session.add(job)
    db_session.commit()
    calls: list[dict] = []

    def _start_pipeline_run(session: Session, **kwargs: object) -> ManagedPipelineRun:
        calls.append(dict(kwargs))
        return create_pipeline_run_record(
            session,
            definition=definition,
            run_key=str(kwargs["run_key"]),
            trigger_reason=str(kwargs["trigger_reason"]),
            service_identity=str(kwargs["service_identity"]),
            trigger_id=trigger.id,
            input_fingerprints=dict(kwargs["input_fingerprints"]),
        )

    now = definition.created_at + timedelta(seconds=10)
    first = dispatch_completion_with_start(
        db_session,
        start_pipeline_run_fn=_start_pipeline_run,
        connector_id=connector.id,
        job_id=job.id,
        now=now,
    )
    second = dispatch_completion_with_start(
        db_session,
        start_pipeline_run_fn=_start_pipeline_run,
        connector_id=connector.id,
        job_id=job.id,
        now=now + timedelta(seconds=1),
    )

    assert first.dispatched_runs == 1
    assert second.dispatched_runs == 0
    db_session.refresh(trigger)
    assert trigger.next_fire_at == now.replace(tzinfo=timezone.utc) + timedelta(seconds=300)
    assert calls[0]["trigger_reason"] == "stream"
    assert calls[0]["service_identity"] == "connector_stream"
    run = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).one()
    assert run.run_key == f"stream:{trigger.id}:after:{job.id}"
    assert run.input_fingerprints == {
        "completed_connector_id": str(connector.id),
        "completed_ingestion_job_id": str(job.id),
        "stream_connector_id": str(connector.id),
        "previous_ingestion_job_id": str(job.id),
        "triggered_at": now.isoformat(),
    }


def test_stream_completion_waits_for_sibling_connector_sync(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    sibling_connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="yahoo_finance_live_market_data",
        display_name="Sibling live feed",
        credentials_encrypted=connector.credentials_encrypted,
        status="active",
        config_json={},
    )
    db_session.add(sibling_connector)
    db_session.commit()
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Joined market stream",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "capture_primary",
                        "node_type": "connector_sync",
                        "display_name": "Capture primary stream",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    },
                    {
                        "node_key": "capture_sibling",
                        "node_type": "connector_sync",
                        "display_name": "Capture sibling stream",
                        "config": {
                            "connector_id": str(sibling_connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    },
                    {
                        "node_key": "join_feeds",
                        "node_type": "stream_analytics",
                        "display_name": "Join live feeds",
                        "config": {},
                        "dependencies": [
                            {"node_key": "capture_primary"},
                            {"node_key": "capture_sibling"},
                        ],
                    },
                ],
                "triggers": [
                    {
                        "trigger_key": "stream_primary",
                        "trigger_type": "stream",
                        "display_name": "Stream primary",
                        "config": {"connector_id": str(connector.id)},
                    },
                    {
                        "trigger_key": "stream_sibling",
                        "trigger_type": "stream",
                        "display_name": "Stream sibling",
                        "config": {"connector_id": str(sibling_connector.id)},
                    },
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    completed_job = IngestionJob(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status="complete",
        total_files=1,
        processed_files=1,
    )
    sibling_job = IngestionJob(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        connector_id=sibling_connector.id,
        job_type="connector_sync",
        status="running",
    )
    db_session.add(completed_job)
    db_session.add(sibling_job)
    db_session.commit()
    calls: list[dict] = []

    summary = dispatch_completion_with_start(
        db_session,
        start_pipeline_run_fn=lambda _session, **kwargs: calls.append(dict(kwargs)),
        connector_id=connector.id,
        job_id=completed_job.id,
        now=definition.created_at + timedelta(seconds=10),
    )

    assert summary.dispatched_runs == 0
    assert calls == []


def test_due_stream_batch_rechecks_sibling_connector_sync_before_dispatch(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    sibling_connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="yahoo_finance_live_market_data",
        display_name="Sibling live feed",
        credentials_encrypted=connector.credentials_encrypted,
        status="active",
        config_json={},
    )
    db_session.add(sibling_connector)
    db_session.commit()
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Batched market stream",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "capture_primary",
                        "node_type": "connector_sync",
                        "display_name": "Capture primary stream",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    },
                    {
                        "node_key": "capture_sibling",
                        "node_type": "connector_sync",
                        "display_name": "Capture sibling stream",
                        "config": {
                            "connector_id": str(sibling_connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    },
                    {
                        "node_key": "join_feeds",
                        "node_type": "stream_analytics",
                        "display_name": "Join live feeds",
                        "config": {},
                        "dependencies": [
                            {"node_key": "capture_primary"},
                            {"node_key": "capture_sibling"},
                        ],
                    },
                ],
                "triggers": [
                    {
                        "trigger_key": "stream_primary",
                        "trigger_type": "stream",
                        "display_name": "Stream primary",
                        "config": {"connector_id": str(connector.id)},
                    },
                    {
                        "trigger_key": "stream_sibling",
                        "trigger_type": "stream",
                        "display_name": "Stream sibling",
                        "config": {"connector_id": str(sibling_connector.id)},
                    },
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    calls: list[dict] = []

    def _start_pipeline_run(session: Session, **kwargs: object) -> ManagedPipelineRun:
        calls.append(dict(kwargs))
        stream_connector_id = uuid.UUID(
            str(dict(kwargs["input_fingerprints"])["stream_connector_id"])
        )
        session.add(
            IngestionJob(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                project_id=project.id,
                started_by=admin_user.id,
                connector_id=stream_connector_id,
                job_type="connector_sync",
                status="running",
            )
        )
        session.flush()
        return create_pipeline_run_record(
            session,
            definition=definition,
            run_key=str(kwargs["run_key"]),
            trigger_reason=str(kwargs["trigger_reason"]),
            service_identity=str(kwargs["service_identity"]),
            trigger_id=uuid.UUID(str(kwargs["trigger_id"])),
            input_fingerprints=dict(kwargs["input_fingerprints"]),
        )

    summary = dispatch_due_pipeline_triggers_with_start(
        db_session,
        start_pipeline_run_fn=_start_pipeline_run,
        now=definition.created_at + timedelta(seconds=10),
    )

    assert summary.dispatched_runs == 1
    assert summary.triggers_due == 2
    assert len(calls) == 1


def test_due_stream_triggers_debounce_recent_definition_run(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    sibling_connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Sibling stream",
        connector_type="hyperliquid_market_data",
        credentials_encrypted="encrypted",
        config_json={},
        status="active",
    )
    db_session.add(sibling_connector)
    db_session.commit()
    db_session.refresh(sibling_connector)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Debounced live workflow",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "capture_primary",
                        "node_type": "connector_sync",
                        "display_name": "Capture primary stream",
                        "config": {
                            "connector_id": str(connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    },
                    {
                        "node_key": "capture_sibling",
                        "node_type": "connector_sync",
                        "display_name": "Capture sibling stream",
                        "config": {
                            "connector_id": str(sibling_connector.id),
                            "dispatch_mode": "pipeline",
                        },
                    },
                ],
                "triggers": [
                    {
                        "trigger_key": "stream_primary",
                        "trigger_type": "stream",
                        "display_name": "Stream primary",
                        "config": {"connector_id": str(connector.id)},
                    },
                    {
                        "trigger_key": "stream_sibling",
                        "trigger_type": "stream",
                        "display_name": "Stream sibling",
                        "config": {"connector_id": str(sibling_connector.id)},
                    },
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    now = definition.created_at + timedelta(seconds=20)
    recent_run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=definition.active_version,
        run_key=f"stream:{uuid.uuid4()}",
        trigger_reason="stream",
        service_identity="stream_scheduler",
        status="succeeded",
        created_at=now - timedelta(seconds=2),
        started_at=now - timedelta(seconds=2),
        completed_at=now - timedelta(seconds=1),
    )
    db_session.add(recent_run)
    db_session.commit()

    calls: list[dict] = []

    def _start_pipeline_run(_session: Session, **kwargs: object) -> None:
        calls.append(dict(kwargs))

    summary = dispatch_due_pipeline_triggers_with_start(
        db_session,
        start_pipeline_run_fn=_start_pipeline_run,
        now=now,
    )

    assert summary.dispatched_runs == 0
    assert summary.triggers_due == 0
    assert calls == []


def test_connector_completion_trigger_honors_partial_target_scope(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publish_transform = _create_transform(db_session, project, admin_user)
    audit_transform = _create_transform(
        db_session,
        project,
        admin_user,
        display_name="Audit market facts",
    )
    _patch_transform_executor(monkeypatch, row_count=5)
    payload = _connector_transform_payload(
        project,
        connector,
        publish_transform,
        triggers=[
            {
                "trigger_key": "after_sync",
                "trigger_type": "connector_completion",
                "display_name": "After connector sync",
                "config": {
                    "connector_id": str(connector.id),
                    "target_node_keys": ["publish_market"],
                },
            }
        ],
    )
    payload["nodes"].append(
        {
            "node_key": "audit_market",
            "node_type": "transform_run",
            "display_name": "Audit market facts",
            "config": {"transform_id": str(audit_transform.id)},
        }
    )
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(payload),
        actor_id=admin_user.id,
    )
    job = IngestionJob(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status="complete",
        total_files=1,
        processed_files=1,
    )
    db_session.add(job)
    db_session.commit()

    summary = dispatch_pipeline_triggers_for_connector_completion(
        db_session,
        connector_id=connector.id,
        job_id=job.id,
    )
    db_session.commit()

    assert summary.dispatched_runs == 1
    run = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).one()
    _advance_run_for_assertions(
        db_session, project=project, run_id=str(run.id), actor_id=admin_user.id
    )
    assert run.input_fingerprints["run_scope"] == "partial"
    assert run.input_fingerprints["target_node_keys"] == ["publish_market"]
    nodes = {node.node_key: node for node in run_nodes_for_run(db_session, run.id)}
    assert nodes["sync_market"].status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["publish_market"].status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["audit_market"].status == ManagedPipelineRunStatus.SKIPPED.value


def test_stream_connector_completion_capacity_conflict_is_backpressure_not_failure(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from backend.modules.managed_pipelines.service import ManagedPipelineConflictError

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
                        "trigger_key": "stream_prices",
                        "trigger_type": "stream",
                        "display_name": "Stream prices",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    job = IngestionJob(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status="complete",
        total_files=1,
        processed_files=1,
    )
    db_session.add(job)
    db_session.commit()

    def _capacity_full(*_args: object, **_kwargs: object) -> None:
        raise ManagedPipelineConflictError("project live stream capacity is full")

    now = job.updated_at.replace(tzinfo=timezone.utc) + timedelta(seconds=5)
    with caplog.at_level("INFO", logger="backend.modules.managed_pipelines.dispatch.triggers"):
        summary = dispatch_completion_with_start(
            db_session,
            start_pipeline_run_fn=_capacity_full,
            connector_id=connector.id,
            job_id=job.id,
            now=now,
        )

    assert summary.dispatched_runs == 0
    assert summary.failed_runs == 0
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(ManagedPipelineTrigger.definition_id == definition.id)
    ).one()
    assert trigger.next_fire_at == now + timedelta(seconds=STREAM_BACKPRESSURE_RETRY_SECONDS)
    assert "dispatch skipped: project live stream capacity is full" in caplog.text
    assert "dispatch failed" not in caplog.text


def test_connector_completion_job_must_match_pipeline_scope(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=5)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _connector_transform_payload(
                project,
                connector,
                transform,
                triggers=[
                    {
                        "trigger_key": "after_sync",
                        "trigger_type": "connector_completion",
                        "display_name": "After connector sync",
                        "config": {"connector_id": str(connector.id)},
                    }
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    # Another tenant's project and job are adversarial fixture rows that no
    # tenant-scoped actor may write, so the schema owner seeds them.
    with schema_owner(db_session):
        other_project = Project(
            id=uuid.uuid4(),
            name="Other Project",
            owner_id=admin_user.id,
            tenant_id=uuid.uuid4(),
        )
        db_session.add(other_project)
        db_session.flush()
        job = IngestionJob(
            id=uuid.uuid4(),
            tenant_id=other_project.tenant_id,
            project_id=other_project.id,
            started_by=admin_user.id,
            connector_id=connector.id,
            job_type="connector_sync",
            status="complete",
            total_files=1,
            processed_files=1,
        )
        db_session.add(job)
        db_session.flush()
        job_id = job.id
    db_session.commit()

    summary = dispatch_pipeline_triggers_for_connector_completion(
        db_session,
        connector_id=connector.id,
        job_id=job_id,
    )
    db_session.commit()

    assert summary.dispatched_runs == 1
    run = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).one()
    _advance_run_for_assertions(
        db_session, project=project, run_id=str(run.id), actor_id=admin_user.id
    )
    assert run.status == ManagedPipelineRunStatus.FAILED.value
    nodes = {node.node_key: node for node in run_nodes_for_run(db_session, run.id)}
    assert nodes["sync_market"].status == ManagedPipelineRunStatus.FAILED.value
    assert "outside scope" in nodes["sync_market"].error_samples[0]["message"]
    assert nodes["publish_market"].status == ManagedPipelineRunStatus.SKIPPED.value
