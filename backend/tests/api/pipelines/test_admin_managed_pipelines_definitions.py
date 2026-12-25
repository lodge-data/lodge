"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.automation import Function, FunctionPackageAccessRequest
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis", "acting_admin")]


def test_run_event_model_matches_migration_timestamp_contract() -> None:
    columns = ManagedPipelineRunEvent.__table__.columns

    assert "created_at" in columns
    assert "updated_at" in columns
    assert not columns["created_at"].nullable
    assert not columns["updated_at"].nullable


def test_create_list_and_read_definition(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    response = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_definition_payload(project, connector),
    )
    assert response.status_code == 201
    created = response.json()
    assert created["name"] == "Live market data pipeline"
    assert created["active_version"] == 1
    assert created["nodes"][0]["node_key"] == "sync_market"
    assert created["nodes"][0]["node_type"] == "connector_sync"
    trigger_types = {trigger["trigger_type"] for trigger in created["triggers"]}
    assert trigger_types == {"manual", "connector_completion"}

    listing = admin_client.get(
        "/api/admin/pipelines/definitions",
        params={"project_id": str(project.id)},
    )
    assert listing.status_code == 200
    assert [row["id"] for row in listing.json()] == [created["id"]]

    read = admin_client.get(f"/api/admin/pipelines/definitions/{created['id']}")
    assert read.status_code == 200
    assert read.json()["retry_policy"] == {"max_attempts": 3}


def test_definition_always_has_a_trigger(
    admin_client: TestClient,
    project: Project,
) -> None:
    created_response = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Trigger invariant",
            "workspace_kind": "workflow_automation",
            "nodes": [],
            "triggers": [],
        },
    )
    assert created_response.status_code == 201, created_response.text
    created = created_response.json()
    assert [trigger["trigger_type"] for trigger in created["triggers"]] == ["manual"]
    assert created["triggers"][0]["display_name"] == "Trigger"

    update_response = admin_client.patch(
        f"/api/admin/pipelines/definitions/{created['id']}",
        json={"triggers": []},
    )
    assert update_response.status_code == 200, update_response.text
    updated = update_response.json()
    assert len(updated["triggers"]) == 1
    assert updated["triggers"][0]["trigger_type"] == "manual"


def test_definition_list_can_filter_automation_builder_workspaces(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    ordinary_payload = _definition_payload(project, connector)
    ordinary_payload["name"] = "Connector pipeline"
    ordinary = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=ordinary_payload,
    )
    assert ordinary.status_code == 201, ordinary.text
    automation_payload = _definition_payload(project, connector)
    automation_payload["name"] = "Audit automation"
    automation_payload["workspace_kind"] = "workflow_automation"
    automation = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=automation_payload,
    )
    assert automation.status_code == 201, automation.text

    response = admin_client.get(
        "/api/admin/pipelines/definitions",
        params={
            "project_id": str(project.id),
            "workspace_kind": "workflow_automation",
        },
    )

    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["id"] for row in rows] == [automation.json()["id"]]
    assert rows[0]["workspace_kind"] == "workflow_automation"


def test_node_types_endpoint_is_canonical_contract(admin_client: TestClient) -> None:
    response = admin_client.get("/api/admin/pipelines/node-types")

    assert response.status_code == 200, response.text
    rows = response.json()
    by_key = {row["key"]: row for row in rows}
    assert "ontology:tabular" not in by_key
    assert "resolution:entity" not in by_key
    assert "transform:sql" in by_key
    assert "transform:python" in by_key
    assert any(row["category"] == "connector" for row in rows)

    firecrawl = by_key.get("connector:firecrawl")
    if firecrawl is not None:
        assert firecrawl["node_type"] == "connector_sync"
        assert firecrawl["default_config"]["connector_type"] == "firecrawl"
        assert firecrawl["default_config"]["dispatch_mode"] == "pipeline"
        assert firecrawl["executable_required_config"] == ["connector_id"]
        assert firecrawl["output_ports"][0]["asset_kind"] == "primitive_asset_bundle"
        assert "datatable" in firecrawl["materialized_asset_kinds"]

    sql = by_key["transform:sql"]
    assert sql["node_type"] == "transform_run"
    assert sql["default_config"] == {
        "operation_kind": "code",
        "transform_kind": "sql",
    }
    assert sql["executable_required_config"] == ["transform_id"]
    assert sql["input_ports"][0]["asset_kind"] == "primitive_asset_bundle"
    assert {port["asset_kind"] for port in sql["input_ports"]} >= {
        "datatable",
        "document",
    }


