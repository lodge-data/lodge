"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

from backend.models.events.domain_events import DomainEvent
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]


def test_run_records_pin_definition_version_and_are_not_mutable_via_api(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _definition_payload(project, connector)
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    db_session.refresh(definition)
    run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="manual:first",
        trigger_reason="manual",
        actor_id=admin_user.id,
        input_fingerprints={"connector": "sha256:abc"},
    )
    db_session.commit()
    db_session.refresh(run)

    patched = admin_client.patch(
        f"/api/admin/pipelines/definitions/{definition.id}",
        json={"name": "Updated after run"},
    )
    assert patched.status_code == 200
    assert patched.json()["active_version"] == 2

    read_run = admin_client.get(f"/api/admin/pipelines/runs/{run.id}")
    assert read_run.status_code == 200
    body = read_run.json()
    assert body["definition_version"] == 1
    assert body["input_fingerprints"] == {"connector": "sha256:abc"}
    assert [node["node_key"] for node in body["nodes"]] == ["sync_market"]

    duplicate = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="manual:first",
        trigger_reason="manual",
        actor_id=admin_user.id,
    )
    assert duplicate.id == run.id

    assert admin_client.patch(f"/api/admin/pipelines/runs/{run.id}", json={}).status_code == 405
    assert admin_client.delete(f"/api/admin/pipelines/runs/{run.id}").status_code == 405


def test_partial_run_record_skips_nodes_outside_target_upstream_closure(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    publish_transform = _create_transform(db_session, project, admin_user)
    sibling_transform = _create_transform(
        db_session,
        project,
        admin_user,
        display_name="Audit market facts",
    )
    payload = _connector_transform_payload(project, connector, publish_transform)
    payload["nodes"].append(
        {
            "node_key": "audit_market",
            "node_type": "transform_run",
            "display_name": "Audit market facts",
            "config": {"transform_id": str(sibling_transform.id)},
        }
    )
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(payload),
        actor_id=admin_user.id,
    )
    db_session.commit()

    run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="manual:partial-publish",
        trigger_reason="manual",
        actor_id=admin_user.id,
        target_node_keys=["publish_market"],
    )
    db_session.commit()

    assert run.input_fingerprints["run_scope"] == "partial"
    assert run.input_fingerprints["target_node_keys"] == ["publish_market"]
    nodes = {node.node_key: node for node in run_nodes_for_run(db_session, run.id)}
    assert nodes["sync_market"].status == ManagedPipelineRunStatus.PENDING.value
    assert nodes["publish_market"].status == ManagedPipelineRunStatus.PENDING.value
    assert nodes["audit_market"].status == ManagedPipelineRunStatus.SKIPPED.value
    assert nodes["audit_market"].skipped_reason == "outside partial run scope"


