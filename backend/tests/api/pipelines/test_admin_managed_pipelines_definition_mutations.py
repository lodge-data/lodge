"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineDefinition
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_create_run_and_patch_empty_pipeline(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    create_response = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Blank canvas {uuid.uuid4()}",
            "description": "Start from an empty canvas.",
            "nodes": [],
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
    assert create_response.status_code == 201, create_response.text
    created = create_response.json()
    assert created["nodes"] == []

    run_response = admin_client.post(
        f"/api/admin/pipelines/definitions/{created['id']}/runs",
        json={"trigger_key": "manual"},
    )
    assert run_response.status_code == 202, run_response.text
    run = run_response.json()
    assert run["nodes"] == []
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=run["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{run['id']}")
    assert detail.status_code == 200, detail.text
    run = detail.json()
    assert run["status"] == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run["nodes"] == []
    assert run["aggregate_counts"]["nodes_total"] == 0

    populated = admin_client.patch(
        f"/api/admin/pipelines/definitions/{created['id']}",
        json={
            "nodes": [
                {
                    "node_key": "configure_transform",
                    "node_type": "transform_run",
                    "display_name": "Configure transform",
                    "config": {},
                    "enabled": False,
                },
                {
                    "node_key": "sync_market",
                    "node_type": "connector_sync",
                    "display_name": "Sync market feed",
                    "config": {
                        "connector_id": str(connector.id),
                        "dispatch_mode": "pipeline",
                    },
                },
            ]
        },
    )
    assert populated.status_code == 200, populated.text
    populated_nodes = populated.json()["nodes"]
    assert [node["node_key"] for node in populated_nodes] == [
        "configure_transform",
        "sync_market",
    ]
    assert populated_nodes[0]["enabled"] is False

    invalid_enabled_shell = admin_client.patch(
        f"/api/admin/pipelines/definitions/{created['id']}",
        json={
            "nodes": [
                {
                    "node_key": "sync_market",
                    "node_type": "connector_sync",
                    "display_name": "Sync market feed",
                    "config": {
                        "connector_id": str(connector.id),
                        "dispatch_mode": "pipeline",
                    },
                },
                {
                    "node_key": "sync_configure_connector_2",
                    "node_type": "connector_sync",
                    "display_name": "Configure connector",
                    "config": {"upstream_node_keys": ["sync_market"]},
                    "dependencies": [{"node_key": "sync_market"}],
                    "enabled": True,
                },
            ]
        },
    )
    assert invalid_enabled_shell.status_code == 422, invalid_enabled_shell.text
    assert "missing required config keys" in invalid_enabled_shell.text

    emptied = admin_client.patch(
        f"/api/admin/pipelines/definitions/{created['id']}",
        json={"nodes": []},
    )
    assert emptied.status_code == 200, emptied.text
    assert emptied.json()["nodes"] == []


def test_patch_prunes_retired_ontology_nodes(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Retired node cleanup {uuid.uuid4()}",
            "nodes": [],
            "triggers": [],
        },
    )
    assert created.status_code == 201, created.text
    definition = created.json()

    patched = admin_client.patch(
        f"/api/admin/pipelines/definitions/{definition['id']}",
        json={
            "nodes": [
                {
                    "node_key": "sync_market",
                    "node_type": "connector_sync",
                    "display_name": "Sync market feed",
                    "config": {
                        "connector_id": str(connector.id),
                        "dispatch_mode": "pipeline",
                    },
                },
                {
                    "node_key": "entity_resolution_entity",
                    "node_type": "entity_resolution_run",
                    "display_name": "Old resolution step",
                    "config": {"entity_type_name": "person"},
                },
                {
                    "node_key": "publish",
                    "node_type": "transform_run",
                    "display_name": "Publish",
                    "config": {},
                    "enabled": False,
                    "dependencies": [{"node_key": "entity_resolution_entity"}],
                },
            ]
        },
    )

    assert patched.status_code == 200, patched.text
    nodes = patched.json()["nodes"]
    by_key = {node["node_key"]: node for node in nodes}
    assert set(by_key) == {"sync_market", "publish"}
    assert by_key["publish"]["dependencies"] == []


