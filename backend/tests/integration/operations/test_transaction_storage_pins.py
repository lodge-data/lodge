"""A table transaction must not retain every object its table owns."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.storage.archive import archive_to_parquet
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


def test_transaction_pins_only_its_own_storage_across_writes(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        own = archive_to_parquet(session, w.table_id)
        session.commit()
        sibling = archive_to_parquet(session, w.table_id)
        session.commit()
        transaction = DataTableTransaction(
            tenant_id=w.f.tenant,
            datatable_id=w.table_id,
            transaction_type="upsert",
            parquet_object_key=own.key,
            committed_at=datetime.now(UTC),
            schema_snapshot=[],
            idempotency_key=f"test:{uuid.uuid4().hex}",
        )
        session.add(transaction)
        session.flush()

        def keys():
            return set(
                session.scalars(
                    text(
                        "SELECT object_key FROM lodge_private.table_storage_references "
                        "WHERE source_relation='data_table_transactions' AND source_id=:s"
                    ),
                    {"s": transaction.id},
                )
            )

        assert keys() == {own.key}
        assert session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_table_objects "
                "WHERE table_id=:t AND object_key=:key)"
            ),
            {"t": w.table_id, "key": own.key},
        )
        # A sync records the effective count right after the commit row lands.
        transaction.effective_row_count = 7
        session.add(transaction)
        session.flush()
        assert keys() == {own.key}
        transaction.delta_object_key = sibling.key
        session.add(transaction)
        session.flush()
        assert keys() == {own.key, sibling.key}
        transaction_id = transaction.id
        session.delete(transaction)
        session.flush()
        assert not session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_references "
                "WHERE source_relation='data_table_transactions' AND source_id=:s)"
            ),
            {"s": transaction_id},
        )
        session.rollback()
