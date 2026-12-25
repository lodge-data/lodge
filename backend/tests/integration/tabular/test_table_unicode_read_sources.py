"""Database-normalized column requirements hide their actual Unicode spellings."""

import pandas as pd
import pyarrow as pa
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.access.metadata import table_metadata
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.transactions import commit_snapshot
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular.test_table_destination_rows import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    field_schema as field_schema,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    world as world,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("column", ["Straße", "İ"])
def test_ordinary_reader_and_metadata_hide_database_normalized_unicode_fields(
    world, monkeypatch, field_schema, column
):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        rows = read_datatable_arrow(session, table)
        rows = rows.rename_columns(
            [column if name == "score" else name for name in rows.column_names]
        ).append_column("OTHER", pa.array(range(10)))
        schema = [
            {**item, "name": column if item["name"] == "score" else item["name"]}
            for item in table.columns
        ] + [{"name": "OTHER", "type": "BIGINT"}]
        commit_snapshot(
            session,
            datatable_id=table.id,
            df=rows.to_pandas(types_mapper=pd.ArrowDtype),
            schema_snapshot=schema,
            idempotency_key="unicode-protected-read",
        )
        required = intern_requirements(
            session,
            w.f.project,
            AccessRequirements(
                frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.first}))})
            ),
        )
        session.execute(
            text(
                "SELECT lodge_private.set_access_field_contribution(:p,'direct',:id,"
                "'datatable',:id,:column,:t)"
            ),
            {"p": w.f.project, "id": table.id, "column": column, "t": required},
        )
        session.commit()
    with w.as_viewer() as viewer:
        rows = read_datatable_arrow(viewer.session, viewer.table)
        assert rows.num_rows == 1
        assert column not in rows.column_names
        assert "OTHER" in rows.column_names
        metadata = table_metadata(viewer.session, viewer.table)
        assert column not in [item["name"] for item in metadata.columns]
        assert metadata.row_count is None
