"""Physical file ownership must not retain unrelated sibling storage."""

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.storage.archive import archive_to_parquet
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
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


def test_file_pins_only_its_storage_and_explicit_metadata_references(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        first = archive_to_parquet(session, w.table_id)
        session.commit()
        sibling = archive_to_parquet(session, w.table_id)
        session.commit()
        table = session.get(DataTable, w.table_id)
        file = DataTableFile(
            tenant_id=w.f.tenant,
            datatable_id=w.table_id,
            content="data",
            parquet_object_key=first.key,
            begin_transaction_id=table.live_transaction_id,
        )
        session.add(file)
        session.flush()

        def keys():
            return set(
                session.scalars(
                    text(
                        "SELECT object_key FROM lodge_private.table_storage_references "
                        "WHERE source_relation='data_table_files' AND source_id=:s"
                    ),
                    {"s": file.id},
                )
            )

        assert keys() == {first.key}
        assert session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_table_objects "
                "WHERE table_id=:t AND object_key=:key)"
            ),
            {"t": w.table_id, "key": first.key},
        )
        # A nested table dependency still retains its referenced table's objects.
        file.metadata_json = {"dependency": {"datatable_id": str(w.table_id)}}
        session.add(file)
        session.flush()
        assert {first.key, sibling.key} <= keys()
        file.metadata_json = {}
        file.parquet_object_key = sibling.key
        session.add(file)
        session.flush()
        assert keys() == {sibling.key}
        file_id = file.id
        session.delete(file)
        session.flush()
        assert not session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_references "
                "WHERE source_relation='data_table_files' AND source_id=:s)"
            ),
            {"s": file_id},
        )
        session.rollback()
