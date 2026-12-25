"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

from backend.core.tables.storage.tiered_read import read_rows
from backend.models.assets.edges import AssetEdge
from backend.models.automation import (
    Function,
    FunctionRunManifest,
)
from backend.models.file_asset import FileAsset
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.managed_pipelines.runs.execution import advance_pipeline_run
from backend.modules.object_storage import get_object_storage
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture(autouse=True)
def _acting_person(project, admin_client):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def _advance_run_for_assertions(
    db_session: Session,
    *,
    project: Project,
    run_id: str,
    actor_id: uuid.UUID | None = None,
) -> None:
    advance_pipeline_run(
        db_session,
        project=project,
        run_id=uuid.UUID(run_id),
        actor_id=actor_id,
    )
    db_session.commit()


def test_manual_run_materializes_inline_function_datatable_output(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Compile audit rows",
        source_code=(
            "def run(context):\n"
            "    rows = [\n"
            "        {'claim_id': 'C-001', 'amount': 1200},\n"
            "        {'claim_id': 'C-002', 'amount': 950},\n"
            "    ]\n"
            "    return {'outputs': [{\n"
            "        'asset_kind': 'datatable',\n"
            "        'display_name': 'Compiled audit rows',\n"
            "        'role': 'compiled_rows',\n"
            "        'rows': rows,\n"
            "    }]}\n"
        ),
        package_requirements=[],
        created_by=admin_user.id,
        approved_by=admin_user.id,
        approved_at=datetime.now(timezone.utc),
    )
    db_session.add(function)
    db_session.flush()

    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Compile audit report data",
            "workspace_kind": "workflow_automation",
            "nodes": [
                {
                    "node_key": "compile_rows",
                    "node_type": "function_run",
                    "display_name": "Compile rows",
                    "config": {"function_id": str(function.id)},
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
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.json()['id']}/runs",
        json={"run_key": f"manual:inline-function-output:{uuid.uuid4()}"},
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
    _assert_unmapped_tables_noted(body)
    nodes = {node["node_key"]: node for node in body["nodes"]}
    assert nodes["compile_rows"]["status"] == ManagedPipelineRunStatus.SUCCEEDED.value
    output = nodes["compile_rows"]["output_assets"][0]
    assert output["asset_kind"] == AssetKind.DATATABLE.value
    assert output["role"] == "compiled_rows"
    assert output["display_name"] == "Compiled audit rows"
    assert output["row_count"] == 2
    assert output["function_id"] == str(function.id)
    assert output["function_name"] == "Compile audit rows"
    assert output["run_node_id"] == nodes["compile_rows"]["id"]

    table = db_session.get(DataTable, uuid.UUID(output["asset_id"]))
    assert table is not None
    assert table.project_id == project.id
    assert table.tenant_id == project.tenant_id
    assert table.display_name == "Compiled audit rows"
    assert table.row_count == 2
    assert read_rows(db_session, table, limit=10).rows == [
        {"claim_id": "C-001", "amount": 1200},
        {"claim_id": "C-002", "amount": 950},
    ]

    manifest = db_session.exec(
        select(FunctionRunManifest).where(FunctionRunManifest.function_id == function.id)
    ).one()
    assert manifest.run_node_id == uuid.UUID(nodes["compile_rows"]["id"])
    stored_output = manifest.manifest["outputs"][0]
    assert stored_output["asset_id"] == output["asset_id"]
    assert stored_output["row_count"] == 2
    assert "rows" not in stored_output


def test_manual_run_materializes_inline_function_file_output(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Generate audit docx",
        source_code=(
            "import base64\n"
            "from io import BytesIO\n"
            "from docx import Document\n\n"
            "def run(context):\n"
            "    doc = Document()\n"
            "    doc.add_heading('Claims audit report', level=1)\n"
            "    doc.add_paragraph('Generated from governed function output.')\n"
            "    buf = BytesIO()\n"
            "    doc.save(buf)\n"
            "    text = (\n"
            "        'Claims audit report\\n'\n"
            "        'Generated from governed function output.'\n"
            "    )\n"
            "    return {'outputs': [{\n"
            "        'asset_kind': 'file',\n"
            "        'display_name': 'Claims audit report',\n"
            "        'role': 'generated_report',\n"
            "        'filename': 'claims-audit-report.docx',\n"
            "        'content_type': (\n"
            "            'application/vnd.openxmlformats-officedocument.'\n"
            "            'wordprocessingml.document'\n"
            "        ),\n"
            "        'content_base64': base64.b64encode(buf.getvalue()).decode('ascii'),\n"
            "        'text': text,\n"
            "    }]}\n"
        ),
        package_requirements=[],
        provenance_emitter={"kind": "agent", "user_id": str(admin_user.id)},
        created_by=admin_user.id,
        approved_by=admin_user.id,
        approved_at=datetime.now(timezone.utc),
    )
    db_session.add(function)
    db_session.flush()

    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Generate audit report file",
            "workspace_kind": "workflow_automation",
            "nodes": [
                {
                    "node_key": "generate_report",
                    "node_type": "function_run",
                    "display_name": "Generate report",
                    "config": {"function_id": str(function.id)},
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
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.json()['id']}/runs",
        json={"run_key": f"manual:inline-file-output:{uuid.uuid4()}"},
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
    nodes = {node["node_key"]: node for node in body["nodes"]}
    output = nodes["generate_report"]["output_assets"][0]
    assert output["asset_kind"] == AssetKind.FILE.value
    assert output["role"] == "generated_report"
    assert output["display_name"] == "Claims audit report"
    assert output["filename"] == "claims-audit-report.docx"
    assert output["content_type"] == _DOCX_MIME
    assert output["size_bytes"] > 0
    assert "content_base64" not in output

    file_asset = db_session.get(FileAsset, uuid.UUID(output["asset_id"]))
    assert file_asset is not None
    assert file_asset.project_id == project.id
    assert file_asset.blob_key
    assert file_asset.content_type == _DOCX_MIME
    assert file_asset.preview_text is not None
    assert "Claims audit report" in file_asset.preview_text
    blob = get_object_storage().get(file_asset.blob_key)
    assert blob[:2] == b"PK"

    manifest = db_session.exec(
        select(FunctionRunManifest).where(FunctionRunManifest.function_id == function.id)
    ).one()
    stored_output = manifest.manifest["outputs"][0]
    assert stored_output["asset_id"] == output["asset_id"]
    assert stored_output["asset_kind"] == AssetKind.FILE.value
    assert stored_output["filename"] == "claims-audit-report.docx"
    assert "content_base64" not in stored_output

    edges = list(
        db_session.exec(
            select(AssetEdge)
            .where(AssetEdge.downstream_kind == AssetKind.FILE.value)
            .where(AssetEdge.downstream_id == file_asset.id)
        ).all()
    )
    assert any(edge.upstream_kind == AssetKind.WORKFLOW_AUTOMATION.value for edge in edges)


def test_manual_run_rejects_malformed_document_blob_function_output(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Generate mis-typed artifact",
        source_code=(
            "import base64\n\n"
            "def run(context):\n"
            "    return {'outputs': [{\n"
            "        'asset_kind': 'document',\n"
            "        'display_name': 'Mis-typed report',\n"
            "        'filename': 'report.docx',\n"
            "        'content_type': (\n"
            "            'application/vnd.openxmlformats-officedocument.'\n"
            "            'wordprocessingml.document'\n"
            "        ),\n"
            "        'content_base64': 'not-base64',\n"
            "    }]}\n"
        ),
        package_requirements=[],
        created_by=admin_user.id,
        approved_by=admin_user.id,
        approved_at=datetime.now(timezone.utc),
    )
    db_session.add(function)
    db_session.flush()

    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Reject mis-typed artifact",
            "workspace_kind": "workflow_automation",
            "nodes": [
                {
                    "node_key": "generate_report",
                    "node_type": "function_run",
                    "display_name": "Generate report",
                    "config": {"function_id": str(function.id)},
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
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.json()['id']}/runs",
        json={"run_key": f"manual:reject-document-blob:{uuid.uuid4()}"},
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
    failed = detail.json()
    assert failed["status"] == ManagedPipelineRunStatus.FAILED.value
    node = next(item for item in failed["nodes"] if item["node_key"] == "generate_report")
    assert node["status"] == ManagedPipelineRunStatus.FAILED.value
    assert "content_base64 must be valid base64" in str(node)


def test_test_run_large_file_output_streams_archived_blob(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Test outputs above the inline base64 cap carry only source_asset_id;
    the download endpoint streams the archived FileAsset blob on demand."""

    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft large file output",
        workspace_kind="workflow_automation",
    )
    db_session.add(definition)
    db_session.flush()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_key=f"manual:large-file-output-test:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.flush()
    payload = b"PK\x03\x04large archived workbook bytes"
    blob_key = f"files/{project.id}/{uuid.uuid4()}.xlsx"
    get_object_storage().put(blob_key, payload)
    archived = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft workbook",
        filename="completed-workbook.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=len(payload),
        blob_key=blob_key,
        created_by=admin_user.id,
    )
    db_session.add(archived)
    db_session.flush()
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_id=run.id,
        node_key="draft_file",
        node_type="agent_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.FILE.value,
                "asset_id": None,
                "source_asset_id": str(archived.id),
                "materialized": False,
                "test_run": True,
                "display_name": "Draft workbook",
                "role": "agent_task_file",
                "filename": "completed-workbook.xlsx",
                "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "size_bytes": len(payload),
                "preview_text": "Completed workbook generated.",
            }
        ],
    )
    from backend.tests.support.pipeline_writebacks import seal_pipeline_fixture_output

    seal_pipeline_fixture_output(db_session, project, run_node)
    db_session.commit()

    base_url = f"/api/admin/pipelines/runs/{run.id}/nodes/draft_file/outputs/0/download"
    original = admin_client.get(f"{base_url}?format=original")
    assert original.status_code == 200, original.text
    assert original.content == payload
    assert "completed-workbook.xlsx" in original.headers["content-disposition"]

    txt = admin_client.get(f"{base_url}?format=txt")
    assert txt.status_code == 200, txt.text
    assert txt.content == b"Completed workbook generated."
