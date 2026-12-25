"""An admitted owner worker forks tenant-scoped bytes without inventing a person."""

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.ingestion.branching import require_branch_owned_table
from backend.models.tables.data_tables import DataTable
from backend.tests.integration.branches.test_table_branch_copy_certificates import _branch
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def scoped_storage(monkeypatch):
    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)


def test_actual_owner_worker_preserves_the_table_tenant_for_its_complete_fork(
    copied_world, monkeypatch
):
    w = copied_world
    branch = _branch(w)
    with (
        system(monkeypatch),
        tenant_scope(None),
        selected_branch_scope(branch.id),
        Session(w.owner_engine) as session,
    ):
        assert get_access_principal() is None
        source = session.get(DataTable, w.table_id)
        working = require_branch_owned_table(session, branch, source, action="edit")
        working_id = working.id
        assert read_datatable_arrow(session, working).num_rows == 10
        session.commit()
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        working = viewer.session.get(DataTable, working_id)
        assert read_datatable_arrow(viewer.session, working).num_rows == 10
