"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]


def test_manual_run_key_is_idempotent(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=3)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(project, transform),
    ).json()

    first = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"run_key": "manual:same-key"},
    )
    second = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"run_key": "manual:same-key"},
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert second.json()["id"] == first.json()["id"]
    runs = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.run_key == "manual:same-key")
    ).all()
    assert len(runs) == 1


def test_manual_run_rejects_worker_only_completion_fingerprints(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=3)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(project, transform),
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={
            "input_fingerprints": {
                "completed_connector_id": str(uuid.uuid4()),
                "completed_ingestion_job_id": str(uuid.uuid4()),
            }
        },
    )

    assert response.status_code == 422
    assert "worker-only" in response.json()["detail"]


def test_manual_run_rejects_a_caller_supplied_test_scenario_fingerprint(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A test scenario carries node_fixtures, which SUBSTITUTE a node's output
    instead of executing it. Accepting one from the request body would let a
    caller skip a governed node on a live run and inject rows of their own
    choosing into the downstream governed operations. It is server-set only,
    resolved from a saved scenario through test_case_id.
    """
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=3)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(project, transform),
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={
            "input_fingerprints": {
                "test_scenario": {
                    "id": "forged",
                    "node_fixtures": {"run_transform": {"rows": [{"anything": 1}]}},
                }
            }
        },
    )

    assert response.status_code == 422
    assert "worker-only" in response.json()["detail"]


def test_backfill_request_starts_full_pipeline_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=11)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(project, transform),
    ).json()
    window_start = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
    window_end = datetime(2026, 5, 7, 0, 0, tzinfo=timezone.utc)

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/backfills",
        json={
            "reason": "Replay customer onboarding fixture",
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
        },
    )

    assert response.status_code == 202
    body = response.json()
    assert body["reason"] == "Replay customer onboarding fixture"
    assert body["target_node_keys"] == []
    assert body["blast_radius"]["mode"] == "full_pipeline"
    assert body["blast_radius"]["node_count"] == 1
    assert body["run_id"]

    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=body["run_id"],
        actor_id=admin_user.id,
    )
    refreshed = admin_client.get(f"/api/admin/pipelines/backfills/{body['id']}")
    assert refreshed.status_code == 200, refreshed.text
    # The transform's new table is not on the Data Map yet, which is a note, not a block.
    assert refreshed.json()["status"] == "succeeded"

    run = db_session.get(ManagedPipelineRun, uuid.UUID(body["run_id"]))
    assert run is not None
    assert run.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run.aggregate_counts["ontology_unmapped_tables"] == 1
    assert run.trigger_reason == "backfill"
    assert run.input_fingerprints["backfill_id"] == body["id"]
    assert run.input_fingerprints["window_start"] == window_start.isoformat()
    assert run.input_fingerprints["window_end"] == window_end.isoformat()
    assert run.aggregate_counts["row_count"] == 11

    listed = admin_client.get(f"/api/admin/pipelines/definitions/{definition['id']}/backfills")
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == body["id"]

    stored = db_session.exec(
        select(ManagedPipelineBackfill).where(ManagedPipelineBackfill.id == uuid.UUID(body["id"]))
    ).one()
    assert stored.run_id == run.id


def test_backfill_request_rejects_inverted_window(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=3)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(project, transform),
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/backfills",
        json={
            "window_start": datetime(2026, 5, 7, tzinfo=timezone.utc).isoformat(),
            "window_end": datetime(2026, 5, 1, tzinfo=timezone.utc).isoformat(),
        },
    )

    assert response.status_code == 422
    assert "window_start" in response.json()["detail"]

    mixed_timezone_response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/backfills",
        json={
            "window_start": datetime(2026, 5, 7, tzinfo=timezone.utc).isoformat(),
            "window_end": datetime(2026, 5, 1).isoformat(),
        },
    )

    assert mixed_timezone_response.status_code == 422
    assert "window_start" in mixed_timezone_response.json()["detail"]


def test_manual_run_cannot_target_non_manual_trigger(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=3)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(
            project,
            transform,
            triggers=[
                {
                    "trigger_key": "every_five",
                    "trigger_type": "interval",
                    "display_name": "Every five minutes",
                    "config": {"interval_minutes": 5},
                }
            ],
        ),
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"trigger_key": "every_five"},
    )

    assert response.status_code == 422
    assert "manual or stream triggers" in response.json()["detail"]


def test_interval_trigger_dispatches_due_pipeline_and_advances_next_fire(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    _patch_transform_executor(monkeypatch, row_count=4)
    due_at = "2026-05-07T10:00:00Z"
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _transform_only_payload(
                project,
                transform,
                triggers=[
                    {
                        "trigger_key": "every_five",
                        "trigger_type": "interval",
                        "display_name": "Every five minutes",
                        "config": {"interval_minutes": 5},
                        "next_fire_at": due_at,
                    }
                ],
            )
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    now = definition.created_at.replace(year=2026, month=5, day=7, hour=10, minute=0, second=1)

    summary = as_pipeline_worker(dispatch_due_pipeline_triggers)(db_session, now=now)
    db_session.commit()

    assert summary.dispatched_runs == 1
    run = db_session.exec(
        select(ManagedPipelineRun).where(ManagedPipelineRun.definition_id == definition.id)
    ).one()
    assert run.run_key.startswith("scheduled:")
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(ManagedPipelineTrigger.definition_id == definition.id)
    ).one()
    assert trigger.next_fire_at is not None and trigger.next_fire_at > now
    # The scheduler only queues the run; a worker advances it.
    assert run.status == ManagedPipelineRunStatus.PENDING.value
    _advance_run_for_assertions(
        db_session, project=project, run_id=str(run.id), actor_id=admin_user.id
    )
    db_session.refresh(run)
    assert run.status == ManagedPipelineRunStatus.SUCCEEDED.value
    events = db_session.exec(
        select(ManagedPipelineRunEvent)
        .where(ManagedPipelineRunEvent.run_id == run.id)
        .order_by(col(ManagedPipelineRunEvent.emitted_at))
    ).all()
    assert {event.kind for event in events} >= {"run.started", "run.succeeded"}
    assert all(event.created_at is not None for event in events)
    assert all(event.updated_at is not None for event in events)
