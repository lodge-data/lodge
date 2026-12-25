"""Closing a file preserves storage pins without rewriting its reference group."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.storage.archive import archive_to_parquet
from backend.models.assets.versions import AssetVersion
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.integration.tabular.test_table_row_rule_backfill import world as world

pytestmark = pytest.mark.integration


def test_closing_file_preserves_pins_and_revision_evidence(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        archive = archive_to_parquet(session, w.table_id)
        table = session.get(DataTable, w.table_id)
        begin = session.get(DataTableTransaction, table.live_transaction_id)
        file = DataTableFile(
            tenant_id=w.f.tenant,
            datatable_id=w.table_id,
            content="data",
            parquet_object_key=archive.key,
            begin_transaction_id=begin.id,
        )
        session.add(file)
        version = AssetVersion(
            tenant_id=w.f.tenant,
            asset_kind="datatable",
            asset_id=w.table_id,
            snapshot={"live_transaction_id": str(begin.id)},
        )
        session.add(version)
        end = DataTableTransaction(
            tenant_id=w.f.tenant,
            datatable_id=w.table_id,
            transaction_type="snapshot",
            parquet_object_key=archive.key,
            committed_at=begin.committed_at + timedelta(seconds=1),
            idempotency_key=str(uuid.uuid4()),
        )
        session.add(end)
        session.flush()
        refs = text(
            "SELECT object_key,ctid::text FROM lodge_private.table_storage_references "
            "WHERE source_relation='data_table_files' AND source_id=:s ORDER BY object_key"
        )
        before = session.execute(refs, {"s": file.id}).all()
        assert before
        session.execute(
            text("CREATE TEMP TABLE retention_revision_calls(source uuid, revision uuid)")
        )
        definition = session.scalar(
            text(
                "SELECT pg_get_functiondef("
                "'lodge_private.table_storage_capture_revision(uuid,uuid,text,uuid,uuid)'"
                "::regprocedure)"
            )
        )
        assert definition.count("BEGIN\n") == 1
        session.execute(
            text(
                definition.replace(
                    "BEGIN\n",
                    "BEGIN\n INSERT INTO pg_temp.retention_revision_calls "
                    "VALUES (p_source,p_transaction);\n",
                )
            )
        )
        file.end_transaction_id = end.id
        file.size_bytes = 1024
        file.row_count = 20
        session.add(file)
        session.flush()
        assert session.execute(refs, {"s": file.id}).all() == before
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM retention_revision_calls WHERE source=:s AND revision=:r"
                ),
                {"s": version.id, "r": begin.id},
            )
            > 0
        )
        # A real source change must still rebuild the reference group.
        file.metadata_json = {"archived_parquet_key": archive.key}
        session.add(file)
        session.flush()
        after = session.execute(refs, {"s": file.id}).all()
        assert [key for key, _ in after] == [key for key, _ in before]
        assert after != before
        file_id = file.id
        session.delete(file)
        session.flush()
        assert not session.execute(refs, {"s": file_id}).all()
        assert session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_references "
                "WHERE source_relation='asset_versions' AND source_id=:s AND object_key=:key)"
            ),
            {"s": version.id, "key": archive.key},
        )
        session.rollback()
