"""Replacing a table promoted from a Library file moves its lineage to the upload.

A promoted table carries a ``File -> DataTable`` produces edge, which the
File's page and lineage traces read as "these rows came from this file". The
daily-export flow replaces the table's rows with a newer upload, so after a
replace the old File must stop claiming the table and the table must name the
replacing file. The branch case is covered with real commits in
``backend/tests/integration/branches/test_promoted_table_branch_replace_lineage.py``.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.tables.duckdb import read_datatable_rows
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.ingestion.core import compute_content_hash
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.access.users import User
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.tests.api.apps.test_file_promotion import _promote, _promotion_edges, _seed_file
from backend.workers.documents.upload_processing import run_datatable_upload

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("app")]

LIBRARY_CSV = b"item,on_hand\nA-1,4\nA-2,9\n"
NEXT_EXPORT_CSV = b"item,on_hand\nB-1,1\nB-2,2\nB-3,3\n"
NEXT_EXPORT_NAME = "item-master-2026-11-25.csv"


def _promoted_table(
    client: TestClient, db_session: Session, project: Project, user: User
) -> tuple[uuid.UUID, uuid.UUID]:
    file_asset = _seed_file(
        db_session,
        project,
        user,
        data=LIBRARY_CSV,
        filename="item-master.csv",
        content_type="text/csv",
    )
    response = _promote(client, project.id, file_asset.id)
    assert response.status_code == 200, response.text
    table_id = uuid.UUID(response.json()["assets"][0]["id"])
    assert [
        edge.downstream_id
        for edge in _promotion_edges(db_session, file_asset.id, AssetKind.DATATABLE)
    ] == [table_id]
    return file_asset.id, table_id


def _replace_through_worker(
    db_session: Session, project: Project, user: User, table_id: uuid.UUID
) -> dict[str, Any]:
    job = IngestionJob(
        project_id=project.id,
        started_by=user.id,
        job_type="datatable_upload",
        total_files=1,
    )
    db_session.add(job)
    db_session.commit()
    updates: list[dict[str, Any]] = []

    @contextmanager
    def same_session():
        yield db_session

    run_datatable_upload(
        str(job.id),
        "staging-key",
        "",
        NEXT_EXPORT_NAME,
        compute_content_hash(NEXT_EXPORT_CSV),
        None,
        str(table_id),
        refresh_settings=lambda: None,
        get_session=same_session,
        load_staging=lambda _key: NEXT_EXPORT_CSV,
        update_job=lambda _job_id, **fields: updates.append(fields),
    )
    return updates[-1]


def _lineage_ids(client: TestClient, kind: str, asset_id: uuid.UUID, direction: str) -> set[str]:
    response = client.get(f"/api/assets/{kind}/{asset_id}/lineage", params={"direction": direction})
    assert response.status_code == 200, response.text
    return {node["id"] for node in response.json()["nodes"]}


def test_replacing_a_promoted_table_names_the_new_upload_and_retires_the_file(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    file_id, table_id = _promoted_table(admin_client, db_session, project, admin_user)
    assert str(table_id) in _lineage_ids(admin_client, "file", file_id, "downstream")
    assert str(file_id) in _lineage_ids(admin_client, "datatable", table_id, "upstream")
    db_session.expire_all()
    promoted_version = db_session.get(DataTable, table_id).live_transaction_id

    final = _replace_through_worker(db_session, project, admin_user, table_id)

    # The daily-export flow still works: the same table takes the new rows.
    assert final["status"] == "complete", final
    assert final["result_details"]["datatable_id"] == str(table_id)
    db_session.expire_all()
    table = db_session.get(DataTable, table_id)
    assert sorted(row["item"] for row in read_datatable_rows(db_session, table).rows) == [
        "B-1",
        "B-2",
        "B-3",
    ]
    assert table.source_filename == NEXT_EXPORT_NAME
    assert table.live_transaction_id != promoted_version
    # The Library file no longer claims the table's current rows.
    assert _promotion_edges(db_session, file_id, AssetKind.DATATABLE) == []
    assert str(table_id) not in _lineage_ids(admin_client, "file", file_id, "downstream")
    assert str(file_id) not in _lineage_ids(admin_client, "datatable", table_id, "upstream")
    # The source trail reads the row as the uploaded table's own.
    row_id = read_rows(db_session, table, include_internal_columns=True).rows[0][
        INTERNAL_ROW_ID_COLUMN
    ]
    origin = admin_client.get(f"/api/tables/{table_id}/row-origin", params={"row_id": row_id})
    assert origin.status_code == 200, origin.text
    assert origin.json()["found"] is True
    assert origin.json()["producer"] is None
    # The file's own rows are still in the table's history.
    earlier = read_datatable_rows(db_session, table, transaction_id=promoted_version).rows
    assert sorted(row["item"] for row in earlier) == ["A-1", "A-2"]


def test_converting_the_file_again_after_a_replace_makes_a_table_of_its_own_rows(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    file_id, table_id = _promoted_table(admin_client, db_session, project, admin_user)
    assert (
        _replace_through_worker(db_session, project, admin_user, table_id)["status"] == "complete"
    )

    response = _promote(admin_client, project.id, file_id)

    # The replaced table no longer holds the file's rows, so it is not the
    # file's table; the file's tables list shows only what it produces now.
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "created"
    assets = response.json()["assets"]
    assert len(assets) == 1 and assets[0]["id"] != str(table_id)
    assert [
        edge.downstream_id for edge in _promotion_edges(db_session, file_id, AssetKind.DATATABLE)
    ] == [uuid.UUID(assets[0]["id"])]
