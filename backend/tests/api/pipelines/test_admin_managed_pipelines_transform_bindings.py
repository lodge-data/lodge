"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_transform_binding_copies_cross_project_transform_without_foreign_inputs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    source_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name=f"Source project {uuid.uuid4()}",
        owner_id=admin_user.id,
    )
    db_session.add(source_project)
    db_session.flush()
    source_table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=source_project.id,
        display_name="Foreign source",
        pg_table_name=f"foreign_source_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "name", "type": "TEXT"}],
    )
    db_session.add(source_table)
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=source_project.id,
        display_name="Foreign enrichment",
        kind=TransformKind.SQL.value,
        operation_kind=TransformOperationKind.CODE.value,
        operation_config={},
        source_code="SELECT name FROM people",
        inputs=[
            {
                "kind": AssetKind.DATATABLE.value,
                "id": str(source_table.id),
                "name": "people",
            }
        ],
        created_by=admin_user.id,
    )
    db_session.add(transform)
    db_session.commit()
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Cross-project transform copy shell {uuid.uuid4()}",
            "nodes": [
                {
                    "node_key": "run_enrichment",
                    "node_type": "transform_run",
                    "display_name": "SQL enrichment",
                    "enabled": False,
                    "config": {
                        "transform_kind": "sql",
                        "operation_kind": "code",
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
        },
    )
    assert created.status_code == 201, created.text

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/nodes/run_enrichment/transform-binding",
        json={"transform_id": str(transform.id)},
    )

    assert response.status_code == 200, response.text
    copied_id = uuid.UUID(response.json()["transform"]["id"])
    copied = db_session.get(Transform, copied_id)
    assert copied is not None
    assert copied.project_id == project.id
    assert copied.inputs == [{"kind": AssetKind.DATATABLE.value, "name": "people"}]
    assert copied.operation_config == transform.operation_config
    assert (
        db_session.exec(
            select(AssetEdge).where(
                AssetEdge.upstream_id == transform.id,
                AssetEdge.downstream_id == copied.id,
            )
        ).all()
        == []
    )
    node = next(
        row for row in response.json()["definition"]["nodes"] if row["node_key"] == "run_enrichment"
    )
    assert node["config"]["transform_id"] == str(copied_id)


