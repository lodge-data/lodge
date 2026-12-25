"""Actual copied storage keeps complete values and the active branch boundary."""

import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.ingestion.branching import require_branch_owned_table
from backend.core.tables.transactions import commit_snapshot
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_legacy_copy_sources import _user
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("destination_format", ["native", "iceberg"])
def test_complete_large_cells_nul_unicode_and_nullable_exact_integer_copy(
    world, monkeypatch, field_schema, iceberg_catalog, destination_format
):
    w = world
    large = 2**60 + 1
    value = "x" * (5 * 1024 * 1024) + "\0 Straße İ 終"
    frame = pd.DataFrame(
        {"id": [0, 1], "score": pd.Series([large, None], dtype=object), "name": [value, None]}
    )
    with system(monkeypatch), Session(w.owner_engine) as session:
        commit_snapshot(
            session,
            datatable_id=w.table_id,
            df=frame,
            schema_snapshot=[
                {"name": "id", "type": "BIGINT"},
                {"name": "score", "type": "BIGINT"},
                {"name": "name", "type": "TEXT"},
            ],
            idempotency_key=str(uuid.uuid4()),
        )
        session.commit()
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", destination_format)
    with w.as_viewer() as viewer:
        copied, _ = copy_selected_table(
            viewer.session, viewer.table, _user(w), display_name="Complete values"
        )
        copied_id = copied.id
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        result = read_datatable_arrow(session, session.get(DataTable, copied_id))
        assert result.column("name").to_pylist() == [value, None]
        assert result.column("score").to_pylist() == [large, None]


def test_copy_source_must_be_visible_in_the_active_branch(copied_world, monkeypatch):
    w = copied_world
    with system(monkeypatch), Session(w.owner_engine) as session:
        branch = ProjectBranch(
            project_id=w.f.project, tenant_id=w.f.tenant, name="Private copy source"
        )
        session.add(branch)
        session.commit()
        branch_id = branch.id
        with selected_branch_scope(branch_id):
            source = session.get(DataTable, w.table_id)
            working = require_branch_owned_table(session, branch, source, action="change rows")
            session.commit()
            working_id = working.id
            session.refresh(working)
    with w.as_viewer() as viewer:
        assert viewer.session.get(DataTable, working_id) is None
        with pytest.raises(PermissionError, match="branch"):
            copy_selected_table(viewer.session, working, w.user, display_name="Hidden branch copy")
        viewer.session.rollback()
        with selected_branch_scope(branch_id):
            working = viewer.session.get(DataTable, working_id)
            copied, _ = copy_selected_table(
                viewer.session, working, w.user, display_name="Same branch copy"
            )
            assert copied.project_branch_id == branch_id
            viewer.session.commit()
