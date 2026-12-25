"""Schema-only sources and missing authentication never fabricate readable data."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.config import settings
from backend.core.tables.access.destination_rows import selection_head
from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.transactions import commit_snapshot
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.models.tables.data_tables import DataTable
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("destination_format", ["native", "iceberg"])
def test_schema_only_zero_column_source_publishes_one_truthful_empty_head(
    copied_world,
    monkeypatch,
    iceberg_catalog,
    destination_format,
):
    w = copied_world
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", destination_format)
    with Session(w.owner_engine) as session:
        source = DataTable(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            display_name="Blank source",
            pg_table_name=f"blank_{uuid.uuid4().hex}",
            columns=[],
            row_count=0,
        )
        session.add(source)
        session.commit()
        source_id = source.id
    with w.as_viewer() as viewer:
        source = viewer.session.get(DataTable, source_id)
        copied, _ = copy_selected_table(viewer.session, source, w.user, display_name="Blank copy")
        assert copied.row_count == 0
        assert copied.live_transaction_id is not None
        assert [column for column in copied.columns if not column["name"].startswith("__")] == []
        viewer.session.commit()
        assert read_datatable_arrow(viewer.session, copied).num_rows == 0


def test_previously_authenticated_copy_cannot_downgrade_to_unsigned_legacy(
    copied_world, monkeypatch
):
    w = copied_world
    with w.as_viewer() as viewer:
        copied, _ = copy_selected_table(
            viewer.session, viewer.table, w.user, display_name="Authenticated source"
        )
        copied_id = copied.id
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        copied = session.get(DataTable, copied_id)
        before = read_datatable_arrow(session, copied)
        assert ROW_PROVENANCE_COLUMN in before.column_names
        schema = [column for column in copied.columns if column["name"] != ROW_PROVENANCE_COLUMN]
        with pytest.raises(DBAPIError) as error:
            commit_snapshot(
                session,
                datatable_id=copied.id,
                df=before.drop([ROW_PROVENANCE_COLUMN]).to_pandas(),
                schema_snapshot=schema,
                idempotency_key="remove-stored-mac",
            )
            session.commit()
        assert error.value.orig.pgcode == "42501"
        session.rollback()
        assert ROW_PROVENANCE_COLUMN in {
            column["name"] for column in session.get(DataTable, copied_id).columns
        }
        assert session.scalar(
            text("SELECT row_authentication_required FROM data_tables WHERE id=:id"),
            {"id": copied_id},
        )
    with w.as_viewer() as viewer:
        copied = viewer.session.get(DataTable, copied_id)
        assert selection_head(viewer.session, copied, ["id"], operation="export")