def test_add_downstream_transform_requires_an_existing_pipeline(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)

    response = admin_client.post(
        f"/api/admin/pipelines/connectors/{connector.id}/downstream-transforms",
        json={"transform_id": str(transform.id)},
    )

    assert response.status_code == 422, response.text
    assert db_session.exec(select(ManagedPipelineDefinition)).all() == []


def test_connections_have_no_base_pipeline_route(
    admin_client: TestClient,
    db_session: Session,
    connector: ConnectorConfig,
) -> None:
    response = admin_client.post(f"/api/admin/pipelines/connectors/{connector.id}/base")

    assert response.status_code in {404, 405}, response.text
    assert db_session.exec(select(ManagedPipelineDefinition)).all() == []


def test_connector_binding_rejects_wrong_typed_node(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Connector shell {uuid.uuid4()}",
            "nodes": [
                {
                    "node_key": "sync_firecrawl",
                    "node_type": "connector_sync",
                    "display_name": "Firecrawl",
                    "enabled": False,
                    "config": {
                        "connector_type": "firecrawl",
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
        },
    )
    assert created.status_code == 201, created.text

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/nodes/sync_firecrawl/connector-binding",
        json={"connector_id": str(connector.id)},
    )

    assert response.status_code == 422, response.text
    assert "expects connector_type='firecrawl'" in response.text


def _drive_shell_definition(admin_client: TestClient, project: Project) -> str:
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Drive shell {uuid.uuid4()}",
            "nodes": [
                {
                    "node_key": "sync_google_drive",
                    "node_type": "connector_sync",
                    "display_name": "Google Drive",
                    "enabled": False,
                    "config": {
                        "connector_type": "google_drive",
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
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _bound_connector_config(body: dict[str, Any]) -> dict[str, Any]:
    node = next(n for n in body["definition"]["nodes"] if n["node_key"] == "sync_google_drive")
    return node["config"]["connector_config"]


@pytest.mark.parametrize("client_sends_connection_settings", [False, True])
def test_binding_an_existing_connection_drops_connection_level_settings(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    client_sends_connection_settings: bool,
) -> None:
    """A connection whose picked folders carry display labels binds to a step.

    ``resource_labels`` is connection-level metadata the Drive spec does not
    declare. Copying it onto the step failed validation, and the route let
    that escape as a 500.
    """

    connector.config_json = {
        "folder_ids": ["folder-athletics"],
        "resource_labels": {"folder-athletics": "athletics-demo"},
    }
    db_session.add(connector)
    db_session.commit()
    definition_id = _drive_shell_definition(admin_client, project)
    payload: dict[str, Any] = {"connector_id": str(connector.id)}
    if client_sends_connection_settings:
        payload["connector_config"] = dict(connector.config_json)

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition_id}/nodes/sync_google_drive/connector-binding",
        json=payload,
    )

    assert response.status_code == 200, response.text
    assert _bound_connector_config(response.json()) == {"folder_ids": ["folder-athletics"]}


def test_binding_with_invalid_step_settings_is_a_client_error(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    definition_id = _drive_shell_definition(admin_client, project)

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition_id}/nodes/sync_google_drive/connector-binding",
        json={"connector_id": str(connector.id), "connector_config": {"folder_ids": "not-a-list"}},
    )

    assert response.status_code == 422, response.text


def test_transform_binding_rejects_wrong_typed_node(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Transform shell {uuid.uuid4()}",
            "nodes": [
                {
                    "node_key": "run_python_step",
                    "node_type": "transform_run",
                    "display_name": "Python step",
                    "enabled": False,
                    "config": {
                        "transform_kind": "python",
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
        f"/api/admin/pipelines/definitions/{created.json()['id']}/nodes/run_python_step/transform-binding",
        json={"transform_id": str(transform.id)},
    )

    assert response.status_code == 422, response.text
    assert "expects transform_kind='python'" in response.text


def test_transform_binding_copies_transform_into_pipeline_node(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Transform copy shell {uuid.uuid4()}",
            "nodes": [
                {
                    "node_key": "run_sql",
                    "node_type": "transform_run",
                    "display_name": "SQL",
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
        f"/api/admin/pipelines/definitions/{created.json()['id']}/nodes/run_sql/transform-binding",
        json={"transform_id": str(transform.id)},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    copied_id = uuid.UUID(body["transform"]["id"])
    assert copied_id != transform.id
    assert body["transform"]["project_id"] == str(project.id)
    assert body["transform"]["display_name"] == f"{transform.display_name} copy"
    node = next(row for row in body["definition"]["nodes"] if row["node_key"] == "run_sql")
    assert node["enabled"] is True
    assert node["config"]["transform_id"] == str(copied_id)
    assert node["config"]["transform_kind"] == TransformKind.SQL.value
    copied = db_session.get(Transform, copied_id)
    assert copied is not None
    assert copied.project_id == project.id
    assert copied.tenant_id == project.tenant_id
    snapshot = db_session.exec(
        select(AssetVersion).where(
            AssetVersion.asset_kind == AssetKind.TRANSFORM.value,
            AssetVersion.asset_id == copied_id,
            AssetVersion.label == "copied",
        )
    ).one_or_none()
    assert snapshot is not None
    edge = db_session.exec(
        select(AssetEdge).where(
            AssetEdge.upstream_kind == AssetKind.TRANSFORM.value,
            AssetEdge.upstream_id == transform.id,
            AssetEdge.downstream_kind == AssetKind.TRANSFORM.value,
            AssetEdge.downstream_id == copied_id,
            AssetEdge.edge_type == "derived_from",
        )
    ).one_or_none()
    assert edge is not None


def test_purge_node_outputs_deletes_assets_and_clears_refs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    """Purging a node deletes its recorded datatable/document outputs, recovers
    orphan documents a failed run never recorded (matched by provenance
    metadata), clears the node's output_asset references, and never reaches
    across project boundaries."""
    from backend.models.documents.documents import Document
    from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode

    create_response = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_definition_payload(project, connector),
    )
    assert create_response.status_code == 201, create_response.text
    definition_id = uuid.UUID(create_response.json()["id"])
    node_key = "ingest_docs"

    # Recorded output: a datatable + a document the node registered in
    # output_assets (the document carries no provenance metadata, so it is only
    # reachable via the recorded reference).
    table = _datatable(db_session, project, name="ingested rows", columns=_columns("a", "b"))
    recorded_doc = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Recorded source",
        source_path="s3://bucket/recorded.txt",
    )
    # Orphan output: a document the node created but a failed run never recorded
    # in output_assets. Only its provenance metadata ties it back to the node.
    orphan_doc = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Orphan from failed run",
        source_path="s3://bucket/orphan.txt",
        extra_metadata={
            "managed_pipeline_definition_id": str(definition_id),
            "managed_pipeline_node_key": node_key,
        },
    )
    # A datatable in another project that shares nothing must survive the purge.
    other_project_table = _datatable(db_session, project, name="bystander", columns=_columns("x"))
    db_session.add(recorded_doc)
    db_session.add(orphan_doc)
    db_session.commit()
    db_session.refresh(recorded_doc)
    db_session.refresh(orphan_doc)

    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        definition_id=definition_id,
        project_id=project.id,
        run_key=f"run-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)
    run_node = ManagedPipelineRunNode(
        run_id=run.id,
        definition_id=definition_id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        node_key=node_key,
        node_type="function_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {"asset_kind": AssetKind.DATATABLE.value, "asset_id": str(table.id)},
            {"asset_kind": AssetKind.DOCUMENT.value, "asset_id": str(recorded_doc.id)},
        ],
    )
    db_session.add(run_node)
    db_session.commit()
    run_node_id = run_node.id
    table_id = table.id
    recorded_doc_id = recorded_doc.id
    orphan_doc_id = orphan_doc.id
    bystander_table_id = other_project_table.id

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition_id}/nodes/{node_key}/purge-outputs"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["datatables_deleted"] == 1
    assert body["documents_deleted"] == 2  # recorded reference + orphan-by-provenance

    db_session.expire_all()
    assert db_session.get(DataTable, table_id) is None
    assert db_session.get(Document, recorded_doc_id) is None
    assert db_session.get(Document, orphan_doc_id) is None
    # The unrelated table is untouched.
    assert db_session.get(DataTable, bystander_table_id) is not None
    # The node survives; only its output references are cleared.
    refreshed_node = db_session.get(ManagedPipelineRunNode, run_node_id)
    assert refreshed_node is not None
    assert refreshed_node.output_assets == []
