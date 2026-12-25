"""Native reads must resolve the ACTIVE FILE SET, never one commit's blob.

A DataTable's rows live across every active ``data_table_files`` row.
``DataTableTransaction.parquet_object_key`` equals the whole table only for
snapshot commits; an append or upsert commit owns just its own delta. Two
production defects came out of conflating the two:

- ``_register_datatables`` (the multi-table path behind every agent SQL tool,
  ontology mapping, SQL transform, and column-stats read) registered the
  resolved transaction's blob. A connector that streamed 1,455 rows across
  many append batches answered ``SELECT count(*)`` with the final batch's row
  count, and reported success while doing it.
- ``read_datatable_arrow`` merged the file set with
  ``promote_options="default"``, which refuses to unify int64 with double.
  Independent append batches infer their own types (an all-null
  ``status_code`` batch lands as DOUBLE, a populated one as INT64), so the
  merge raised ArrowTypeError — taking down transform stage inputs AND
  compaction, which is what would otherwise have healed the file set.

Both are silent-wrong-data / unrecoverable-table classes of bug, so they get
contract tests.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pandas as pd
import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.duckdb import (
    QueryExecutionError,
    query_datatable,
    query_multi_table,
    read_datatable_arrow,
)
from backend.core.tables.storage.tenant import DataTableTenantScopeError
from backend.core.tables.transactions import commit_append
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def native_active_file_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")


def _tenant_scoped_storage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> LocalFilesystemBackend:
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")
    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)
    inner = LocalFilesystemBackend(tmp_path, signing_secret="test-signing-secret-32-chars")
    scoped = TenantScopedBackend(inner)
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: scoped,
    )
    return inner


def _append(session: Session, dt, df: pd.DataFrame, key: str) -> None:
    """Commit one append batch, leaving its file uncompacted.

    ``enqueue_compaction=False`` keeps each batch as its own active file,
    which is the state a mid-run connector table is actually in.
    """
    from backend.core.tables.ingestion.core import build_schema_snapshot

    commit_append(
        session,
        datatable_id=dt.id,
        df=df,
        # Per-batch snapshot, exactly as ``tabular_sync`` does it — this is
        # how a batch's own type inference reaches the parquet writer.
        schema_snapshot=build_schema_snapshot(df),
        idempotency_key=key,
        enqueue_compaction=False,
    )
    session.commit()
    session.refresh(dt)


class TestAppendBuiltTableIsFullyReadable:
    def test_multi_table_sql_binds_table_tenant_without_ambient_context(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        inner = _tenant_scoped_storage(monkeypatch, tmp_path)
        with tenant_scope(None):
            dt = ingest(
                db_session,
                project,
                pd.DataFrame({"school": ["A", "B"]}),
                "tenant_scoped_agent_output",
            )
            result = query_multi_table(
                db_session,
                f'SELECT count(*) AS n FROM "{dt.pg_table_name}"',
                [dt],
            )

        assert result.rows == [{"n": 2}]
        assert len(list(inner.list(f"tenants/{project.tenant_id}/datatables/"))) == 1

    def test_multi_table_sql_rejects_wrong_ambient_tenant(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        _tenant_scoped_storage(monkeypatch, tmp_path)
        with tenant_scope(None):
            dt = ingest(
                db_session,
                project,
                pd.DataFrame({"school": ["A"]}),
                "wrong_tenant_agent_output",
            )
            # Read before entering the other tenant, where row security hides
            # this table's catalog row.
            table_name = dt.pg_table_name

        with tenant_scope(uuid.uuid4()):
            with pytest.raises(DataTableTenantScopeError, match="does not match"):
                query_multi_table(
                    db_session,
                    f'SELECT count(*) AS n FROM "{table_name}"',
                    [dt],
                )

    def test_multi_table_sql_rejects_tables_from_different_tenants(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        _tenant_scoped_storage(monkeypatch, tmp_path)
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"school": ["A"]}),
            "mixed_tenant_agent_output",
        )
        other_tenant_table = dt.model_copy(update={"id": uuid.uuid4(), "tenant_id": uuid.uuid4()})

        with pytest.raises(QueryExecutionError, match="different tenant scopes"):
            query_multi_table(db_session, "SELECT 1", [dt, other_tenant_table])

    def test_multi_table_sql_sees_every_append_not_just_the_last(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The 15-rows-out-of-1,455 defect, in miniature."""
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["p0", "p1"], "status_code": [200, 200]}),
            "connector_pages_append",
        )
        db_session.refresh(dt)

        _append(
            db_session,
            dt,
            pd.DataFrame({"url": ["p2", "p3", "p4"], "status_code": [200, 404, 200]}),
            "batch-1",
        )
        # The final batch is deliberately the smallest: if the reader falls
        # back to the live transaction's blob it returns 1, not 6.
        _append(
            db_session,
            dt,
            pd.DataFrame({"url": ["p5"], "status_code": [200]}),
            "batch-2",
        )

        result = query_multi_table(
            db_session,
            f'SELECT count(*) AS n FROM "{dt.pg_table_name}"',
            [dt],
        )
        assert result.rows[0]["n"] == 6

        urls = query_multi_table(
            db_session,
            f'SELECT url FROM "{dt.pg_table_name}" ORDER BY url',
            [dt],
        )
        assert [r["url"] for r in urls.rows] == ["p0", "p1", "p2", "p3", "p4", "p5"]

    def test_single_and_multi_table_paths_agree(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The two read plans must not disagree about what the table holds."""
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["a"], "status_code": [200]}),
            "connector_pages_agree",
        )
        db_session.refresh(dt)
        _append(
            db_session,
            dt,
            pd.DataFrame({"url": ["b", "c"], "status_code": [200, 500]}),
            "agree-1",
        )

        single = query_datatable(db_session, dt, "SELECT count(*) AS n FROM dt")
        multi = query_multi_table(
            db_session,
            f'SELECT count(*) AS n FROM "{dt.pg_table_name}"',
            [dt],
        )
        arrow = read_datatable_arrow(db_session, dt)

        assert single.rows[0]["n"] == 3
        assert multi.rows[0]["n"] == 3
        assert arrow.num_rows == 3

    def test_joins_across_registered_tables_see_full_append_history(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A join is where a truncated registration does the quietest damage."""
        pages = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["u1"], "status_code": [200]}),
            "join_pages",
        )
        db_session.refresh(pages)
        _append(
            db_session,
            pages,
            pd.DataFrame({"url": ["u2", "u3"], "status_code": [200, 200]}),
            "join-pages-1",
        )

        labels = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["u1", "u2", "u3"], "team": ["x", "y", "z"]}),
            "join_labels",
        )
        db_session.refresh(labels)

        result = query_multi_table(
            db_session,
            f'SELECT p.url, l.team FROM "{pages.pg_table_name}" p '
            f'JOIN "{labels.pg_table_name}" l ON l.url = p.url ORDER BY p.url',
            [pages, labels],
        )
        assert [(r["url"], r["team"]) for r in result.rows] == [
            ("u1", "x"),
            ("u2", "y"),
            ("u3", "z"),
        ]


