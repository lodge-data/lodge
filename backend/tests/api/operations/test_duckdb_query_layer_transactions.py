"""Transaction and time-travel tests for the DuckDB query layer."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.duckdb import DuckDBQueryError, query_datatable, read_datatable_rows
from backend.core.tables.transactions import commit_snapshot
from backend.models.projects.projects import Project
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


class TestTimeTravel:
    def test_explicit_transaction_id_reads_historical(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [10, 20, 30]}), "duckdb_time")
        db_session.refresh(data_table)
        first_tx_id = data_table.live_transaction_id
        assert first_tx_id is not None

        commit_snapshot(
            db_session,
            datatable_id=data_table.id,
            df=pd.DataFrame({"x": [99]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="time-travel-overwrite",
        )
        db_session.commit()
        db_session.refresh(data_table)
        assert data_table.live_transaction_id != first_tx_id

        latest = read_datatable_rows(db_session, data_table)
        assert [row["x"] for row in latest.rows] == [99]

        historical = read_datatable_rows(db_session, data_table, transaction_id=first_tx_id)
        assert sorted(row["x"] for row in historical.rows) == [10, 20, 30]

    def test_schema_replacement_preserves_historical_snapshot(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [10]}), "duckdb_schema_time")
        db_session.refresh(data_table)
        first_tx_id = data_table.live_transaction_id
        assert first_tx_id is not None

        commit_snapshot(
            db_session,
            datatable_id=data_table.id,
            df=pd.DataFrame({"x": ["latest"], "y": ["new"]}),
            schema_snapshot=[
                {"name": "x", "type": "TEXT"},
                {"name": "y", "type": "TEXT"},
            ],
            idempotency_key="schema-replacement",
        )
        db_session.commit()
        db_session.refresh(data_table)

        latest = read_datatable_rows(db_session, data_table)
        historical = read_datatable_rows(db_session, data_table, transaction_id=first_tx_id)
        assert latest.rows == [{"x": "latest", "y": "new"}]
        assert historical.rows == [{"x": 10}]

    def test_cross_table_transaction_id_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table_a = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_xa")
        db_session.refresh(data_table_a)
        data_table_b = ingest(db_session, project, pd.DataFrame({"x": [2]}), "duckdb_xb")
        db_session.refresh(data_table_b)

        with pytest.raises(DuckDBQueryError):
            query_datatable(
                db_session,
                data_table_a,
                "SELECT * FROM dt",
                transaction_id=data_table_b.live_transaction_id,
            )

    def test_unknown_transaction_id_raises(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_unk")
        db_session.refresh(data_table)

        with pytest.raises(DuckDBQueryError):
            query_datatable(
                db_session,
                data_table,
                "SELECT * FROM dt",
                transaction_id=uuid.uuid4(),
            )
