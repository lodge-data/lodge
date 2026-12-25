"""A function output replaces only the table its own pipeline node produced.

Re-runs used to find the table to overwrite by the physical name derived from
the output's display name, so an output named like an uploaded table wrote
its rows into that upload.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

import pandas as pd

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.automation import Function
from backend.modules.managed_pipelines.runs.execution import advance_pipeline_run
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_OUTPUT_NAME = "Claims ledger"


_INLINE_ROWS_SOURCE = (
    "def run(context):\n"
    "    return {'outputs': [{\n"
    "        'asset_kind': 'datatable',\n"
    f"        'display_name': {_OUTPUT_NAME!r},\n"
    "        'role': 'compiled_rows',\n"
    "        'rows': [{'claim_id': 'C-900', 'amount': 5}],\n"
    "    }]}\n"
)


def _pass_through_source(table_id: uuid.UUID) -> str:
    """A function that names an existing table as its output, with no rows."""

    return (
        "def run(context):\n"
        "    return {'outputs': [{\n"
        "        'asset_kind': 'datatable',\n"
        f"        'asset_id': {str(table_id)!r},\n"
        f"        'display_name': {_OUTPUT_NAME!r},\n"
        "        'role': 'compiled_rows',\n"
        "    }]}\n"
    )


def _function(db_session: Session, project: Project, admin_user: User) -> Function:
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Compile claims",
        source_code=_INLINE_ROWS_SOURCE,
        package_requirements=[],
        created_by=admin_user.id,
        approved_by=admin_user.id,
        approved_at=datetime.now(timezone.utc),
    )
    db_session.add(function)
    db_session.flush()
    return function


def _definition_id(admin_client: TestClient, project: Project, function: Function) -> str:
    response = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Compile claims",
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
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _run_output_table_id(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    definition_id: str,
) -> uuid.UUID:
    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition_id}/runs",
        json={"run_key": f"manual:ownership:{uuid.uuid4()}"},
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    advance_pipeline_run(
        db_session, project=project, run_id=uuid.UUID(run_id), actor_id=admin_user.id
    )
    db_session.commit()
    detail = admin_client.get(f"/api/admin/pipelines/runs/{run_id}")
    assert detail.status_code == 200, detail.text
    nodes = {node["node_key"]: node for node in detail.json()["nodes"]}
    node = nodes["compile_rows"]
    assert node["status"] == ManagedPipelineRunStatus.SUCCEEDED.value, node
    return uuid.UUID(node["output_assets"][0]["asset_id"])


def test_function_output_named_like_an_upload_leaves_the_upload_untouched(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    upload = create_table_from_dataframe(
        db_session,
        project.id,
        display_name=_OUTPUT_NAME,
        df=pd.DataFrame({"claim_id": ["U-1", "U-2"], "amount": [10, 20]}),
        source_filename="claims.csv",
        content_hash="uploaded-claims",
    )
    db_session.commit()
    upload_id = upload.id
    upload_pg_name = upload.pg_table_name
    upload_transaction = upload.live_transaction_id
    function = _function(db_session, project, admin_user)
    definition_id = _definition_id(admin_client, project, function)
    db_session.commit()

    first = _run_output_table_id(admin_client, db_session, project, admin_user, definition_id)
    second = _run_output_table_id(admin_client, db_session, project, admin_user, definition_id)

    assert first != upload_id
    # The re-run replaces the node's own table instead of creating another.
    assert second == first
    output = db_session.get(DataTable, first)
    assert output is not None
    assert output.pg_table_name != upload_pg_name
    assert read_rows(db_session, output, limit=10).rows == [{"claim_id": "C-900", "amount": 5}]
    db_session.expire_all()
    upload = db_session.get(DataTable, upload_id)
    assert upload is not None
    assert upload.pg_table_name == upload_pg_name
    assert upload.live_transaction_id == upload_transaction
    assert upload.row_count == 2
    assert read_rows(db_session, upload, limit=10).rows == [
        {"claim_id": "U-1", "amount": 10},
        {"claim_id": "U-2", "amount": 20},
    ]


def test_passing_an_upload_through_grants_no_write_access_to_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    upload = create_table_from_dataframe(
        db_session,
        project.id,
        display_name="Uploaded claims",
        df=pd.DataFrame({"claim_id": ["U-1", "U-2"], "amount": [10, 20]}),
        source_filename="claims.csv",
        content_hash="uploaded-claims-pass-through",
        producer_kind="upload",
    )
    db_session.commit()
    upload_id = upload.id
    upload_transaction = upload.live_transaction_id
    function = _function(db_session, project, admin_user)
    function.source_code = _pass_through_source(upload_id)
    db_session.add(function)
    definition_id = _definition_id(admin_client, project, function)
    db_session.commit()

    passed_through = _run_output_table_id(
        admin_client, db_session, project, admin_user, definition_id
    )
    assert passed_through == upload_id

    function.source_code = _INLINE_ROWS_SOURCE
    db_session.add(function)
    db_session.commit()
    written = _run_output_table_id(admin_client, db_session, project, admin_user, definition_id)

    assert written != upload_id
    db_session.expire_all()
    upload = db_session.get(DataTable, upload_id)
    assert upload is not None
    assert upload.live_transaction_id == upload_transaction
    assert read_rows(db_session, upload, limit=10).rows == [
        {"claim_id": "U-1", "amount": 10},
        {"claim_id": "U-2", "amount": 20},
    ]
    output = db_session.get(DataTable, written)
    assert output is not None
    assert output.producer_kind == "pipeline_function"