class TestBatchesWithDivergentTypeInferenceStillMerge:
    """Independent batches infer their own column types; reads must survive it."""

    def test_arrow_merge_widens_int_and_double_batches(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["p0"], "status_code": [200]}),
            "mixed_status_arrow",
        )
        db_session.refresh(dt)
        # An all-null batch: every fetch in it failed before a response.
        # pandas infers float64, so this file's parquet column is DOUBLE
        # while the first file's is INT64.
        _append(
            db_session,
            dt,
            pd.DataFrame(
                {
                    "url": ["p1", "p2"],
                    "status_code": pd.array([None, None], dtype="float64"),
                }
            ),
            "mixed-null-batch",
        )

        table = read_datatable_arrow(db_session, dt)

        assert table.num_rows == 3
        assert sorted(table.column("url").to_pylist()) == ["p0", "p1", "p2"]
        # Widened to the common numeric type rather than raising.
        assert table.schema.field("status_code").type == "double"

    def test_sql_reads_survive_divergent_type_inference(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["p0"], "status_code": [200]}),
            "mixed_status_sql",
        )
        db_session.refresh(dt)
        _append(
            db_session,
            dt,
            pd.DataFrame(
                {
                    "url": ["p1"],
                    "status_code": pd.array([None], dtype="float64"),
                }
            ),
            "mixed-sql-null-batch",
        )

        result = query_multi_table(
            db_session,
            f'SELECT count(*) AS n, count(status_code) AS ok FROM "{dt.pg_table_name}"',
            [dt],
        )
        assert result.rows[0]["n"] == 2
        assert result.rows[0]["ok"] == 1


class TestStorageHealthChecksEveryActiveFile:
    """The health signal must not call an append-built table healthy when an
    earlier batch's blob is gone. Checking only the live transaction's blob
    reports ``available`` for exactly the table this signal exists to catch."""

    def test_missing_earlier_append_blob_is_reported(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        from backend.api.foundry_web_corpus.storage import table_storage_status
        from backend.models.tables.transactions import DataTableTransaction
        from backend.modules.object_storage.factory import get_object_storage

        dt = ingest(
            db_session,
            project,
            pd.DataFrame({"url": ["p0"], "status_code": [200]}),
            "health_append_table",
        )
        db_session.refresh(dt)
        first_blob = db_session.get(DataTableTransaction, dt.live_transaction_id).parquet_object_key
        _append(
            db_session,
            dt,
            pd.DataFrame({"url": ["p1"], "status_code": [200]}),
            "health-batch-1",
        )
        live_tx = db_session.get(DataTableTransaction, dt.live_transaction_id)

        assert table_storage_status(db_session, dt, live_tx) == ("available", None)

        # Lose the FIRST batch's blob. The live transaction's own blob — the
        # only thing the old check looked at — is still present.
        get_object_storage().delete(first_blob)
        assert get_object_storage().exists(live_tx.parquet_object_key)

        status, error = table_storage_status(db_session, dt, live_tx)

        assert status == "missing_blob"
        assert error is not None
