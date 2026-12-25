from __future__ import annotations

import uuid
from contextlib import contextmanager

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.tables.transactions import commit_snapshot, commit_upsert
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project
from backend.models.tables.restore_runs import DataTableRestoreRun
from backend.models.tables.transactions import TRANSACTION_TYPE_SNAPSHOT, DataTableTransaction
from backend.tests.api.tabular.table_transaction_test_helpers import make_datatable

pytestmark = pytest.mark.integration


def _stored_totals(session: Session, datatable_id: uuid.UUID) -> list[int | None]:
    """The recorded row total of each of a table's transactions, newest first."""
    return list(
        session.exec(
            select(DataTableTransaction.effective_row_count)
            .where(DataTableTransaction.datatable_id == datatable_id)
            .order_by(
                col(DataTableTransaction.committed_at).desc(),
                col(DataTableTransaction.created_at).desc(),
            )
        ).all()
    )


class TestTransactionApi:
    def test_list_transactions_newest_first(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "api_list")
        db_session.add(dt)
        db_session.commit()

        for i in range(3):
            commit_snapshot(
                db_session,
                datatable_id=dt.id,
                df=pd.DataFrame({"x": [i]}),
                schema_snapshot=[{"name": "x", "type": "BIGINT"}],
                idempotency_key=f"k-{i}",
            )
            db_session.commit()

        res = admin_client.get(f"/api/tables/{dt.id}/transactions")
        assert res.status_code == 200, res.text
        body = res.json()
        assert len(body) == 3
        timestamps = [row["committed_at"] for row in body]
        assert timestamps == sorted(timestamps, reverse=True)
        # A person never gets the stored total: it counts rows they may not see.
        assert [row["effective_row_count"] for row in body] == [None, None, None]
        assert _stored_totals(db_session, dt.id) == [1, 1, 1]
        assert body[0]["is_current"] is True

    def test_preview_transaction_reads_parquet(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "api_prev")
        db_session.add(dt)
        db_session.commit()

        first = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [10, 20, 30]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="orig",
        )
        db_session.commit()

        # Mutate the table with a second commit — the time-travel
        # read should return the FIRST commit's rows, not the
        # latest state.
        commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [99]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="overwrite",
        )
        db_session.commit()

        res = admin_client.get(f"/api/tables/{dt.id}/transactions/{first.transaction_id}/preview")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["transaction_id"] == str(first.transaction_id)
        assert body["transaction_type"] == TRANSACTION_TYPE_SNAPSHOT
        # The stored total counts rows the reader may not see, so it is not stated.
        assert body["total_rows"] is None
        assert body["source"] == "parquet_transaction"
        # The historical rows, not the latest.
        assert [r["x"] for r in body["rows"]] == [10, 20, 30]

    def test_upsert_stores_the_exact_total_and_the_list_withholds_it(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "api_upsert_totals")
        dt.columns = [
            {"name": "id", "type": "BIGINT"},
            {"name": "x", "type": "BIGINT"},
        ]
        dt.pk_columns = ["id"]
        db_session.add(dt)
        db_session.commit()

        schema = dt.columns
        commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [1, 2], "x": [10, 20]}),
            schema_snapshot=schema,
            idempotency_key="upsert-total-source",
        )
        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [2, 3], "x": [200, 30]}),
            schema_snapshot=schema,
            idempotency_key="upsert-total-change",
        )
        db_session.commit()

        response = admin_client.get(f"/api/tables/{dt.id}/transactions")
        assert response.status_code == 200, response.text
        assert [row["effective_row_count"] for row in response.json()] == [None, None]
        assert _stored_totals(db_session, dt.id) == [3, 2]

    def test_preview_cross_table_transaction_returns_404(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        """A transaction id from a different DataTable accessed via
        the URL must NOT leak rows. Defense against URL swap."""
        dt_a = make_datatable(project, "api_xa")
        dt_b = make_datatable(project, "api_xb")
        db_session.add(dt_a)
        db_session.add(dt_b)
        db_session.commit()

        tx_b = commit_snapshot(
            db_session,
            datatable_id=dt_b.id,
            df=pd.DataFrame({"x": [1]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="b-only",
        )
        db_session.commit()

        # Accessing dt_b's transaction through dt_a's URL must 404.
        res = admin_client.get(f"/api/tables/{dt_a.id}/transactions/{tx_b.transaction_id}/preview")
        assert res.status_code == 404, res.text

    def test_preview_unknown_transaction_returns_404(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "api_404")
        db_session.add(dt)
        db_session.commit()

        bogus = uuid.uuid4()
        res = admin_client.get(f"/api/tables/{dt.id}/transactions/{bogus}/preview")
        assert res.status_code == 404

    def test_restore_creates_a_new_complete_transaction_and_preserves_history(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        dt = make_datatable(project, "api_restore")
        db_session.add(dt)
        db_session.commit()
        original = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [10, 20, 30]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="restore-source",
        )
        current = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [99]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="restore-current",
        )
        db_session.commit()

        from backend.workers.operations import datatable_restores

        monkeypatch.setattr(datatable_restores.run_datatable_restore, "send", lambda _run_id: None)
        response = admin_client.post(
            f"/api/tables/{dt.id}/transactions/{original.transaction_id}/restore"
        )
        assert response.status_code == 202, response.text
        run_id = uuid.UUID(response.json()["id"])

        @contextmanager
        def worker_session():
            yield db_session

        monkeypatch.setattr(datatable_restores.runtime, "get_session", worker_session)

        datatable_restores._run(run_id)

        db_session.expire_all()
        restored = db_session.get(type(dt), dt.id)
        run = db_session.get(DataTableRestoreRun, run_id)
        assert restored is not None
        assert restored.row_count == 3
        assert restored.live_transaction_id not in {
            original.transaction_id,
            current.transaction_id,
        }
        assert run is not None
        assert run.status == "succeeded"
        assert run.restored_transaction_id == restored.live_transaction_id
        rows = admin_client.get(f"/api/tables/{dt.id}/transactions").json()
        assert len(rows) == 3
        assert _stored_totals(db_session, dt.id)[0] == 3

    def test_restore_rejects_cross_table_transaction(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        left = make_datatable(project, "restore_left")
        right = make_datatable(project, "restore_right")
        db_session.add(left)
        db_session.add(right)
        db_session.commit()
        right_tx = commit_snapshot(
            db_session,
            datatable_id=right.id,
            df=pd.DataFrame({"x": [1]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="right-only",
        )
        db_session.commit()

        response = admin_client.post(
            f"/api/tables/{left.id}/transactions/{right_tx.transaction_id}/restore"
        )
        assert response.status_code == 404

    def test_restore_worker_refuses_connector_that_started_after_queue(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        connector = ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="http_dataset",
            display_name="Restore race connector",
            credentials_encrypted="{}",
            config_json={},
        )
        table = make_datatable(project, "restore_race")
        db_session.add_all([connector, table])
        db_session.commit()
        table.connector_config_id = connector.id
        original = commit_snapshot(
            db_session,
            datatable_id=table.id,
            df=pd.DataFrame({"x": [1, 2]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="race-source",
        )
        current = commit_snapshot(
            db_session,
            datatable_id=table.id,
            df=pd.DataFrame({"x": [99]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="race-current",
        )
        db_session.commit()

        from backend.workers.operations import datatable_restores

        monkeypatch.setattr(datatable_restores.run_datatable_restore, "send", lambda _run_id: None)
        response = admin_client.post(
            f"/api/tables/{table.id}/transactions/{original.transaction_id}/restore"
        )
        assert response.status_code == 202, response.text
        run_id = uuid.UUID(response.json()["id"])
        db_session.add(
            IngestionJob(
                tenant_id=project.tenant_id,
                project_id=project.id,
                started_by=admin_user.id,
                connector_id=connector.id,
                job_type="connector_sync",
                status="running",
            )
        )
        db_session.commit()

        @contextmanager
        def worker_session():
            yield db_session

        monkeypatch.setattr(datatable_restores.runtime, "get_session", worker_session)
        with pytest.raises(RuntimeError, match="connector began writing"):
            datatable_restores._run(run_id)

        db_session.expire_all()
        preserved = db_session.get(type(table), table.id)
        assert preserved is not None
        assert preserved.live_transaction_id == current.transaction_id
        assert preserved.row_count == 1
