"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid
from base64 import b64encode

import pandas as pd

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.automation import (
    Function,
    FunctionRunManifest,
)
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403
from backend.tests.support.pipeline_writebacks import seal_pipeline_fixture_output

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


def test_run_start_rejects_unsupported_test_mode_without_materializing_output(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft compile audit rows",
        source_code=(
            "def run(context):\n"
            "    return {'outputs': [{\n"
            "        'asset_kind': 'datatable',\n"
            "        'display_name': 'Draft audit rows',\n"
            "        'role': 'draft_rows',\n"
            "        'rows': [{'claim_id': 'C-001'}],\n"
            "        'columns': ['claim_id'],\n"
            "    }]}\n"
        ),
        package_requirements=[],
        created_by=admin_user.id,
    )
    db_session.add(function)
    db_session.flush()

    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Draft audit report data",
            "workspace_kind": "workflow_automation",
            "nodes": [
                {
                    "node_key": "compile_rows",
                    "node_type": "function_run",
                    "display_name": "Compile rows",
                    "config": {
                        "function_id": str(function.id),
                        "published_only": False,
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
    assert definition.status_code == 201, definition.text
    before_tables = db_session.exec(
        select(DataTable).where(DataTable.project_id == project.id)
    ).all()
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.json()['id']}/runs",
        json={
            "run_key": f"manual:inline-function-output-test:{uuid.uuid4()}",
            "test_run": True,
        },
    )

    assert response.status_code == 422, response.text
    assert "test_run" in response.text
    after_tables = db_session.exec(
        select(DataTable).where(DataTable.project_id == project.id)
    ).all()
    assert {table.id for table in after_tables} == {table.id for table in before_tables}
    manifests = db_session.exec(
        select(FunctionRunManifest).where(FunctionRunManifest.function_id == function.id)
    ).all()
    assert manifests == []


def test_test_run_ephemeral_document_output_downloads_as_document_formats(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit writeup",
        source_code="def run(context):\n    return {'outputs': []}\n",
        package_requirements=[],
        created_by=admin_user.id,
    )
    db_session.add(function)
    db_session.flush()

    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Draft audit writeup",
            "workspace_kind": "workflow_automation",
            "nodes": [
                {
                    "node_key": "draft_report",
                    "node_type": "function_run",
                    "display_name": "Draft report",
                    "config": {
                        "function_id": str(function.id),
                        "published_only": False,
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
    assert definition.status_code == 201, definition.text
    definition_id = uuid.UUID(definition.json()["id"])
    before_documents = db_session.exec(
        select(Document).where(Document.project_id == project.id)
    ).all()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition_id,
        run_key=f"manual:inline-document-output-test:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.flush()
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="TEST Draft audit writeup",
        materialized_text="",
    )
    db_session.add(workspace)
    db_session.flush()
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition_id,
        run_id=run.id,
        node_key="draft_report",
        node_type="function_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DOCUMENT_WORKSPACE.value,
                "asset_id": str(workspace.id),
                "materialized": False,
                "test_run": True,
                "display_name": "Draft audit writeup",
                "role": "draft_report",
                "filename": "draft-audit-writeup.md",
                "preview_text": "# Draft audit writeup\n\nFinding with cited evidence.",
                "preview_truncated": False,
            }
        ],
    )
    seal_pipeline_fixture_output(db_session, project, run_node)
    db_session.commit()

    detail = admin_client.get(f"/api/admin/pipelines/runs/{run.id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    nodes = {node["node_key"]: node for node in body["nodes"]}
    output = nodes["draft_report"]["output_assets"][0]
    assert output["asset_kind"] == AssetKind.DOCUMENT_WORKSPACE.value
    assert output["asset_id"] == str(workspace.id)
    assert output["materialized"] is False
    assert output["test_run"] is True
    assert "Draft audit writeup" in output["preview_text"]
    after_documents = db_session.exec(
        select(Document).where(Document.project_id == project.id)
    ).all()
    assert {document.id for document in after_documents} == {
        document.id for document in before_documents
    }

    monkeypatch.setattr(
        "backend.api.managed_pipelines.run_output_download_support.pandoc_md_to_docx",
        lambda text: b"docx:" + text.encode("utf-8"),
    )
    base_url = f"/api/admin/pipelines/runs/{run.id}/nodes/draft_report/outputs/0/download"

    docx = admin_client.get(f"{base_url}?format=docx")
    assert docx.status_code == 200, docx.text
    assert docx.content.startswith(b"docx:# Draft audit writeup")
    assert "attachment;" in docx.headers["content-disposition"]

    pdf = admin_client.get(f"{base_url}?format=pdf&inline=true")
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b"%PDF")
    assert "inline;" in pdf.headers["content-disposition"]

    txt = admin_client.get(f"{base_url}?format=txt")
    assert txt.status_code == 200, txt.text
    assert b"Finding with cited evidence." in txt.content