def test_add_downstream_transform_updates_existing_definition(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(project, transform),
    )
    assert created.status_code == 201, created.text

    response = admin_client.post(
        f"/api/admin/pipelines/connectors/{connector.id}/downstream-transforms",
        json={
            "transform_id": str(transform.id),
            "definition_id": created.json()["id"],
            "published_only": True,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == created.json()["id"]
    assert body["active_version"] == 2
    connector_node = next(node for node in body["nodes"] if node["node_type"] == "connector_sync")
    transform_node = next(node for node in body["nodes"] if node["node_type"] == "transform_run")
    assert connector_node["config"] == {"connector_id": str(connector.id)}
    assert transform_node["config"] == {
        "transform_id": str(transform.id),
        "published_only": True,
    }
    assert any(
        dep["node_key"] == connector_node["node_key"] for dep in transform_node["dependencies"]
    )
    assert any(
        trigger["trigger_type"] == "connector_completion"
        and trigger["config"] == {"connector_id": str(connector.id)}
        for trigger in body["triggers"]
    )


def test_guided_live_market_data_payload_creates_interval_definition(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = {
        "project_id": str(project.id),
        "name": "CoinGecko BTC",
        "description": "Managed live-ish connector polling for market data.",
        "retry_policy": {"max_attempts": 2},
        "freshness_policy": {"max_lag_minutes": 30},
        "nodes": [
            {
                "node_key": "sync_market",
                "node_type": "connector_sync",
                "display_name": "Sync market source",
                "config": {"connector_id": str(connector.id)},
            }
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual run",
                "config": {},
            },
            {
                "trigger_key": "scheduled",
                "trigger_type": "interval",
                "display_name": "Every 15 minutes",
                "config": {"interval_minutes": 15, "jitter_seconds": 30},
            },
            {
                "trigger_key": "after_sync",
                "trigger_type": "connector_completion",
                "display_name": "After connector sync",
                "config": {"connector_id": str(connector.id)},
            },
        ],
    }

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 201, response.text
    body = response.json()
    trigger_types = sorted(trigger["trigger_type"] for trigger in body["triggers"])
    assert trigger_types == ["connector_completion", "interval", "manual"]
    interval_trigger = next(t for t in body["triggers"] if t["trigger_type"] == "interval")
    assert interval_trigger["config"] == {"interval_minutes": 15, "jitter_seconds": 30}
    assert interval_trigger["last_fire_at"] is None
    assert interval_trigger["next_fire_at"] is not None


def test_invalid_edge_is_rejected(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = _definition_payload(project, connector)
    payload["nodes"][0]["dependencies"] = [{"node_key": "missing_upstream"}]

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422
    assert "unknown nodes" in response.json()["detail"]


def test_invalid_edge_policy_is_rejected(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = _definition_payload(project, connector)
    payload["nodes"].append(
        {
            "node_key": "publish_market",
            "node_type": "connector_sync",
            "display_name": "Publish market feed",
            "config": {"connector_id": str(connector.id)},
            "dependencies": [{"node_key": "sync_market", "on_failure": "shrug"}],
        }
    )

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422
    assert "dependency on_failure" in response.json()["detail"]


def test_bad_node_config_is_rejected(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = _definition_payload(project, connector)
    payload["nodes"][0]["config"] = {
        "connector_id": str(connector.id),
        "freeform_script": "do-anything",
    }

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422
    assert "unsupported config keys" in response.json()["detail"]


def test_transform_downstream_policy_config_is_validated(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    payload = _transform_only_payload(project, transform)
    payload["nodes"][0]["config"]["downstream_policy"] = "surprise"

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422
    assert "downstream_policy" in response.json()["detail"]


def test_operation_overrides_are_rejected_on_definition_create(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    payload = _connector_transform_payload(project, connector, transform)
    payload["nodes"][1]["config"]["operation_config_overrides"] = {
        "refresh_policy": "missing_only",
    }

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422
    assert "operation_config_overrides were removed" in response.json()["detail"]


def test_empty_operation_overrides_are_dropped_on_definition_create(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    payload = _connector_transform_payload(project, connector, transform)
    payload["nodes"][1]["config"]["operation_config_overrides"] = {}

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 201, response.text
    transform_node = next(
        node for node in response.json()["nodes"] if node["node_type"] == "transform_run"
    )
    assert "operation_config_overrides" not in transform_node["config"]


def test_attach_downstream_transform_rejects_operation_overrides(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(project, transform),
    )
    assert created.status_code == 201, created.text

    response = admin_client.post(
        f"/api/admin/pipelines/connectors/{connector.id}/downstream-transforms",
        json={
            "transform_id": str(transform.id),
            "definition_id": created.json()["id"],
            "operation_config_overrides": {
                "refresh_policy": "refresh",
            },
        },
    )

    assert response.status_code == 422
    assert "operation_config_overrides were removed" in response.json()["detail"]


def test_cross_project_node_reference_is_rejected(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    connector: ConnectorConfig,
) -> None:
    other_project = Project(
        id=uuid.uuid4(),
        name="Other Project",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    other_connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=other_project.id,
        connector_type="google_drive",
        display_name="Other Drive",
        credentials_encrypted=encrypt_credentials({"refresh_token": "fake-other-token"}),
        config_json={},
    )
    db_session.add(other_connector)
    db_session.commit()

    payload = _definition_payload(project, connector)
    payload["nodes"][0]["config"] = {"connector_id": str(other_connector.id)}

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422
    assert "different project" in response.json()["detail"]
