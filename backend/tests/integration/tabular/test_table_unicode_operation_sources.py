"""Quoted Unicode table columns retain their exact non-read operation floors."""

import uuid

import pyarrow as pa
import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.access.destination_rows import selection_head
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.transactions import commit_snapshot
from backend.models.tables.data_tables import DataTable
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_tuple_evidence,
    required_tuple_ids,
    set_rule_operations,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular.test_governed_table_reader import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    world as world,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("operation", ["write", "export", "embed", "agent", "aggregate"])
@pytest.mark.parametrize("restricted,public", [("Straße", "STRASSE"), ("İ", "OTHER")])
def test_selected_unicode_column_cannot_lose_its_operation_requirement(
    world, monkeypatch, operation, restricted, public
):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        rows = read_datatable_arrow(session, table)
        rows = rows.rename_columns(
            [restricted if name == "score" else name for name in rows.column_names]
        ).append_column(public, pa.array(range(10)))
        schema = [
            {**column, "name": restricted if column["name"] == "score" else column["name"]}
            for column in table.columns
        ] + [{"name": public, "type": "BIGINT"}]
        commit_snapshot(
            session,
            datatable_id=table.id,
            df=rows.to_pandas(),
            schema_snapshot=schema,
            idempotency_key="unicode-operation-input",
        )
        set_rule_operations(
            session,
            w.f.project,
            AssetKind.DATATABLE,
            table.id,
            uuid.uuid4(),
            frozenset({operation}),
            AccessRequirements(),
            {
                restricted: AccessRequirements(
                    frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.first}))})
                )
            },
        )
        required = required_tuple_ids(
            session,
            w.f.project,
            AssetKind.DATATABLE,
            [table.id],
            operation,
            properties=[restricted],
        )
        assert len(required) == 1
        assert not required_tuple_ids(
            session, w.f.project, AssetKind.DATATABLE, [table.id], operation, properties=[public]
        )
        assert not required_tuple_ids(
            session, w.f.project, AssetKind.DATATABLE, [table.id], operation, properties=[]
        )
        session.commit()
    with w.as_viewer() as viewer:
        with pytest.raises(DBAPIError) as error:
            admitted_tuple_evidence(
                viewer.session,
                w.f.project,
                AssetKind.DATATABLE,
                viewer.table.id,
                operation,
                properties=[restricted],
            )
        assert error.value.orig.pgcode == "42501"
        viewer.session.rollback()
        assert not admitted_tuple_evidence(
            viewer.session,
            w.f.project,
            AssetKind.DATATABLE,
            viewer.table.id,
            operation,
            properties=[public],
        )
        with pytest.raises(DBAPIError) as error:
            selection_head(viewer.session, viewer.table, [restricted], operation=operation)
        assert error.value.orig.pgcode == "42501"
        viewer.session.rollback()
        assert selection_head(viewer.session, viewer.table, [public], operation=operation)[
            "manifest"
        ]
