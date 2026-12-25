from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.ingestion.core import (
    compute_content_hash,
    create_table_from_dataframe,
    sanitize_and_deduplicate_columns,
)
from backend.models.projects.projects import Project
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_SNAPSHOT,
    DataTableTransaction,
)

pytestmark = pytest.mark.integration


class TestIngestEmitsTransaction:
    def test_create_table_from_dataframe_writes_transaction(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
        h = compute_content_hash(b"a,b\n1,x\n2,y\n")

        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="ingest_tx",
            df=df,
            source_filename="ingest_tx.csv",
            content_hash=h,
        )

        # Refresh the DataTable to pick up the live_transaction_id
        # the ingest path set inside its nested savepoint.
        db_session.refresh(dt)
        assert dt.live_transaction_id is not None

        tx = db_session.get(DataTableTransaction, dt.live_transaction_id)
        assert tx is not None
        assert tx.transaction_type == TRANSACTION_TYPE_SNAPSHOT
        assert tx.row_count == 2
        # Idempotency key reuses the content_hash so a duplicate
        # ingest collapses at the transaction layer too.
        assert tx.idempotency_key == h


class TestIngestRowId:
    """Every fresh ingest gets a Lodge-internal ``__row_id``
    column populated with random UUID4 strings. Cross-workspace
    filters reference rows by this id so a spreadsheet selection
    can target the same row a spatial data workflow represents.
    """

    def test_ingest_injects_row_id_column(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN

        df = pd.DataFrame({"a": [1, 2, 3]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())

        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="rowid_basic",
            df=df,
            source_filename="rowid_basic.csv",
        )
        db_session.refresh(dt)

        column_names = {c["name"] for c in dt.columns if isinstance(c, dict)}
        assert INTERNAL_ROW_ID_COLUMN in column_names
        # Type metadata is TEXT (UUIDs are stringified).
        meta = next(c for c in dt.columns if c.get("name") == INTERNAL_ROW_ID_COLUMN)
        assert meta["type"] == "TEXT"

    def test_ingest_row_ids_are_unique_uuids(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # Read back the Parquet snapshot and verify each row has a
        # distinct UUID string. We hit the same DuckDB query path
        # spatial consumers use so the test exercises the
        # round-trip rather than the in-memory df.
        from backend.core.tables.duckdb import query_datatable
        from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN

        df = pd.DataFrame({"a": [1, 2, 3, 4, 5]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="rowid_unique",
            df=df,
            source_filename="rowid_unique.csv",
        )
        db_session.refresh(dt)

        result = query_datatable(
            db_session,
            dt,
            f'SELECT "{INTERNAL_ROW_ID_COLUMN}" AS rid FROM dt',
        )
        ids = [row["rid"] for row in result.rows]
        assert len(ids) == 5
        assert all(isinstance(rid, str) and len(rid) == 36 for rid in ids)
        assert len(set(ids)) == 5  # all distinct

    def test_ingest_preserves_existing_row_id(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # Defensive branch: when a DataFrame already carries
        # ``__row_id`` (e.g. a transform that explicitly preserved
        # row identity), the injection is a no-op. Note: the CSV /
        # Excel upload path runs ``sanitize_and_deduplicate_columns``
        # which strips the leading underscores, so this branch only
        # ever fires for callers that bypass that sanitization
        # (transforms emitting Lodge-internal columns directly).
        from backend.core.tables.duckdb import query_datatable
        from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN

        df = pd.DataFrame(
            {
                "a": [1, 2],
                INTERNAL_ROW_ID_COLUMN: [
                    "11111111-1111-1111-1111-111111111111",
                    "22222222-2222-2222-2222-222222222222",
                ],
            }
        )
        # Intentionally NOT calling sanitize_and_deduplicate_columns:
        # this test exercises the transform-style ingest path that
        # passes already-validated column names straight through.
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="rowid_preserve",
            df=df,
            source_filename="rowid_preserve.csv",
        )
        db_session.refresh(dt)

        result = query_datatable(
            db_session,
            dt,
            f'SELECT "{INTERNAL_ROW_ID_COLUMN}" AS rid FROM dt ORDER BY a',
        )
        assert [row["rid"] for row in result.rows] == [
            "11111111-1111-1111-1111-111111111111",
            "22222222-2222-2222-2222-222222222222",
        ]

    def test_ingest_overwrites_malformed_row_id(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # When a caller pre-populates ``__row_id`` with values that
        # collide / are nullish / aren't strings, ingest overwrites
        # the column with fresh UUIDs. Partial trust would let a
        # buggy transform produce a DataTable whose row identifiers
        # silently collide -- breaking every cross-workspace join
        # downstream.
        from backend.core.tables.duckdb import query_datatable
        from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN

        df = pd.DataFrame(
            {
                "a": [1, 2, 3],
                INTERNAL_ROW_ID_COLUMN: ["dup", "dup", "dup"],
            }
        )
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="rowid_overwrite",
            df=df,
            source_filename="rowid_overwrite.csv",
        )
        db_session.refresh(dt)

        result = query_datatable(
            db_session,
            dt,
            f'SELECT "{INTERNAL_ROW_ID_COLUMN}" AS rid FROM dt',
        )
        ids = [row["rid"] for row in result.rows]
        # Fresh UUIDs assigned -- the colliding "dup" placeholders
        # were thrown away.
        assert all(isinstance(rid, str) and len(rid) == 36 for rid in ids)
        assert "dup" not in ids
        assert len(set(ids)) == 3