def test_definition_functions_include_package_request_status(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function_asset = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Parse packet",
        source_code="def run(context):\n    return {'outputs': []}\n",
        package_requirements=["pypdf==5.0.0"],
        created_by=admin_user.id,
    )
    db_session.add(function_asset)
    db_session.flush()
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            package_name="pypdf",
            version_specifier="==5.0.0",
            status="requested",
            requested_by=admin_user.id,
        )
    )
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Generated workflow",
                "nodes": [
                    {
                        "node_key": "parse_packet",
                        "node_type": "function_run",
                        "config": {
                            "function_id": str(function_asset.id),
                            "published_only": False,
                        },
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()

    response = admin_client.get(f"/api/ontology/functions/by-definition/{definition.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body[0]["package_requests"][0]["package_name"] == "pypdf"
    assert body[0]["package_requests"][0]["version_specifier"] == "==5.0.0"
    assert body[0]["package_requests"][0]["status"] == "requested"


def test_function_node_settings_round_trip_through_definition_patch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function_asset = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Compile audit report",
        source_code="def run(context):\n    return {'outputs': []}\n",
        settings_schema={
            "type": "object",
            "required": ["report_year"],
            "properties": {
                "report_year": {"type": "integer", "title": "Report year"},
                "template": {
                    "type": "string",
                    "enum": ["internal", "regulator"],
                },
            },
        },
        created_by=admin_user.id,
    )
    db_session.add(function_asset)
    db_session.flush()
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": "Audit report automation",
                "nodes": [
                    {
                        "node_key": "compile_report",
                        "node_type": "function_run",
                        "config": {
                            "function_id": str(function_asset.id),
                            "published_only": False,
                            "settings": {},
                        },
                    }
                ],
            }
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()

    response = admin_client.patch(
        f"/api/admin/pipelines/definitions/{definition.id}",
        json={
            "nodes": [
                {
                    "node_key": "compile_report",
                    "node_type": "function_run",
                    "config": {
                        "function_id": str(function_asset.id),
                        "published_only": False,
                        "settings": {
                            "report_year": 2026,
                            "template": "regulator",
                        },
                    },
                    "dependencies": [],
                    "position": {},
                    "enabled": True,
                }
            ]
        },
    )

    assert response.status_code == 200, response.text
    node = response.json()["nodes"][0]
    assert node["config"]["settings"] == {
        "report_year": 2026,
        "template": "regulator",
    }

    read = admin_client.get(f"/api/admin/pipelines/definitions/{definition.id}")
    assert read.status_code == 200, read.text
    assert read.json()["nodes"][0]["config"]["settings"]["report_year"] == 2026


def test_connector_asset_bundle_can_feed_document_transform(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Parse F5Bot email documents",
        kind=TransformKind.PYTHON.value,
        operation_kind=TransformOperationKind.CODE.value,
        source_code="def transform(inputs):\n    return inputs['documents']\n",
        inputs=[
            {
                "kind": AssetKind.DOCUMENT.value,
                "name": "documents",
            }
        ],
        created_by=admin_user.id,
    )
    db_session.add(transform)
    db_session.commit()

    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": f"Document transform {uuid.uuid4()}",
                "nodes": [
                    {
                        "node_key": "sync_documents",
                        "node_type": "connector_sync",
                        "display_name": "Sync documents",
                        "config": {
                            "connector_id": str(connector.id),
                            "connector_type": connector.connector_type,
                            "dispatch_mode": "pipeline",
                        },
                    },
                    {
                        "node_key": "parse_documents",
                        "node_type": "transform_run",
                        "display_name": "Parse documents",
                        "config": {
                            "transform_id": str(transform.id),
                            "transform_kind": TransformKind.PYTHON.value,
                            "operation_kind": TransformOperationKind.CODE.value,
                            "upstream_node_keys": ["sync_documents"],
                        },
                        "dependencies": [{"node_key": "sync_documents"}],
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
        ),
        actor_id=admin_user.id,
    )

    assert definition.name.startswith("Document transform")
