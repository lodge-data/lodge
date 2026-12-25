"""Published copies preserve each operation's exact row evidence after revocation."""

import pytest
from sqlmodel import Session

from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.table_row_access import row_signer
from backend.tests.integration.tabular.test_selected_table_stream import _operation_rule
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("operation", ["write", "export", "agent", "aggregate", "embed"])
def test_actual_published_copy_retains_nonread_row_floor_without_a_read_restriction(
    copied_world, monkeypatch, operation
):
    w = copied_world
    _operation_rule(w, monkeypatch, operation)
    with w.as_viewer() as viewer:
        copied, _ = copy_selected_table(
            viewer.session, viewer.table, w.user, display_name="Operation copy"
        )
        copied_id = copied.id
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, copied_id)
        rows = read_datatable_arrow(session, table).to_pylist()
        signer = row_signer(session, w.f.project, table.id)
        assert all(signer.sources(row).get(operation) for row in rows)
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        copied = viewer.session.get(DataTable, copied_id)
        with open_governed_table_selection(viewer.session, copied, w.user) as stream:
            assert sum(batch.values.num_rows for batch in stream) == 6
        with open_governed_table_selection(
            viewer.session, copied, w.user, operation=operation
        ) as stream:
            assert sum(batch.values.num_rows for batch in stream) == 0
