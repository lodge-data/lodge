"""Replacing an uploaded table's contents.

``POST /api/tables/upload`` with ``replace_table_id`` swaps every row of an
existing uploaded table for the file's rows as a new transaction. The table
keeps its id, name, and physical name, so mappings and lineage see a new
revision of the same asset.
"""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.tables.duckdb import read_datatable_rows
from backend.core.tables.ingestion.core import (
    compute_content_hash,
    create_table_from_dataframe,
    find_datatable_by_content_hash,
)
from backend.core.tables.ingestion.replace import (
    ReplaceTargetError,
    replace_table_from_dataframe,
)
from backend.core.tables.producers import UPLOAD_PRODUCER_KIND
from backend.models.assets.versions import AssetVersion
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.workers.documents.upload_processing import run_datatable_upload

# Storage metering resolves its session through the app's factory, so every
# test installs the app; table rows go to a per-test local object store.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("app")]

ORIGINAL_CSV = b"name,age\nalice,30\nbob,25\n"
REPLACEMENT_CSV = b"name,age\ncarol,40\ndan,55\nerin,61\n"


@pytest.fixture(autouse=True)
def local_storage(monkeypatch, tmp_path):
    from backend.modules.object_storage.local import LocalFilesystemBackend

    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)


@pytest.fixture
def stub_dramatiq_send(monkeypatch) -> list[dict]:
    from backend.workers.ingest import process_datatable_upload

    sent: list[dict] = []
    monkeypatch.setattr(process_datatable_upload, "send", lambda **kwargs: sent.append(kwargs))
    return sent


def _uploaded_table(db_session: Session, project: Project, **overrides: Any) -> DataTable:
    table = create_table_from_dataframe(
        db_session,
        project.id,
        display_name="Roster",
        df=pd.DataFrame({"name": ["alice", "bob"], "age": [30, 25]}),
        source_filename="roster.csv",
        content_hash=compute_content_hash(ORIGINAL_CSV),
        producer_kind=UPLOAD_PRODUCER_KIND,
    )
    for field, value in overrides.items():
        setattr(table, field, value)
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)
    return table


def _post_replace(
    client: TestClient,
    project_id: uuid.UUID,
    table_id: uuid.UUID,
    headers: dict[str, str] | None = None,
    **extra: str,
) -> Any:
    return client.post(
        "/api/tables/upload",
        files={"file": ("roster-v2.csv", io.BytesIO(REPLACEMENT_CSV), "text/csv")},
        data={"project_id": str(project_id), "replace_table_id": str(table_id), **extra},
        headers=headers,
    )


def _names(db_session: Session, table: DataTable) -> list[str]:
    return sorted(row["name"] for row in read_datatable_rows(db_session, table).rows)


