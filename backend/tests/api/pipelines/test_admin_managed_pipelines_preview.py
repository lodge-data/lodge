"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_run_preview_explains_manual_connector_then_transform(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_connector_transform_payload(project, connector, transform),
    ).json()

    response = admin_client.post(f"/api/admin/pipelines/definitions/{definition['id']}/run-preview")

    assert response.status_code == 200
    by_key = {node["node_key"]: node for node in response.json()["nodes"]}
    assert by_key["sync_market"]["status"] == "will_dispatch_async"
    assert by_key["publish_market"]["status"] == "will_run_after_dependencies"
    assert by_key["publish_market"]["dependencies"] == [
        {
            "node_key": "sync_market",
            "status": "will_dispatch_async",
            "required": True,
            "on_failure": "stop_downstream",
        }
    ]


def test_run_preview_connector_completion_satisfies_upstream_without_resync(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_connector_transform_payload(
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
        ),
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/run-preview",
        json={"trigger_key": "after_sync"},
    )

    assert response.status_code == 200
    by_key = {node["node_key"]: node for node in response.json()["nodes"]}
    assert response.json()["trigger"]["trigger_type"] == "connector_completion"
    assert by_key["sync_market"]["status"] == "satisfied_by_trigger"
    assert by_key["publish_market"]["status"] == "will_run"


def test_run_preview_upstream_materialization_trigger_satisfies_matching_asset(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(
            project,
            transform,
            triggers=[
                {
                    "trigger_key": "after_transform_asset",
                    "trigger_type": "upstream_materialization",
                    "display_name": "After transform asset",
                    "config": {
                        "asset_kind": AssetKind.TRANSFORM.value,
                        "asset_id": str(transform.id),
                    },
                }
            ],
        ),
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/run-preview",
        json={"trigger_key": "after_transform_asset"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["trigger"]["trigger_type"] == "upstream_materialization"
    assert body["nodes"][0]["status"] == "satisfied_by_trigger"


def test_run_preview_optional_skipped_dependency_does_not_block_downstream(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    payload = _connector_transform_payload(project, connector, transform)
    payload["nodes"][0]["enabled"] = False
    payload["nodes"][1]["dependencies"] = [
        {
            "node_key": "sync_market",
            "required": False,
            "on_failure": "continue",
        }
    ]
    definition = admin_client.post("/api/admin/pipelines/definitions", json=payload).json()

    response = admin_client.post(f"/api/admin/pipelines/definitions/{definition['id']}/run-preview")

    assert response.status_code == 200
    by_key = {node["node_key"]: node for node in response.json()["nodes"]}
    assert by_key["sync_market"]["status"] == "skipped"
    assert by_key["publish_market"]["status"] == "will_run"


def test_run_preview_bad_trigger_key_is_rejected(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_connector_transform_payload(project, connector, transform),
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/run-preview",
        json={"trigger_key": "missing"},
    )

    assert response.status_code == 404
    assert "trigger" in response.json()["detail"]
