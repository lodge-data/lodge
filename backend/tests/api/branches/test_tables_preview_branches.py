"""Integration tests for ``GET /tables/{id}/preview?branch=&as_of_transaction=``.

Pins the read-path contract for branch + time-travel:

- ``?branch=`` reads from the branch's ``head_transaction_id``
- ``?as_of_transaction=`` reads from a specific commit
- Both together: the txn must live inside the branch's reachable history
- Cross-table / archived-branch / unknown-id all 404
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN, create_table_from_dataframe
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_table(
    db_session: Session,
    project: Project,
    *,
    name: str,
    df: pd.DataFrame,
) -> DataTable:
    return create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=name,
        df=df,
        source_filename=f"{name}.csv",
    )


def _add_branch(
    db_session: Session,
    table: DataTable,
    *,
    name: str,
    head_transaction_id: uuid.UUID | None,
    is_default: bool = False,
    archived: bool = False,
) -> DataTableBranch:
    branch = DataTableBranch(
        datatable_id=table.id,
        tenant_id=table.tenant_id,
        name=name,
        head_transaction_id=head_transaction_id,
        is_default=is_default,
        archived_at=datetime.now(timezone.utc) if archived else None,
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


class TestPreviewWithBranch:
    def test_preview_locator_reads_a_distant_window(self, admin_client, db_session, project):
        table = _seed_table(
            db_session, project, name="distant-focus", df=pd.DataFrame({"x": range(603)})
        )
        response = admin_client.get(
            f"/api/tables/{table.id}/preview",
            params={"locator": json.dumps({"row_range": [600, 602]})},
        )
        assert response.status_code == 200, response.text
        assert response.json()["offset"] == 600
        assert response.json()["rows"] == [{"x": 600}, {"x": 601}, {"x": 602}]

    def test_preview_rejects_a_wide_locator_before_reading(
        self, admin_client, db_session, project, monkeypatch
    ):
        table = _seed_table(db_session, project, name="wide-focus", df=pd.DataFrame({"x": [1]}))

        def fail(*args, **kwargs):
            pytest.fail("oversized locator reached the table reader")

        monkeypatch.setattr("backend.core.tables.storage.tiered_read.read_rows", fail)
        response = admin_client.get(
            f"/api/tables/{table.id}/preview",
            params={"locator": json.dumps({"row_range": [100, 600]})},
        )
        assert response.status_code == 422, response.text

    def test_preview_searches_the_whole_table_before_answering_absent(
        self, admin_client, db_session, project
    ):
        table = _seed_table(
            db_session, project, name="unresolved-key", df=pd.DataFrame({"x": range(501)})
        )
        response = admin_client.get(
            f"/api/tables/{table.id}/preview",
            params={"locator": json.dumps({"row_key": "not-in-table"})},
        )
        assert response.status_code == 200, response.text
        assert response.json()["rows"] == []

    def test_preview_no_params_serves_live(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Sanity: the existing no-params behaviour still works after
        # the resolver was bolted in.
        table = _seed_table(
            db_session, project, name="live-default", df=pd.DataFrame({"x": [1, 2]})
        )
        res = admin_client.get(f"/api/tables/{table.id}/preview")
        assert res.status_code == 200
        body = res.json()
        assert body["source"] == "transaction"
        assert body["transaction_id"] == str(table.live_transaction_id)
        assert len(body["rows"]) == 2

    def test_preview_locator_focuses_row_without_leaking_internal_columns(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(
            db_session,
            project,
            name="focused-row",
            df=pd.DataFrame({"name": ["Ada", "Grace"], "score": [10, 20]}),
        )
        rows = read_rows(db_session, table, limit=2, include_internal_columns=True).rows
        row_id = rows[1][INTERNAL_ROW_ID_COLUMN]

        res = admin_client.get(
            f"/api/tables/{table.id}/preview",
            params={"locator": json.dumps({"row_key": row_id})},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["rows"] == [{"name": "Grace", "score": 20}]
        assert INTERNAL_ROW_ID_COLUMN not in body["columns"]

    def test_preview_with_branch_reads_branch_head(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Seed two transactions; create a branch pointing at the
        # OLDER one. Reading via ``?branch=`` should return the
        # older snapshot, not the live (newest) one.
        table = _seed_table(db_session, project, name="branch-head", df=pd.DataFrame({"x": [1]}))
        first_txn_id = table.live_transaction_id
        # Second transaction (re-materialise the same table with new rows).
        table = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="branch-head",
            df=pd.DataFrame({"x": [10, 20, 30]}),
            source_filename="branch-head.csv",
            target_datatable_id=table.id,
        )
        assert table.live_transaction_id != first_txn_id

        branch = _add_branch(
            db_session, table, name="exploration", head_transaction_id=first_txn_id
        )

        res = admin_client.get(f"/api/tables/{table.id}/preview?branch={branch.id}")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["transaction_id"] == str(first_txn_id)
        assert body["rows"] == [{"x": 1}]

    def test_preview_with_as_of_transaction_serves_historical(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Same setup but pin via ``?as_of_transaction=`` directly,
        # without involving a branch.
        table = _seed_table(db_session, project, name="time-travel", df=pd.DataFrame({"x": [1]}))
        first_txn_id = table.live_transaction_id
        table = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="time-travel",
            df=pd.DataFrame({"x": [99]}),
            source_filename="time-travel.csv",
            target_datatable_id=table.id,
        )

        res = admin_client.get(f"/api/tables/{table.id}/preview?as_of_transaction={first_txn_id}")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["transaction_id"] == str(first_txn_id)
        assert body["rows"] == [{"x": 1}]

    def test_branch_plus_txn_outside_history_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Branch points at the OLD txn; caller asks for the NEW txn
        # together with that branch — the new txn is "ahead" of the
        # branch's head, so the resolver rejects.
        table = _seed_table(db_session, project, name="conflict", df=pd.DataFrame({"x": [1]}))
        old_txn = table.live_transaction_id
        table = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="conflict",
            df=pd.DataFrame({"x": [2]}),
            source_filename="conflict.csv",
            target_datatable_id=table.id,
        )
        new_txn = table.live_transaction_id
        branch = _add_branch(db_session, table, name="frozen", head_transaction_id=old_txn)

        res = admin_client.get(
            f"/api/tables/{table.id}/preview?branch={branch.id}&as_of_transaction={new_txn}"
        )
        assert res.status_code == 404
        assert "not reachable" in res.json()["detail"].lower()

    def test_divergent_branch_txn_rejected_via_parent_walk(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Reviewer-flagged scenario: two branches both forked from the
        # same root commit, each with a child commit. The committed_at
        # timestamp comparison would silently let a sibling-branch txn
        # through; the parent-pointer walk must reject it.

        table = _seed_table(db_session, project, name="divergent", df=pd.DataFrame({"x": [1]}))
        root_txn_id = table.live_transaction_id
        # Advance the table once so we have a real live txn beyond root.
        table = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="divergent",
            df=pd.DataFrame({"x": [2]}),
            source_filename="divergent.csv",
            target_datatable_id=table.id,
        )
        main_head = table.live_transaction_id
        # Hand-craft a sibling transaction whose parent is the same
        # root — simulates a branch that forked from root and got an
        # independent commit. Earlier committed_at than main_head, so
        # a timestamp-only check would silently accept it.
        sibling = DataTableTransaction(
            id=uuid.uuid4(),
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            parent_transaction_id=root_txn_id,
            transaction_type="snapshot",
            parquet_object_key="never-read/sibling.parquet",
            row_count=1,
            committed_at=datetime.now(timezone.utc) - timedelta(seconds=30),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key=f"sibling-{uuid.uuid4()}",
        )
        db_session.add(sibling)
        db_session.commit()
        # Branch A points at main_head (the table's live linear head).
        # Sibling lives outside A's history but on the same datatable.
        branch_a = _add_branch(db_session, table, name="branch-a", head_transaction_id=main_head)

        res = admin_client.get(
            f"/api/tables/{table.id}/preview?branch={branch_a.id}&as_of_transaction={sibling.id}"
        )
        assert res.status_code == 404, res.text
        assert "not reachable" in res.json()["detail"].lower()

    def test_archived_table_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Archived DataTables are operator-removed from the catalog —
        # the read path must not surface their historical rows even
        # to project members who happen to know a transaction id.
        table = _seed_table(db_session, project, name="will-archive", df=pd.DataFrame({"x": [1]}))
        txn_id = table.live_transaction_id
        table.archived_at = datetime.now(timezone.utc)
        db_session.add(table)
        db_session.commit()

        res = admin_client.get(f"/api/tables/{table.id}/preview?as_of_transaction={txn_id}")
        assert res.status_code == 404
        # Same generic error as a typo'd id — operators triage via
        # logs, not the response body, for "did this table exist?".
        assert "not found" in res.json()["detail"].lower()

    def test_archived_branch_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project, name="arch", df=pd.DataFrame({"x": [1]}))
        branch = _add_branch(
            db_session,
            table,
            name="dropped",
            head_transaction_id=table.live_transaction_id,
            archived=True,
        )

        res = admin_client.get(f"/api/tables/{table.id}/preview?branch={branch.id}")
        assert res.status_code == 404
        assert "archive" in res.json()["detail"].lower()

    def test_unknown_branch_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project, name="unknown-b", df=pd.DataFrame({"x": [1]}))
        res = admin_client.get(f"/api/tables/{table.id}/preview?branch={uuid.uuid4()}")
        assert res.status_code == 404

    def test_unknown_transaction_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project, name="unknown-t", df=pd.DataFrame({"x": [1]}))
        res = admin_client.get(f"/api/tables/{table.id}/preview?as_of_transaction={uuid.uuid4()}")
        assert res.status_code == 404

    def test_cross_table_transaction_id_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Two tables, each with their own transaction. Asking for
        # table_a's preview at table_b's transaction must 404, not
        # leak rows.
        a = _seed_table(db_session, project, name="cross-a", df=pd.DataFrame({"x": [1]}))
        b = _seed_table(db_session, project, name="cross-b", df=pd.DataFrame({"y": [1]}))
        # Find table_b's transaction id from the row.
        from sqlmodel import col, select

        b_txn = db_session.scalars(
            select(DataTableTransaction)
            .where(DataTableTransaction.datatable_id == b.id)
            .order_by(col(DataTableTransaction.committed_at).desc())
            .limit(1)
        ).first()
        assert b_txn is not None

        res = admin_client.get(f"/api/tables/{a.id}/preview?as_of_transaction={b_txn.id}")
        assert res.status_code == 404

    def test_branch_with_no_head_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_table(db_session, project, name="empty-branch", df=pd.DataFrame({"x": [1]}))
        branch = _add_branch(db_session, table, name="ghost", head_transaction_id=None)
        res = admin_client.get(f"/api/tables/{table.id}/preview?branch={branch.id}")
        assert res.status_code == 404
        assert "head" in res.json()["detail"].lower()