class TestReplaceUploadRoute:
    def test_replace_enqueues_with_target_and_skips_dedup(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        table = _uploaded_table(db_session, project)
        response = admin_client.post(
            "/api/tables/upload",
            # The same bytes as the table's own upload would dedup a plain upload.
            files={"file": ("roster.csv", io.BytesIO(ORIGINAL_CSV), "text/csv")},
            data={"project_id": str(project.id), "replace_table_id": str(table.id)},
        )

        assert response.status_code == 202, response.text
        assert response.json()["deduped"] is False
        assert stub_dramatiq_send[-1]["replace_table_id"] == str(table.id)
        assert stub_dramatiq_send[-1]["append_to_table_id"] is None

    @pytest.mark.parametrize(
        ("overrides", "status_code"),
        [
            ({"archived_at": datetime.now(timezone.utc)}, 409),
            # Anything but a plain upload: transform, stream, model and other
            # outputs carry no producer stamp; pipeline outputs carry their own.
            ({"producer_kind": None}, 409),
            ({"producer_kind": "pipeline_function", "producer_ref": "definition:node"}, 409),
            # A file name never grants or removes producer status.
            ({"source_filename": "transform:00000000-0000-0000-0000-000000000000.csv"}, 202),
        ],
    )
    def test_ineligible_targets_are_refused_before_enqueue(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
        overrides: dict[str, Any],
        status_code: int,
    ) -> None:
        table = _uploaded_table(db_session, project, **overrides)

        response = _post_replace(admin_client, project.id, table.id)

        assert response.status_code == status_code, response.text
        assert len(stub_dramatiq_send) == (1 if status_code == 202 else 0)

    def test_spreadsheet_bound_table_takes_the_upload(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        # Opening a table from the Library binds a spreadsheet to it; that
        # must not stop the table taking its next export as a new version.
        table = _uploaded_table(db_session, project)
        db_session.add(
            SpreadsheetWorkspace(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="Roster sheet",
                data_source_kind="datatable",
                data_source_id=table.id,
                seeded_transaction_id=table.live_transaction_id,
            )
        )
        db_session.commit()

        response = _post_replace(admin_client, project.id, table.id)

        assert response.status_code == 202, response.text
        assert stub_dramatiq_send[-1]["replace_table_id"] == str(table.id)

    def test_audience_restricted_table_needs_the_audience(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        normal_user,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        from backend.tests.api.agent.conversation_test_helpers import auth_headers
        from backend.tests.support.asset_sharing_api import member, restrict

        table = _uploaded_table(db_session, project)
        table_id = table.id
        member(db_session, project, normal_user, role="editor")
        headers = auth_headers(normal_user)

        allowed = _post_replace(admin_client, project.id, table_id, headers=headers)
        assert allowed.status_code == 202, allowed.text

        restrict(admin_client, db_session, project, "datatable", table_id)
        denied = _post_replace(admin_client, project.id, table_id, headers=headers)

        assert denied.status_code == 404, denied.text
        assert len(stub_dramatiq_send) == 1

    def test_append_to_audience_restricted_table_needs_the_audience(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        normal_user,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        from backend.tests.api.agent.conversation_test_helpers import auth_headers
        from backend.tests.support.asset_sharing_api import member, restrict

        table = _uploaded_table(db_session, project)
        table_id = table.id
        member(db_session, project, normal_user, role="editor")
        headers = auth_headers(normal_user)

        def append() -> Any:
            return admin_client.post(
                "/api/tables/upload",
                files={"file": ("roster-part.csv", io.BytesIO(REPLACEMENT_CSV), "text/csv")},
                data={"project_id": str(project.id), "append_to_table_id": str(table_id)},
                headers=headers,
            )

        allowed = append()
        assert allowed.status_code == 202, allowed.text

        restrict(admin_client, db_session, project, "datatable", table_id)
        denied = append()

        assert denied.status_code == 404, denied.text
        assert len(stub_dramatiq_send) == 1
        assert stub_dramatiq_send[0]["append_to_table_id"] == str(table_id)

    def test_connector_synced_table_is_refused(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        connector = ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="google_drive",
            display_name="Drive",
            credentials_encrypted="",
        )
        db_session.add(connector)
        db_session.commit()
        table = _uploaded_table(db_session, project, connector_config_id=connector.id)

        response = _post_replace(admin_client, project.id, table.id)

        assert response.status_code == 409, response.text
        assert "connector" in response.json()["detail"]
        assert stub_dramatiq_send == []

    def test_unknown_or_foreign_target_404s(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        response = _post_replace(admin_client, project.id, uuid.uuid4())

        assert response.status_code == 404, response.text
        assert stub_dramatiq_send == []

    def test_append_and_replace_cannot_be_combined(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        table = _uploaded_table(db_session, project)

        response = _post_replace(
            admin_client, project.id, table.id, append_to_table_id=str(table.id)
        )

        assert response.status_code == 422, response.text
        assert stub_dramatiq_send == []

    def test_caller_without_project_access_cannot_replace(
        self,
        user_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        table = _uploaded_table(db_session, project)

        response = _post_replace(user_client, project.id, table.id)

        assert response.status_code in {403, 404}, response.text
        assert stub_dramatiq_send == []
        db_session.refresh(table)
        assert table.row_count == 2


class TestReplaceTableFromDataframe:
    def test_replace_swaps_rows_as_a_new_revision_of_the_same_table(
        self, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        original_transaction = table.live_transaction_id
        original_pg_name = table.pg_table_name
        replacement_hash = compute_content_hash(REPLACEMENT_CSV)

        replaced = replace_table_from_dataframe(
            db_session,
            datatable_id=table.id,
            project_id=project.id,
            df=pd.DataFrame({"age": [40, 55, 61], "name": ["carol", "dan", "erin"]}),
            source_filename="roster-v2.csv",
            content_hash=replacement_hash,
        )

        assert replaced.id == table.id
        assert replaced.pg_table_name == original_pg_name
        assert replaced.display_name == "Roster"
        # The rows now come from the replacing file, so the table names it.
        assert replaced.source_filename == "roster-v2.csv"
        assert replaced.producer_kind == UPLOAD_PRODUCER_KIND
        assert replaced.row_count == 3
        assert replaced.live_transaction_id != original_transaction
        assert _names(db_session, replaced) == ["carol", "dan", "erin"]
        # The dedup slot follows the bytes the table now holds.
        assert replaced.content_hash == replacement_hash
        assert (
            find_datatable_by_content_hash(
                db_session, project.id, compute_content_hash(ORIGINAL_CSV)
            )
            is None
        )
        versions = db_session.exec(
            select(AssetVersion).where(AssetVersion.asset_id == table.id)
        ).all()
        assert len(versions) >= 2

    def test_replacing_back_to_earlier_bytes_makes_them_live_again(
        self, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        original = pd.DataFrame({"name": ["alice", "bob"], "age": [30, 25]})
        replacement = pd.DataFrame({"name": ["carol"], "age": [40]})

        for df, content_hash in (
            (replacement, compute_content_hash(REPLACEMENT_CSV)),
            (original, compute_content_hash(ORIGINAL_CSV)),
        ):
            table = replace_table_from_dataframe(
                db_session,
                datatable_id=table.id,
                project_id=project.id,
                df=df,
                source_filename="roster.csv",
                content_hash=content_hash,
            )

        assert table.row_count == 2
        assert _names(db_session, table) == ["alice", "bob"]

    def test_schema_mismatch_is_refused_and_rows_are_kept(
        self, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        transaction = table.live_transaction_id

        with pytest.raises(ValueError, match="replace schema mismatch: missing columns"):
            replace_table_from_dataframe(
                db_session,
                datatable_id=table.id,
                project_id=project.id,
                df=pd.DataFrame({"name": ["carol"], "team": ["x"]}),
                source_filename="bad.csv",
                content_hash="bad-hash",
            )

        db_session.refresh(table)
        assert table.live_transaction_id == transaction
        assert _names(db_session, table) == ["alice", "bob"]

    def test_bytes_owned_by_another_table_leave_no_hash(
        self, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        other = create_table_from_dataframe(
            db_session,
            project.id,
            display_name="Other",
            df=pd.DataFrame({"name": ["carol"], "age": [40]}),
            content_hash="shared-bytes",
        )

        replaced = replace_table_from_dataframe(
            db_session,
            datatable_id=table.id,
            project_id=project.id,
            df=pd.DataFrame({"name": ["carol"], "age": [40]}),
            source_filename="copy.csv",
            content_hash="shared-bytes",
        )

        assert replaced.content_hash is None
        assert find_datatable_by_content_hash(db_session, project.id, "shared-bytes").id == (
            other.id
        )

    def test_cross_project_target_is_refused(self, db_session: Session, project: Project) -> None:
        table = _uploaded_table(db_session, project)

        with pytest.raises(ReplaceTargetError, match="not found"):
            replace_table_from_dataframe(
                db_session,
                datatable_id=table.id,
                project_id=uuid.uuid4(),
                df=pd.DataFrame({"name": ["carol"], "age": [40]}),
                source_filename="x.csv",
                content_hash="x",
            )


def test_worker_replaces_contents_and_reports_the_same_table(
    db_session: Session, project: Project, admin_user
) -> None:
    from contextlib import contextmanager

    from backend.models.connectors.ingestion_jobs import IngestionJob

    table = _uploaded_table(db_session, project)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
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
        "ignored display name",
        "roster-v2.csv",
        compute_content_hash(REPLACEMENT_CSV),
        None,
        str(table.id),
        refresh_settings=lambda: None,
        get_session=same_session,
        load_staging=lambda _key: REPLACEMENT_CSV,
        update_job=lambda _job_id, **fields: updates.append(fields),
    )

    final = updates[-1]
    assert final["status"] == "complete", final
    assert final["result_details"]["datatable_id"] == str(table.id)
    db_session.refresh(table)
    assert table.display_name == "Roster"
    assert _names(db_session, table) == ["carol", "dan", "erin"]


def test_worker_reports_a_replace_schema_mismatch(
    db_session: Session, project: Project, admin_user
) -> None:
    from contextlib import contextmanager

    from backend.models.connectors.ingestion_jobs import IngestionJob

    table = _uploaded_table(db_session, project)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="datatable_upload",
        total_files=1,
    )
    db_session.add(job)
    db_session.commit()
    updates: list[dict[str, Any]] = []
    wrong_columns = b"name,team\ncarol,x\n"

    @contextmanager
    def same_session():
        yield db_session

    run_datatable_upload(
        str(job.id),
        "staging-key",
        "",
        "wrong.csv",
        compute_content_hash(wrong_columns),
        None,
        str(table.id),
        refresh_settings=lambda: None,
        get_session=same_session,
        load_staging=lambda _key: wrong_columns,
        update_job=lambda _job_id, **fields: updates.append(fields),
    )

    assert updates[-1]["status"] == "failed"
    assert updates[-1]["error_message"].startswith("Replace rejected: replace schema mismatch")
    db_session.refresh(table)
    assert _names(db_session, table) == ["alice", "bob"]


def test_worker_stamps_new_uploads_as_replaceable(
    db_session: Session, project: Project, admin_user
) -> None:
    from contextlib import contextmanager

    from backend.models.connectors.ingestion_jobs import IngestionJob

    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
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
        "Fresh roster",
        "transform:looks-like-a-producer.csv",
        compute_content_hash(REPLACEMENT_CSV),
        refresh_settings=lambda: None,
        get_session=same_session,
        load_staging=lambda _key: REPLACEMENT_CSV,
        update_job=lambda _job_id, **fields: updates.append(fields),
    )

    assert updates[-1]["status"] == "complete", updates[-1]
    table = db_session.get(DataTable, uuid.UUID(updates[-1]["result_details"]["datatable_id"]))
    assert table is not None
    assert table.producer_kind == UPLOAD_PRODUCER_KIND


def _sheet_state(rows: list[tuple[str, int]]) -> dict[str, Any]:
    cells: dict[str, Any] = {"0": {"0": {"v": "name"}, "1": {"v": "age"}}}
    for index, (name, age) in enumerate(rows, start=1):
        cells[str(index)] = {"0": {"v": name}, "1": {"v": age}}
    return {
        "id": "wb",
        "sheetOrder": ["s1"],
        "sheets": {"s1": {"id": "s1", "name": "Sheet1", "cellData": cells}},
    }


class TestSpreadsheetAfterReplace:
    """A spreadsheet bound to a replaced table cannot overwrite the new rows.

    The sheet records the table version it was seeded from; materialize
    refuses once the table has a newer one, until the sheet is reseeded.
    """

    def _open_as_spreadsheet(
        self, admin_client: TestClient, project: Project, table: DataTable
    ) -> uuid.UUID:
        response = admin_client.post(
            "/api/spreadsheet-workspaces",
            json={
                "project_id": str(project.id),
                "name": "Roster sheet",
                "data_source_kind": "datatable",
                "data_source_id": str(table.id),
            },
        )
        assert response.status_code == 201, response.text
        return uuid.UUID(response.json()["id"])

    def _replace(self, db_session: Session, project: Project, table: DataTable) -> DataTable:
        return replace_table_from_dataframe(
            db_session,
            datatable_id=table.id,
            project_id=project.id,
            df=pd.DataFrame({"name": ["carol", "dan", "erin"], "age": [40, 55, 61]}),
            source_filename="roster-v2.csv",
            content_hash=compute_content_hash(REPLACEMENT_CSV),
        )

    def _materialize(
        self, admin_client: TestClient, workspace_id: uuid.UUID, rows: list[tuple[str, int]]
    ) -> Any:
        return admin_client.post(
            f"/api/spreadsheet-workspaces/{workspace_id}/materialize",
            json={"state_json": _sheet_state(rows)},
        )

    def test_create_records_the_seeded_version(
        self, admin_client: TestClient, async_redis, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)

        workspace_id = self._open_as_spreadsheet(admin_client, project, table)

        db_session.expire_all()
        workspace = db_session.get(SpreadsheetWorkspace, workspace_id)
        assert workspace is not None
        assert workspace.seeded_transaction_id == table.live_transaction_id

    def test_materialize_after_a_replace_is_refused_and_keeps_the_new_rows(
        self, admin_client: TestClient, async_redis, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        workspace_id = self._open_as_spreadsheet(admin_client, project, table)
        replaced = self._replace(db_session, project, table)
        db_session.commit()
        replaced_transaction = replaced.live_transaction_id

        response = self._materialize(admin_client, workspace_id, [("alice", 31), ("bob", 25)])

        assert response.status_code == 409, response.text
        assert response.json()["detail"] == (
            "The table has a newer version than this spreadsheet. "
            "Sync the spreadsheet from the table first."
        )
        db_session.expire_all()
        table = db_session.get(DataTable, table.id)
        assert table.live_transaction_id == replaced_transaction
        assert _names(db_session, table) == ["carol", "dan", "erin"]

    def test_registry_materialize_after_a_replace_is_a_conflict(
        self, admin_client: TestClient, async_redis, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        workspace_id = self._open_as_spreadsheet(admin_client, project, table)
        self._replace(db_session, project, table)
        db_session.commit()

        response = admin_client.post(
            f"/api/workspaces/spreadsheet/{workspace_id}/materialize",
            json={"target_asset_kind": "datatable", "target_mode": "commit_existing"},
        )

        assert response.status_code == 409, response.text
        assert "newer version" in response.json()["detail"]
        db_session.expire_all()
        assert _names(db_session, db_session.get(DataTable, table.id)) == [
            "carol",
            "dan",
            "erin",
        ]

    def test_reseed_then_materialize_commits(
        self, admin_client: TestClient, async_redis, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        workspace_id = self._open_as_spreadsheet(admin_client, project, table)
        replaced = self._replace(db_session, project, table)
        db_session.commit()
        replaced_transaction = replaced.live_transaction_id

        reseeded = admin_client.post(f"/api/spreadsheet-workspaces/{workspace_id}/reseed")
        assert reseeded.status_code == 200, reseeded.text
        db_session.expire_all()
        workspace = db_session.get(SpreadsheetWorkspace, workspace_id)
        assert workspace.seeded_transaction_id == replaced_transaction

        response = self._materialize(
            admin_client, workspace_id, [("carol", 41), ("dan", 55), ("erin", 61)]
        )

        assert response.status_code == 200, response.text
        committed = uuid.UUID(response.json()["transaction_id"])
        assert committed != replaced_transaction
        db_session.expire_all()
        table = db_session.get(DataTable, table.id)
        assert table.live_transaction_id == committed
        rows = read_datatable_rows(db_session, table).rows
        assert {row["name"]: row["age"] for row in rows} == {"carol": 41, "dan": 55, "erin": 61}

    def test_materializing_twice_in_a_row_commits_both(
        self, admin_client: TestClient, async_redis, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        workspace_id = self._open_as_spreadsheet(admin_client, project, table)

        first = self._materialize(admin_client, workspace_id, [("alice", 31), ("bob", 25)])
        assert first.status_code == 200, first.text
        second = self._materialize(admin_client, workspace_id, [("alice", 32), ("bob", 25)])
        assert second.status_code == 200, second.text

        committed = uuid.UUID(second.json()["transaction_id"])
        assert committed != uuid.UUID(first.json()["transaction_id"])
        db_session.expire_all()
        workspace = db_session.get(SpreadsheetWorkspace, workspace_id)
        assert workspace.seeded_transaction_id == committed
        table = db_session.get(DataTable, table.id)
        assert table.live_transaction_id == committed
        rows = read_datatable_rows(db_session, table).rows
        assert {row["name"]: row["age"] for row in rows} == {"alice": 32, "bob": 25}

    def test_replace_after_a_sheet_commit_is_refused_on_the_next_materialize(
        self, admin_client: TestClient, async_redis, db_session: Session, project: Project
    ) -> None:
        table = _uploaded_table(db_session, project)
        workspace_id = self._open_as_spreadsheet(admin_client, project, table)
        first = self._materialize(admin_client, workspace_id, [("alice", 31), ("bob", 25)])
        assert first.status_code == 200, first.text
        db_session.expire_all()
        self._replace(db_session, project, db_session.get(DataTable, table.id))
        db_session.commit()

        response = self._materialize(admin_client, workspace_id, [("alice", 32), ("bob", 25)])

        assert response.status_code == 409, response.text
        db_session.expire_all()
        assert _names(db_session, db_session.get(DataTable, table.id)) == [
            "carol",
            "dan",
            "erin",
        ]

    def test_a_sheet_with_no_recorded_seed_commits_and_records_one(
        self, admin_client: TestClient, async_redis, db_session: Session, project: Project
    ) -> None:
        # A sheet an older server made during the deploy, after migration 0933's
        # backfill ran, has no seed; it takes the table's version as the
        # backfill would have.
        table = _uploaded_table(db_session, project)
        workspace_id = self._open_as_spreadsheet(admin_client, project, table)
        workspace = db_session.get(SpreadsheetWorkspace, workspace_id)
        workspace.seeded_transaction_id = None
        db_session.add(workspace)
        db_session.commit()

        response = self._materialize(admin_client, workspace_id, [("alice", 31), ("bob", 25)])

        assert response.status_code == 200, response.text
        db_session.expire_all()
        workspace = db_session.get(SpreadsheetWorkspace, workspace_id)
        assert workspace.seeded_transaction_id == uuid.UUID(response.json()["transaction_id"])

    def test_a_merge_moves_sheets_that_held_the_branch_rows_to_mains_version(
        self, admin_client: TestClient, async_redis, db_session: Session, project: Project
    ) -> None:
        from backend.modules.project_branches.merge_resources import _carry_workbook_seeds

        table = _uploaded_table(db_session, project)
        current_id = self._open_as_spreadsheet(admin_client, project, table)
        older_id = self._open_as_spreadsheet(admin_client, project, table)
        branch_head, main_head, older_head = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        for workspace_id, seed in ((current_id, branch_head), (older_id, older_head)):
            workspace = db_session.get(SpreadsheetWorkspace, workspace_id)
            workspace.seeded_transaction_id = seed
            db_session.add(workspace)
        db_session.flush()

        _carry_workbook_seeds(
            db_session,
            branch_id=uuid.uuid4(),
            table_ids={table.id},
            merged_head=branch_head,
            main_head=main_head,
        )
        db_session.flush()

        assert db_session.get(SpreadsheetWorkspace, current_id).seeded_transaction_id == main_head
        assert db_session.get(SpreadsheetWorkspace, older_id).seeded_transaction_id == older_head
