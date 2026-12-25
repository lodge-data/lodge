"""Archived tables retain complete authenticated row evidence across rule changes."""

from __future__ import annotations

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.storage.archive import DataTableArchiveError, archive_to_parquet
from backend.core.tables.storage.parquet import read_parquet_blob_as_arrow
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions import commit_snapshot
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.table_row_access import (
    apply_table_row_rule,
    row_signer,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)

pytestmark = pytest.mark.integration


def test_archive_only_backfill_keeps_rows_ids_and_independent_evidence(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        frame = pd.DataFrame(
            {
                "id": range(10),
                "name": list("abcdefghij"),
                "score": pd.array([None, 2**55 + 1, *range(2, 10)], dtype="Int64"),
                "__lodge_access_tuple": w.tuples,
            }
        )
        commit_snapshot(
            session,
            datatable_id=table.id,
            df=frame,
            schema_snapshot=table.columns,
            idempotency_key="nullable-integers",
        )
        session.commit()
        first = save_rule(session, w, key="first", name="Archived first")
        apply_table_row_rule(session, w.f.project, first, _progress(w, session))
        complete_rule(session, first)
        table = session.get(DataTable, w.table_id)
        before = read_datatable_arrow(session, table)
        first_archive = archive_to_parquet(session, table.id)
        session.commit()
        with datatable_storage_scope(table.tenant_id):
            archived = read_parquet_blob_as_arrow(first_archive.key)
        assert archived.to_pylist() == before.to_pylist()
        signer = row_signer(session, w.f.project, table.id)
        assert all(signer.sources(row) for row in archived.to_pylist())
        # Only the archive remains a readable source. Old file entries are not
        # authoritative when the live head is absent.
        table.live_transaction_id = None
        session.add(table)
        session.commit()
        second = save_rule(session, w, key="second", name="Archived second")
        result = apply_table_row_rule(session, w.f.project, second, _progress(w, session))
        assert result["scanned"] == 10
        complete_rule(session, second)
        session.refresh(table)
        after = read_datatable_arrow(session, table)
        assert after.num_rows == 10
        assert after.column("__row_id").to_pylist() == before.column("__row_id").to_pylist()
        assert table.archived_parquet_key != first_archive.key
        with datatable_storage_scope(table.tenant_id):
            replacement = read_parquet_blob_as_arrow(table.archived_parquet_key)
            original = read_parquet_blob_as_arrow(first_archive.key)
        assert replacement.to_pylist() == after.to_pylist()
        assert original.equals(archived)
        assert all(
            f"rule:{second.id}" in signer.sources(row)["read"] for row in replacement.to_pylist()
        )


def test_archive_rejects_changed_head_without_replacing_previous_key(world, monkeypatch):
    from backend.core.tables.storage import archive

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        previous = archive_to_parquet(session, table.id)
        session.commit()
        write = archive._write_archive

        def changed(*args, **kwargs):
            count = write(*args, **kwargs)
            session.execute(
                text("UPDATE data_tables SET live_transaction_id=NULL WHERE id=:id"),
                {"id": table.id},
            )
            return count

        monkeypatch.setattr(archive, "_write_archive", changed)
        with pytest.raises(DataTableArchiveError, match="changed"):
            archive_to_parquet(session, table.id)
        session.rollback()
        session.refresh(table)
        assert table.archived_parquet_key == previous.key
