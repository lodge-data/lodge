from __future__ import annotations

import uuid
from unittest.mock import MagicMock

from backend.api.tables.preview import (
    PREVIEW_ROW_KEY_COLUMN,
    _contribution_rows_for_locator,
    _preview_row,
    _visible_columns_for_rows,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution


def test_visible_columns_prefers_columns_present_in_focused_rows() -> None:
    rows = [{"title_name": "exenatide", "venue_source": "drug"}]

    assert _visible_columns_for_rows(
        ["id", "title_name", "source_transaction_id", "venue_source"],
        rows,
    ) == ["title_name", "venue_source"]


def test_contribution_rows_resolve_ontology_row_key_locators() -> None:
    datatable_id = uuid.uuid4()
    project_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    run_id = uuid.uuid4()
    row_key = "82909dba"
    contribution = EntityTabularContribution(
        project_id=project_id,
        datatable_id=datatable_id,
        mapping_id=mapping_id,
        materialization_run_id=run_id,
        row_key=row_key,
        source_columns={"title_name": "exenatide"},
        identity_values={"title_name": "exenatide", "venue_source": "drug"},
    )
    session = MagicMock()
    session.scalars.return_value.all.return_value = [contribution]
    table = DataTable(
        id=datatable_id,
        tenant_id=None,
        project_id=project_id,
        display_name="source",
        pg_table_name="data_source",
    )

    rows = _contribution_rows_for_locator(session, table, {"row_key": row_key})

    assert rows == [
        {
            PREVIEW_ROW_KEY_COLUMN: row_key,
            "title_name": "exenatide",
            "venue_source": "drug",
        }
    ]


def test_preview_row_strips_raw_internal_row_identity() -> None:
    assert _preview_row(
        {"__row_id": "row-1", "title_name": "exenatide"},
        None,
    ) == {"title_name": "exenatide"}
