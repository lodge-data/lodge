"""Changing actual table files invalidates sealed approvals without a root update."""

import uuid
from io import BytesIO

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.permissions.data_access.sealed_removal import run_sealed_removal
from backend.tests.integration.misc.test_sealed_requirements import (
    _approve,
    _claim,
    _floor,
    _prepare,
    _withdraw_source,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import native_storage as native_storage
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.integration.tabular.test_table_row_rule_backfill import world as world

pytestmark = pytest.mark.integration


def test_actual_file_change_stales_queued_removal_without_updating_table_root(world, monkeypatch):
    w = world
    if w.storage_format != "native":
        pytest.skip("Native files are the actual table head; Iceberg uses its pinned snapshot")
    _, _, source, second = _prepare(w.owner_engine, w.f, target=("datatable", w.table_id))
    _withdraw_source(w.owner_engine, w.f, source, kind="datatable")
    floor = _floor(w.engine, w.f)
    assert floor["target_kind"] == "datatable"
    _approve(w.engine, w.f, floor)
    approved = _approve(w.engine, w.f, floor, second)
    item = _claim(w.owner_engine, uuid.UUID(approved["work_id"]))
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        before = session.scalar(
            text("SELECT to_jsonb(t) FROM data_tables t WHERE id=:id"), {"id": table.id}
        )
        rows = read_datatable_arrow(session, table)
        values = rows.to_pylist()
        values[0]["score"] = 999
        output = BytesIO()
        pq.write_table(pa.Table.from_pylist(values, schema=rows.schema), output)
        replacement = f"datatables/{w.f.project}/{table.id}/transactions/{uuid.uuid4()}.parquet"
        with project_storage_scope(w.f.tenant, w.f.project):
            get_object_storage().put(replacement, output.getvalue())
        data_file = session.scalars(
            text(
                "SELECT id FROM data_table_files WHERE datatable_id=:id AND content='data' "
                "AND end_transaction_id IS NULL ORDER BY id LIMIT 1"
            ),
            {"id": table.id},
        ).one()
        session.get(DataTableFile, data_file).parquet_object_key = replacement
        session.commit()
        assert (
            session.scalar(
                text("SELECT to_jsonb(t) FROM data_tables t WHERE id=:id"), {"id": table.id}
            )
            == before
        )
        assert read_datatable_arrow(session, table).column("score").to_pylist()[0] == 999
    current = _floor(w.engine, w.f)
    assert current["version"] > floor["version"]
    assert current["approvals"] == []
    with Session(w.owner_engine) as session:
        with pytest.raises(DBAPIError, match="source changed"):
            run_sealed_removal(session, item, lambda: Session(w.owner_engine))
        session.rollback()