def test_test_run_ephemeral_file_output_downloads_original_bytes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft binary file output",
        workspace_kind="workflow_automation",
    )
    db_session.add(definition)
    db_session.flush()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_key=f"manual:inline-file-output-test:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.flush()
    payload = b"PK\x03\x04fake workbook bytes"
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_id=run.id,
        node_key="draft_file",
        node_type="function_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.FILE.value,
                "asset_id": None,
                "materialized": False,
                "test_run": True,
                "display_name": "Draft workbook",
                "role": "completed_workbook",
                "filename": "completed-workbook.xlsx",
                "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "content_base64": b64encode(payload).decode("ascii"),
                "preview_text": "Completed workbook generated.",
            }
        ],
    )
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


def test_test_run_datatable_output_downloads_from_hidden_source_table(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft hidden datatable output",
        workspace_kind="workflow_automation",
    )
    db_session.add(definition)
    db_session.flush()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_key=f"manual:hidden-datatable-output-test:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.flush()
    table = create_table_from_dataframe(
        db_session,
        project.id,
        display_name="Draft issue table",
        df=pd.DataFrame(
            [
                {"symbol": "BTC", "issue": "sharp move"},
                {"symbol": "SOL", "issue": "stale feed"},
            ]
        ),
        source_filename="draft_issue_table.csv",
        physical_name_hint=f"draft_issue_table_{uuid.uuid4().hex}",
    )
    table.archived_at = datetime.now(timezone.utc)
    db_session.add(table)
    db_session.flush()
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_id=run.id,
        node_key="draft_table",
        node_type="agent_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": None,
                "source_asset_id": str(table.id),
                "materialized": False,
                "test_run": True,
                "display_name": "Draft issue table",
                "role": "agent_task_datatable",
                "row_count": 2,
                "preview_columns": ["symbol", "issue"],
                "preview_rows": [{"symbol": "PREVIEW_ONLY", "issue": "stale inline preview"}],
            }
        ],
    )
    seal_pipeline_fixture_output(db_session, project, run_node)
    db_session.commit()

    base_url = f"/api/admin/pipelines/runs/{run.id}/nodes/draft_table/outputs/0/download"
    json_response = admin_client.get(f"{base_url}?format=json&inline=true")
    assert json_response.status_code == 200, json_response.text
    assert json_response.json() == [
        {"symbol": "BTC", "issue": "sharp move"},
        {"symbol": "SOL", "issue": "stale feed"},
    ]

    csv_response = admin_client.get(f"{base_url}?format=csv")
    assert csv_response.status_code == 200, csv_response.text
    assert b"BTC,sharp move" in csv_response.content


def test_run_output_download_rejects_cross_project_source_asset(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Cross project output guard",
        workspace_kind="workflow_automation",
    )
    other_project = Project(
        tenant_id=project.tenant_id,
        owner_id=admin_user.id,
        name="Other output project",
    )
    db_session.add(definition)
    db_session.add(other_project)
    db_session.flush()
    other_table = create_table_from_dataframe(
        db_session,
        other_project.id,
        display_name="Other project output",
        df=pd.DataFrame([{"symbol": "LEAK", "issue": "wrong project"}]),
        source_filename="other_project_output.csv",
        physical_name_hint=f"other_project_output_{uuid.uuid4().hex}",
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_key=f"manual:cross-project-output-test:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.flush()
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_id=run.id,
        node_key="draft_table",
        node_type="agent_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": None,
                "source_asset_id": str(other_table.id),
                "materialized": False,
                "test_run": True,
                "display_name": "Other project output",
                "role": "agent_task_datatable",
                "preview_rows": [{"symbol": "PREVIEW_ONLY"}],
            }
        ],
    )
    seal_pipeline_fixture_output(db_session, project, run_node)
    db_session.commit()

    response = admin_client.get(
        f"/api/admin/pipelines/runs/{run.id}/nodes/draft_table/outputs/0/download?format=json"
    )

    assert response.status_code == 404, response.text
