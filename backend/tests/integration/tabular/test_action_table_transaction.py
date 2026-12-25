"""Table publication participates in the enclosing action transaction."""

import pandas as pd
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from backend.config import settings
from backend.core.tables.iceberg import table_identifier
from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.integration


def test_transactional_table_follows_action_savepoint(world, monkeypatch):
    monkeypatch.setattr(settings, "new_table_storage_format", world.storage_format)
    with world.as_viewer() as viewer:
        session = viewer.session
        with owner_role(session), pytest.raises(RuntimeError, match="action failed"):
            with session.begin_nested():
                prepared = []
                table = create_table_from_dataframe(
                    session,
                    world.f.project,
                    "Scenario results",
                    pd.DataFrame([{"day": 1, "cost": 10}]),
                    before_snapshot=lambda _session, table: prepared.append(table.id),
                    transactional=True,
                )
                table_id = table.id
                assert prepared == [table_id]
                assert table.live_transaction_id is not None
                if world.storage_format == "iceberg":
                    identifier = table_identifier(
                        table.project_id, table.id, tenant_id=table.tenant_id
                    )
                    assert catalog_pointer(*identifier).location is not None
                raise RuntimeError("action failed")
        with owner_role(session):
            assert session.get(DataTable, table_id) is None
            assert not session.scalars(
                select(DataTableTransaction).where(DataTableTransaction.datatable_id == table_id)
            ).all()
        if world.storage_format == "iceberg":
            assert catalog_pointer(*identifier).location is None


def test_action_table_protection_rejects_forged_assertions(db_session):
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.execute(
            text("SELECT lodge_protect_action_table(:payload,:signature)"),
            {"payload": "{}", "signature": "0" * 64},
        )
