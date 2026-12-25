"""A real failed PostgreSQL commit must undo its separately committed Iceberg write."""

import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.iceberg import table_identifier
from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
from backend.core.tables.transactions import commit_append, commit_snapshot
from backend.models.tables.data_tables import DataTable
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.unit.tabular.test_iceberg_writer import iceberg_catalog as iceberg_catalog

pytestmark = pytest.mark.integration
SCHEMA = [{"name": "value", "type": "BIGINT"}]


@pytest.mark.parametrize("use_savepoint", [False, True])
def test_failed_database_commit_restores_previous_iceberg_snapshot(
    owner_engine,
    access_fixture,
    iceberg_catalog,
    use_savepoint,
):
    f = access_fixture
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants(id,name,slug,display_name,status,settings_json,"
                "created_at,updated_at) "
                "VALUES (:id,:name,:name,:name,'active','{}'::jsonb,now(),now()) "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": f.tenant, "name": f"commit-{f.tenant}"},
        )
    with Session(owner_engine) as session:
        table = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Commit compensation",
            pg_table_name=f"data_{uuid.uuid4().hex}",
            storage_format="iceberg",
            columns=SCHEMA,
        )
        session.add(table)
        session.commit()
        commit_snapshot(
            session,
            datatable_id=table.id,
            df=pd.DataFrame({"value": [1]}),
            schema_snapshot=SCHEMA,
            idempotency_key="committed",
        )
        session.commit()
        old_head = table.live_transaction_id
        identifier = table_identifier(f.project, table.id, tenant_id=f.tenant)
        before = catalog_pointer(*identifier)
        savepoint = session.begin_nested() if use_savepoint else None
        commit_append(
            session,
            datatable_id=table.id,
            df=pd.DataFrame({"value": [2]}),
            schema_snapshot=SCHEMA,
            idempotency_key="discarded",
        )
        if savepoint is not None:
            savepoint.commit()
        assert catalog_pointer(*identifier).location != before.location
        session.execute(
            text(
                "CREATE TEMP TABLE failed_iceberg_commit (id uuid PRIMARY KEY, "
                "parent uuid REFERENCES failed_iceberg_commit(id) "
                "DEFERRABLE INITIALLY DEFERRED) ON COMMIT DROP"
            )
        )
        session.execute(
            text("INSERT INTO failed_iceberg_commit VALUES (:id,:parent)"),
            {"id": uuid.uuid4(), "parent": uuid.uuid4()},
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()
        assert catalog_pointer(*identifier) == before
        session.refresh(table)
        assert table.live_transaction_id == old_head
        current = iceberg_catalog.load_table(identifier)
        assert current.scan().to_arrow().column("value").to_pylist() == [1]
