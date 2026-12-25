"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]


def test_manual_run_observes_recent_connector_sync_then_transforms(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A manual pipeline run sees the connector's most-recent IngestionJob,
    marks the connector_sync node SUCCEEDED, and proceeds to the transform.
    This is the observe-only flow -- the pipeline does NOT dispatch a sync."""
    transform = _create_transform(db_session, project, admin_user)
    _seed_connector_job(db_session, project=project, connector=connector, admin_user=admin_user)
    output_id = _patch_transform_executor(monkeypatch, row_count=7)

    payload = _connector_transform_payload(project, connector, transform)
    payload["nodes"][0]["config"]["dispatch_mode"] = "observe"
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=payload,
    ).json()

    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"run_key": "manual:connector-transform"},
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
    # Observed sync is already complete, so the connector_sync node moves
    # straight to SUCCEEDED on dispatch and the downstream transform runs
    # in the same advance pass -- no second advance needed.
    _assert_unmapped_tables_noted(body)
    assert body["aggregate_counts"]["row_count"] == 7
    assert body["aggregate_counts"]["processed_files"] == 2
    assert any(asset["asset_id"] == str(output_id) for asset in body["output_assets"])
    node_statuses = {node["node_key"]: node["status"] for node in body["nodes"]}
    assert node_statuses == {
        "sync_market": ManagedPipelineRunStatus.SUCCEEDED.value,
        "publish_market": ManagedPipelineRunStatus.SUCCEEDED.value,
    }


def test_manual_run_skips_connector_sync_when_no_job_exists(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    """If a connector has never synced, the connector_sync node is SKIPPED
    with a clear reason. The pipeline doesn't fall over -- the freshness
    policy is the surface where 'no upstream data' becomes visible."""
    transform = _create_transform(db_session, project, admin_user)
    payload = _connector_transform_payload(project, connector, transform)
    payload["nodes"][0]["config"]["dispatch_mode"] = "observe"
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=payload,
    ).json()

    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"run_key": "manual:no-prior-sync"},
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
    sync_node = next(node for node in body["nodes"] if node["node_key"] == "sync_market")
    assert sync_node["status"] == ManagedPipelineRunStatus.SKIPPED.value
    assert "no upstream connector sync" in (sync_node["skipped_reason"] or "")


def test_manual_run_observes_in_flight_sync_as_running(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    """If an IngestionJob is still pending or running, the connector_sync
    node is RUNNING; the reconcile pass will mark it terminal when the
    upstream job finishes."""
    _seed_connector_job(
        db_session,
        project=project,
        connector=connector,
        admin_user=admin_user,
        status="running",
    )
    transform = _create_transform(db_session, project, admin_user)

    payload = _connector_transform_payload(project, connector, transform)
    payload["nodes"][0]["config"]["dispatch_mode"] = "observe"
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=payload,
    ).json()
    started = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"run_key": "manual:in-flight"},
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
    sync_node = next(node for node in body["nodes"] if node["node_key"] == "sync_market")
    assert sync_node["status"] == ManagedPipelineRunStatus.RUNNING.value


def test_definition_with_connector_sync_requires_connector_completion_trigger(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    """A connector_sync node without a matching connector_completion trigger
    is rejected at save time. Without one, the pipeline only runs on manual
    triggers and downstream nodes never see fresh data automatically."""
    payload = _definition_payload(project, connector)
    payload["triggers"] = [
        t for t in payload["triggers"] if t["trigger_type"] != "connector_completion"
    ]

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422, response.text
    assert "connector_completion" in response.text


def test_pipeline_dispatched_connector_does_not_require_completion_trigger(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = _definition_payload(project, connector)
    payload["nodes"][0]["config"] = {
        "connector_id": str(connector.id),
        "dispatch_mode": "pipeline",
    }
    payload["triggers"] = [
        trigger
        for trigger in payload["triggers"]
        if trigger["trigger_type"] != "connector_completion"
    ]

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 201, response.text


def test_downstream_connector_rejects_duplicate_runtime_config_fields(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    payload = {
        "project_id": str(project.id),
        "name": f"Duplicate connector bindings {uuid.uuid4()}",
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
                        },
                        {
                            "upstream_node_key": "make_queries",
                            "asset_kind": "datatable",
                            "config_field": "seed_datatable_id",
                        },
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

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422, response.text
    assert "duplicate config_field" in response.text


def test_downstream_connector_can_be_wait_only_without_datatable_inputs(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = {
        "project_id": str(project.id),
        "name": f"Wait-only connector edge {uuid.uuid4()}",
        "status": "active",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "sync_contacts",
                "node_type": "connector_sync",
                "display_name": "Sync contacts",
                "config": {
                    "connector_id": str(connector.id),
                    "dispatch_mode": "pipeline",
                },
            },
            {
                "node_key": "sync_icloud_contacts",
                "node_type": "connector_sync",
                "display_name": "Sync iCloud Contacts",
                "config": {
                    "connector_id": str(connector.id),
                    "dispatch_mode": "pipeline",
                    "upstream_node_keys": ["sync_contacts"],
                },
                "dependencies": [{"node_key": "sync_contacts"}],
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

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 201, response.text
    created = response.json()
    downstream = next(
        node for node in created["nodes"] if node["node_key"] == "sync_icloud_contacts"
    )
    assert downstream["config"]["upstream_node_keys"] == ["sync_contacts"]
    assert downstream["dependencies"] == [
        {
            "node_key": "sync_contacts",
            "required": True,
            "on_failure": "stop_downstream",
            "include_upstream": False,
        }
    ]


def test_pipeline_connector_node_accepts_matching_type_hint(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = {
        "project_id": str(project.id),
        "name": f"Typed connector node {uuid.uuid4()}",
        "status": "active",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "sync_typed",
                "node_type": "connector_sync",
                "display_name": "Sync typed connector",
                "config": {
                    "connector_id": str(connector.id),
                    "connector_type": connector.connector_type,
                    "dispatch_mode": "pipeline",
                },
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

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 201, response.text
    assert response.json()["nodes"][0]["config"]["connector_type"] == connector.connector_type


def test_pipeline_connector_node_rejects_mismatched_type_hint(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = {
        "project_id": str(project.id),
        "name": f"Wrong typed connector node {uuid.uuid4()}",
        "status": "active",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "sync_typed",
                "node_type": "connector_sync",
                "display_name": "Sync typed connector",
                "config": {
                    "connector_id": str(connector.id),
                    "connector_type": "not_the_connector_type",
                    "dispatch_mode": "pipeline",
                },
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

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422, response.text
    assert "connector_type must match" in response.text


def test_downstream_duplicate_connector_reuses_upstream_job(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched: list[uuid.UUID] = []

    def _fake_lock(_connector_id: uuid.UUID) -> bool:
        return True

    def _fake_dispatch(
        session: Session,
        connector_config: ConnectorConfig,
        *,
        started_by: uuid.UUID | None = None,
        config_overrides: dict[str, Any] | None = None,
        dispatch_context: dict[str, Any] | None = None,
        background: bool = False,
        job_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        assert background is False
        job = IngestionJob(
            id=job_id or uuid.uuid4(),
            tenant_id=None,
            project_id=project.id,
            started_by=started_by or admin_user.id,
            connector_id=connector_config.id,
            job_type="connector_sync",
            status="complete",
            total_files=1,
            processed_files=1,
            result_details={},
        )
        session.add(job)
        session.flush()
        dispatched.append(job.id)
        return job.id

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
        "name": f"Duplicate connector reuse {uuid.uuid4()}",
        "status": "active",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "sync_contacts",
                "node_type": "connector_sync",
                "display_name": "Sync contacts",
                "config": {
                    "connector_id": str(connector.id),
                    "connector_type": connector.connector_type,
                    "dispatch_mode": "pipeline",
                },
            },
            {
                "node_key": "sync_contacts_again",
                "node_type": "connector_sync",
                "display_name": "Sync contacts again",
                "config": {
                    "connector_id": str(connector.id),
                    "connector_type": connector.connector_type,
                    "dispatch_mode": "pipeline",
                    "upstream_node_keys": ["sync_contacts"],
                },
                "dependencies": [{"node_key": "sync_contacts"}],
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
        json={"run_key": f"manual:duplicate-connector-reuse:{uuid.uuid4()}"},
    )
    assert started.status_code == 202, started.text
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=started.json()["id"],
        actor_id=admin_user.id,
    )
    assert len(dispatched) == 1

    advanced = advance_pipeline_run(
        db_session,
        project=project,
        run_id=uuid.UUID(started.json()["id"]),
        actor_id=admin_user.id,
    )
    db_session.refresh(advanced)
    nodes = {node.node_key: node for node in run_nodes_for_run(db_session, advanced.id)}

    assert advanced.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["sync_contacts"].status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["sync_contacts_again"].status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert len(dispatched) == 1
    assert nodes["sync_contacts_again"].output_assets[0]["asset_id"] == str(dispatched[0])
