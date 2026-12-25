"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.documents.documents import Document
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]


def test_graph_api_returns_dependencies_lineage_materializations_and_sensors(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    upstream_table_id = _datatable(
        db_session, project, name="Market facts", columns=_columns("value")
    ).id
    now = datetime.now(timezone.utc)
    db_session.add(
        AssetEdge(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.DATATABLE.value,
            upstream_id=upstream_table_id,
            downstream_kind=AssetKind.TRANSFORM.value,
            downstream_id=transform.id,
            edge_type="consumed_by",
        )
    )
    db_session.add(
        AssetMaterialization(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            asset_kind=AssetKind.TRANSFORM.value,
            asset_id=transform.id,
            emitted_at=now - timedelta(minutes=15),
            metadata_json={"rows": 7},
        )
    )
    db_session.add(
        AssetMaterialization(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=upstream_table_id,
            emitted_at=now,
            metadata_json={"rows": 9},
        )
    )
    db_session.commit()
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_connector_transform_payload(project, connector, transform),
    ).json()

    response = admin_client.get(f"/api/admin/pipelines/definitions/{definition['id']}/graph")

    assert response.status_code == 200
    body = response.json()
    assert body["definition_id"] == definition["id"]
    assert body["definition_version"] == 1
    assert {node["node_key"] for node in body["nodes"]} == {
        "sync_market",
        "publish_market",
    }
    assert {
        (edge["source_node_key"], edge["target_node_key"], edge["required"])
        for edge in body["edges"]
    } == {("sync_market", "publish_market", True)}
    assert any(trigger["trigger_key"] == "manual" for trigger in body["triggers"])
    assert body["asset_lineage_edges"][0]["upstream_id"] == str(upstream_table_id)
    assert body["materializations"][0]["asset_kind"] == AssetKind.TRANSFORM.value
    assert body["materializations"][0]["asset_id"] == str(transform.id)
    assert isinstance(body["sensors"], list)
    sensor_names = {row["name"] for row in body["sensors"]}
    # Pipeline emits ``datatable.materialized``; tabular-ontology and
    # network-mappings sensors listen on that verb and must surface.
    assert "tabular-ontology-on-datatable-materialized" in sensor_names
    assert "network-mappings-on-datatable-materialized" in sensor_names
    # Google Drive can emit both DataTables and Documents, so the graph
    # policy should surface both downstream sensor families instead of
    # using a table-only connector default.
    assert "document-downstreams-on-chunks-materialized" in sensor_names
    # Each sensor row carries the (possibly-empty) list of concrete
    # bindings -- the operator wants to see what *actually* will fire
    # when the pipeline finishes, not just that a global sensor exists.
    for row in body["sensors"]:
        assert "bindings" in row
        assert isinstance(row["bindings"], list)
    assert body["warnings"][0]["code"] == "stale_upstream"
    assert body["warnings"][0]["downstream_id"] == str(transform.id)

    # The editor opts out of provenance expansion; it still receives every node
    # contract, dependency, and trigger needed by the canvas.
    import backend.modules.managed_pipelines.graph.builder as graph_builder

    def reject_lineage_expansion(*args: object, **kwargs: object) -> None:
        pytest.fail("Canvas read expanded asset lineage")

    with monkeypatch.context() as patch:
        patch.setattr(graph_builder, "_direct_lineage_edges", reject_lineage_expansion)
        patch.setattr(graph_builder, "_sensor_rows_for_pipeline", reject_lineage_expansion)
        compact = admin_client.get(
            f"/api/admin/pipelines/definitions/{definition['id']}/graph?view=canvas"
        )
    assert compact.status_code == 200
    compact_body = compact.json()
    for key in ("nodes", "edges", "triggers"):
        assert compact_body[key] == body[key]
    for key in (
        "asset_lineage_edges",
        "materializations",
        "warnings",
        "sensors",
        "output_datatables",
        "ontology_contracts",
    ):
        assert compact_body[key] == []

    # A full request still has all persisted evidence after the canvas read.
    full = admin_client.get(f"/api/admin/pipelines/definitions/{definition['id']}/graph")
    assert full.status_code == 200
    assert full.json()["asset_lineage_edges"] == body["asset_lineage_edges"]


