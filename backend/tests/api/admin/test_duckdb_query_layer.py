"""Basic read tests for the DuckDB query layer.

Covers:

- ``query_datatable`` runs SELECTs against the live transaction's
  Parquet via DuckDB; predicates + projections push down so
  partial reads don't materialise the whole frame.
- ``read_datatable_rows`` returns the same shape as the existing
  Postgres-backed live read for the same data.
- A DataTable with no ``live_transaction_id`` raises
  :class:`NoLiveTransactionError` so the caller can decide
  whether to fall back to the legacy Postgres projection.
"""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.duckdb import (
    NoLiveTransactionError,
    query_datatable,
    read_datatable_rows,
)
from backend.core.tables.transactions import commit_upsert
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


class TestQueryDatatable:
    def test_select_star_returns_all_rows(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        df = pd.DataFrame({"x": [1, 2, 3], "label": ["a", "b", "c"]})
        dt = ingest(db_session, project, df, "duckdb_select")
        db_session.refresh(dt)

        result = query_datatable(db_session, dt, "SELECT * FROM dt ORDER BY x")
        assert result.columns == ["x", "label"]
        assert [r["x"] for r in result.rows] == [1, 2, 3]
        assert [r["label"] for r in result.rows] == ["a", "b", "c"]

    def test_predicate_pushdown(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        df = pd.DataFrame({"x": [1, 2, 3, 4, 5], "label": list("abcde")})
        dt = ingest(db_session, project, df, "duckdb_pred")
        db_session.refresh(dt)

        result = query_datatable(
            db_session,
            dt,
            "SELECT label FROM dt WHERE x > ? ORDER BY x",
            params=[2],
        )
        assert result.columns == ["label"]
        assert [r["label"] for r in result.rows] == ["c", "d", "e"]

    def test_read_datatable_rows_with_limit(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        df = pd.DataFrame({"x": list(range(10))})
        dt = ingest(db_session, project, df, "duckdb_limit")
        db_session.refresh(dt)

        result = read_datatable_rows(db_session, dt, limit=3)
        assert len(result.rows) == 3
        # Note: DuckDB on a Parquet file with no ORDER BY returns
        # rows in the file's row-group order, which matches the
        # ingest order for our writer.
        assert result.rows[0]["x"] == 0

    def test_read_datatable_rows_handles_upsert_files_with_missing_internal_columns(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = ingest(
            db_session,
            project,
            pd.DataFrame(
                {
                    "ticker": ["AAPL", "AAPL", "MSFT"],
                    "date": ["2026-05-20", "2026-05-21", "2026-05-20"],
                    "close": [198.0, 199.0, 420.0],
                }
            ),
            "duckdb_upsert_schema_by_name",
        )
        dt.pk_columns = ["ticker", "date"]
        db_session.add(dt)
        db_session.commit()
        db_session.refresh(dt)

        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame(
                {
                    "ticker": ["AAPL", "NVDA"],
                    "date": ["2026-05-21", "2026-05-20"],
                    "close": [201.5, 1120.0],
                }
            ),
            schema_snapshot=dt.columns,
            idempotency_key="upsert-missing-internal-columns",
            key_columns=["ticker", "date"],
        )
        db_session.commit()
        db_session.refresh(dt)

        result = read_datatable_rows(db_session, dt)
        rows = {(row["ticker"], row["date"]): row["close"] for row in result.rows}

        assert rows == {
            ("AAPL", "2026-05-20"): 198.0,
            ("AAPL", "2026-05-21"): 201.5,
            ("MSFT", "2026-05-20"): 420.0,
            ("NVDA", "2026-05-20"): 1120.0,
        }
        assert "__row_id" not in result.columns

    def test_no_live_transaction_raises(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # Construct a DataTable manually without going through
        # the ingest path, so live_transaction_id stays NULL.
        dt = DataTable(
            project_id=project.id,
            tenant_id=project.tenant_id,
            display_name="no_tx",
            pg_table_name=f"data_{project.id.hex[:8]}_no_tx",
            columns=[],
            row_count=0,
            source_filename="no_tx.csv",
            status="active",
        )
        db_session.add(dt)
        db_session.commit()

        with pytest.raises(NoLiveTransactionError):
            query_datatable(db_session, dt, "SELECT 1 AS one FROM dt")


class TestUpsertKeyColumnProjection:
    """The delete-position scan must not decode non-key columns.

    It used to load every active file in full to compare one key column; on a
    table whose rows carry ~1MB of fetched HTML that re-decoded gigabytes per
    32-row commit and OOM-killed the worker at 9GB mid-crawl. Projection must
    not change WHICH positions match -- ordinals are per file and column
    projection preserves row order -- so this pins the behaviour on a
    multi-file upsert with a wide payload column.
    """

    def test_upsert_positions_identical_under_projection(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        wide = "x" * 50_000
        dt = ingest(
            db_session,
            project,
            pd.DataFrame(
                {"url": ["a", "b", "c"], "body": [wide, wide, wide], "n": [1, 2, 3]}
            ),
            "upsert_projection",
        )
        dt.pk_columns = ["url"]
        db_session.add(dt)
        db_session.commit()
        db_session.refresh(dt)

        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"url": ["b", "d"], "body": [wide, wide], "n": [20, 4]}),
            schema_snapshot=dt.columns,
            idempotency_key="proj-1",
            key_columns=["url"],
        )
        db_session.commit()
        db_session.refresh(dt)

        rows = {r["url"]: r["n"] for r in read_datatable_rows(db_session, dt).rows}
        assert rows == {"a": 1, "b": 20, "c": 3, "d": 4}