def test_manual_partial_run_executes_target_upstream_closure(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare_transform = _create_transform(
        db_session,
        project,
        admin_user,
        display_name="Prepare market facts",
    )
    publish_transform = _create_transform(db_session, project, admin_user)
    audit_transform = _create_transform(
        db_session,
        project,
        admin_user,
        display_name="Audit market facts",
    )
    _patch_transform_executor(monkeypatch, row_count=3)
    payload = {
        "project_id": str(project.id),
        "name": f"Partial transform closure {uuid.uuid4()}",
        "retry_policy": {"max_attempts": 1},
        "nodes": [
            {
                "node_key": "prepare_market",
                "node_type": "transform_run",
                "display_name": "Prepare market facts",
                "config": {"transform_id": str(prepare_transform.id)},
            },
            {
                "node_key": "publish_market",
                "node_type": "transform_run",
                "display_name": "Publish market facts",
                "config": {"transform_id": str(publish_transform.id)},
                "dependencies": [{"node_key": "prepare_market"}],
            },
            {
                "node_key": "audit_market",
                "node_type": "transform_run",
                "display_name": "Audit market facts",
                "config": {"transform_id": str(audit_transform.id)},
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

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{created.json()['id']}/runs",
        json={
            "run_key": f"manual:partial-run:{uuid.uuid4()}",
            "target_node_keys": ["publish_market"],
        },
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["input_fingerprints"]["run_scope"] == "partial"
    assert body["input_fingerprints"]["target_node_keys"] == ["publish_market"]
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=body["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{body['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    _assert_unmapped_tables_noted(body)
    nodes = {node["node_key"]: node for node in body["nodes"]}
    assert nodes["prepare_market"]["status"] == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["publish_market"]["status"] == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["audit_market"]["status"] == ManagedPipelineRunStatus.SKIPPED.value
    assert nodes["audit_market"]["skipped_reason"] == "outside partial run scope"


def test_manual_run_rejects_unknown_target_node(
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
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"trigger_key": "manual", "target_node_keys": ["missing_step"]},
    )

    assert response.status_code == 422
    assert "target_node_keys contains unknown nodes" in response.json()["detail"]


def test_manual_run_executes_datatable_materialization_node(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    _scope_lineage_project(db_session, project=project, admin_user=admin_user)
    table_id = uuid.uuid4()
    persist_stored_table(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        table_id=table_id,
        display_name="Audit output rows",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        row_count=12,
    )
    db_session.commit()
    table = db_session.get(DataTable, table_id)
    assert table is not None

    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Materialize audit rows",
            "workspace_kind": "workflow_automation",
            "nodes": [
                {
                    "node_key": "publish_rows",
                    "node_type": "datatable_materialization",
                    "display_name": "Publish rows",
                    "config": {"datatable_id": str(table.id)},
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
    assert definition.status_code == 201, definition.text

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.json()['id']}/runs",
        json={"run_key": f"manual:datatable-materialization:{uuid.uuid4()}"},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=body["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{body['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == ManagedPipelineRunStatus.SUCCEEDED.value
    assert body["aggregate_counts"].get("ontology_contract_blockers", 0) == 0
    nodes = {node["node_key"]: node for node in body["nodes"]}
    assert nodes["publish_rows"]["status"] == ManagedPipelineRunStatus.SUCCEEDED.value
    output = nodes["publish_rows"]["output_assets"][0]
    assert output["asset_kind"] == AssetKind.DATATABLE.value
    assert output["asset_id"] == str(table.id)
    assert output["role"] == "datatable_materialization"
    assert output["row_count"] == 12
    materialization_id = uuid.UUID(output["materialization_id"])
    materialization = db_session.get(AssetMaterialization, materialization_id)
    assert materialization is not None
    assert materialization.tenant_id == project.tenant_id
    assert materialization.asset_kind == AssetKind.DATATABLE.value
    assert materialization.asset_id == table.id
    # Storing the table emits its own materialized event; the step's names its run output.
    events = db_session.exec(
        select(DomainEvent)
        .where(DomainEvent.verb == "datatable.materialized")
        .where(DomainEvent.asset_id == table.id)
    ).all()
    (event,) = [
        event
        for event in events
        if event.payload.get("materialization_role") == "managed_pipeline_output"
    ]
    assert event.payload["target_mode"] == "reference_existing"


def test_list_runs_accepts_definition_id_without_project_id(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _definition_payload(project, connector)
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="manual:definition-only-list",
        trigger_reason="manual",
        actor_id=admin_user.id,
    )
    db_session.commit()

    response = admin_client.get(
        "/api/admin/pipelines/runs",
        params={"definition_id": str(definition.id), "limit": 25},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["id"] for row in body] == [str(run.id)]


def test_list_runs_requires_project_or_definition(admin_client: TestClient) -> None:
    response = admin_client.get("/api/admin/pipelines/runs")

    assert response.status_code == 422
    assert "project_id or definition_id" in response.json()["detail"]


def test_a_reprocess_run_is_recorded_on_the_run(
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
            "name": f"Reprocess {uuid.uuid4()}",
            "nodes": [
                {
                    "node_key": "parse",
                    "node_type": "transform_run",
                    "display_name": "Parse",
                    "config": {"transform_id": str(transform.id)},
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
        f"/api/admin/pipelines/definitions/{created.json()['id']}/runs",
        json={"run_key": f"manual:reprocess:{uuid.uuid4()}", "reprocess_all_documents": True},
    )

    assert response.status_code == 202, response.text
    assert response.json()["input_fingerprints"]["reprocess_all_documents"] is True