def test_graph_api_includes_workflow_automation_chat_lineage_edges(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Prior audit report",
        source_path="uploads/prior-audit.pdf",
        processing_status="complete",
        chunk_count=3,
    )
    db_session.add(conversation)
    db_session.add(document)
    db_session.flush()
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Audit automation",
                "workspace_kind": "workflow_automation",
                "nodes": [],
            }
        ),
        actor_id=admin_user.id,
    )
    db_session.add(
        AgentProjectAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            conversation_id=conversation.id,
            asset_kind=AssetKind.DOCUMENT.value,
            asset_id=document.id,
            display_name="Prior audit report.pdf",
            summary="Uploaded audit template",
            metadata_json={"source": "research_composer_upload"},
            created_by=admin_user.id,
        )
    )
    db_session.add(
        AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.CONVERSATION.value,
            upstream_id=conversation.id,
            downstream_kind=AssetKind.WORKFLOW_AUTOMATION.value,
            downstream_id=definition.id,
            edge_type="generated_from",
            conversation_id=conversation.id,
            created_by=admin_user.id,
            edge_metadata={
                "display_surface": "workflow_automation",
                "generated_workflow": True,
            },
        )
    )
    db_session.add(
        AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=document.id,
            downstream_kind=AssetKind.WORKFLOW_AUTOMATION.value,
            downstream_id=definition.id,
            edge_type="inspired_by",
            conversation_id=conversation.id,
            created_by=admin_user.id,
            edge_metadata={
                "display_surface": "workflow_automation",
                "context_asset": True,
                "context_asset_display_name": "Prior audit report.pdf",
                "context_asset_summary": "Uploaded audit template",
                "context_asset_source": "research_composer_upload",
            },
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/admin/pipelines/definitions/{definition.id}/graph")

    assert response.status_code == 200, response.text
    edges = {
        (edge["upstream_kind"], edge["downstream_kind"], edge["edge_type"])
        for edge in response.json()["asset_lineage_edges"]
    }
    assert (
        AssetKind.CONVERSATION.value,
        AssetKind.WORKFLOW_AUTOMATION.value,
        "generated_from",
    ) in edges
    assert (
        AssetKind.DOCUMENT.value,
        AssetKind.WORKFLOW_AUTOMATION.value,
        "inspired_by",
    ) in edges


def test_graph_api_enriches_latest_run_output_datatable_labels(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="iCloud Contacts",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        columns=[{"name": "full_name", "type": "TEXT"}],
        row_count=253,
        source_filename="contacts",
        connector_config_id=connector.id,
        source_path="icloud_contacts:contacts",
    )
    db_session.add(table)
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
        run_key="manual:output-labels",
        trigger_reason="manual",
        actor_id=admin_user.id,
    )
    run_node = run_nodes_for_run(db_session, run.id)[0]
    run_node.status = ManagedPipelineRunStatus.SUCCEEDED.value
    run_node.completed_at = datetime.now(timezone.utc)
    run_node.output_assets = [
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(table.id),
            "role": "connector_output",
        }
    ]
    db_session.add(run_node)
    db_session.commit()

    response = admin_client.get(f"/api/admin/pipelines/definitions/{definition.id}/graph")

    assert response.status_code == 200
    graph_node = response.json()["nodes"][0]
    output_asset = graph_node["last_run"]["output_assets"][0]
    assert output_asset["display_name"] == "iCloud Contacts"
    assert output_asset["metadata"]["display_name"] == "iCloud Contacts"
    assert output_asset["metadata"]["row_count"] == 253


def test_node_type_contract_exposes_runtime_events_and_run_scopes(
    admin_client: TestClient,
) -> None:
    response = admin_client.get("/api/admin/pipelines/node-types")

    assert response.status_code == 200
    body = response.json()
    assert body
    for node_type in body:
        assert "progress_events" in node_type
        if node_type["key"] == "writeback:connector":
            assert node_type["progress_events"] == []
        else:
            assert ManagedPipelineRunEventKind.NODE_PROGRESS.value in node_type["progress_events"]
        assert node_type["run_scopes"] == [
            "full_pipeline",
            "run_to_node",
            "start_from_node",
        ]
    datatable_materialization = next(
        item for item in body if item["key"] == "datatable:materialize"
    )
    assert "datatable.materialized" in datatable_materialization["emitted_events"]
    connector = next(item for item in body if item["key"].startswith("connector:"))
    assert connector["output_ports"]
    assert connector["materialized_asset_kinds"]


def test_graph_sensors_follow_connector_output_kinds(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    document_connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="arxiv",
        display_name="arXiv evidence",
        credentials_encrypted=encrypt_credentials({}),
        config_json={"query": "graph neural networks"},
        status="active",
    )
    db_session.add(document_connector)
    db_session.commit()

    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": f"Document connector {uuid.uuid4()}",
            "status": "active",
            "nodes": [
                {
                    "node_key": "sync_arxiv",
                    "node_type": "connector_sync",
                    "display_name": "Sync arXiv",
                    "config": {"connector_id": str(document_connector.id)},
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
                    "trigger_key": "after_sync",
                    "trigger_type": "connector_completion",
                    "display_name": "After connector sync",
                    "config": {"connector_id": str(document_connector.id)},
                },
            ],
        },
    )
    assert created.status_code == 201, created.text

    response = admin_client.get(f"/api/admin/pipelines/definitions/{created.json()['id']}/graph")

    assert response.status_code == 200, response.text
    sensor_names = {row["name"] for row in response.json()["sensors"]}
    assert "document-downstreams-on-chunks-materialized" in sensor_names
    assert "tabular-ontology-on-datatable-materialized" not in sensor_names
    assert "network-mappings-on-datatable-materialized" not in sensor_names
