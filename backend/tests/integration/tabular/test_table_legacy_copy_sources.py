"""Existing unsigned files use current source-owned admission, never an open fallback."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.destination_rows import selection_head
from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN, InvalidRowProvenance
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.access.source_rows import attest_legacy_source_rows
from backend.core.tables.duckdb import read_datatable_arrow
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


def _user(w):
    return AuthUser(
        user_id=w.f.principal.principal_id,
        email="copy@example.test",
        display_name="Copy",
        tenant_id=w.f.tenant,
    )


@pytest.mark.parametrize("destination_format", ["native", "iceberg"])
def test_actual_legacy_copy_keeps_only_current_visible_rows_and_fresh_macs(
    world,
    monkeypatch,
    field_schema,
    iceberg_catalog,
    destination_format,
):
    from backend.config import settings

    w = world
    w.grant(w.f.first)
    monkeypatch.setattr(settings, "new_table_storage_format", destination_format)
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    with w.as_viewer() as viewer:
        copied, floors = copy_selected_table(
            viewer.session, viewer.table, _user(w), display_name="Legacy copy"
        )
        copied_id = copied.id
        assert copied.row_count == 6
        assert w.first in floors
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        copied = session.get(DataTable, copied_id)
        result = read_datatable_arrow(session, copied)
        assert result.column("id").to_pylist() == [0, 2, 4, 6, 8, 9]
        assert ROW_PROVENANCE_COLUMN in result.column_names
    w.grant()
    with w.as_viewer() as viewer:
        copied = viewer.session.get(DataTable, copied_id)
        assert read_datatable_arrow(viewer.session, copied).column("id").to_pylist() == [9]


def test_legacy_attestation_cannot_replace_existing_authenticated_sources(copied_world):
    w = copied_world
    with w.as_viewer() as viewer:
        head = selection_head(viewer.session, viewer.table, ["id"], operation="export")
        stripped = [{k: v for k, v in row.items() if k != ROW_PROVENANCE_COLUMN} for row in w.rows]
        with pytest.raises(InvalidRowProvenance):
            attest_legacy_source_rows(
                viewer.session,
                viewer.table,
                stripped,
                head=head,
                physical_columns=list(stripped[0]),
                selected_columns=["id"],
                operation="export",
            )
        viewer.session.rollback()


def test_legacy_source_operation_floor_is_preserved_without_its_write_grant(
    world, monkeypatch, field_schema
):
    w = world
    w.grant(w.f.first)
    with Session(w.owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO lodge_private.operation_rule_contributions("
                "project_id,target_kind,target_id,"
                "operation,property_name,source_kind,source_id,tuple_id) "
                "VALUES(:p,'datatable',:t,'write','','lineage',:s,:required)"
            ),
            {"p": w.f.project, "t": w.table_id, "s": uuid.uuid4(), "required": w.second},
        )
        session.commit()
    with w.as_viewer() as viewer:
        copied, _ = copy_selected_table(
            viewer.session, viewer.table, _user(w), display_name="Read copy"
        )
        copied_id = copied.id
        viewer.session.commit()
        with pytest.raises(DBAPIError), viewer.session.begin_nested():
            selection_head(viewer.session, copied, ["id"], operation="write")
        assert selection_head(viewer.session, copied, ["id"], operation="export")
    with Session(w.owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT tuple_id FROM lodge_private.operation_rule_contributions "
                    "WHERE target_id=:t AND operation='write'"
                ),
                {"t": copied_id},
            )
            == w.second
        )


def test_default_legacy_stream_never_exposes_internal_authentication(world, field_schema):
    w = world
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        with open_governed_table_selection(viewer.session, viewer.table, _user(w)) as stream:
            batches = list(stream)
        assert [row for batch in batches for row in batch.values.column("id").to_pylist()] == [
            0,
            2,
            4,
            6,
            8,
            9,
        ]
        assert all(batch.values.column_names == ["id", "score", "name"] for batch in batches)


@pytest.mark.parametrize(
    "entry_point", ["copy-default", "read-default", "copy-subset", "read-subset"]
)
def test_selection_admission_accounts_for_a_newly_committed_column(
    world, monkeypatch, field_schema, entry_point
):
    from backend.core.tables.access import selected_stream
    from backend.core.tables.access.destination_rows import TableDestinationUnavailable
    from backend.core.tables.transactions import commit_snapshot, copy_table

    w = world
    w.grant(w.f.first, w.f.second)
    boundary = copy_table if entry_point.startswith("copy") else selected_stream
    pin = boundary.selection_head
    changed = False

    def pin_after_new_column(session, table, columns, **kwargs):
        nonlocal changed
        if not changed:
            changed = True
            with system(monkeypatch), Session(w.owner_engine) as writer:
                source = writer.get(DataTable, w.table_id)
                frame = read_datatable_arrow(writer, source).to_pandas()
                frame["new_public"] = "Complete value"
                commit_snapshot(
                    writer,
                    datatable_id=source.id,
                    df=frame,
                    schema_snapshot=[*source.columns, {"name": "new_public", "type": "TEXT"}],
                    idempotency_key="concurrent-public-column",
                )
                writer.commit()
        return pin(session, table, columns, **kwargs)

    monkeypatch.setattr(boundary, "selection_head", pin_after_new_column)
    with w.as_viewer() as viewer:

        def select():
            columns = ["id"] if entry_point.endswith("subset") else None
            if boundary is copy_table:
                copied, _ = copy_selected_table(
                    viewer.session, viewer.table, _user(w), display_name="Selected", columns=columns
                )
                if columns is not None:
                    public = [c["name"] for c in copied.columns if not c["name"].startswith("__")]
                    assert public == ["id"]
            else:
                with open_governed_table_selection(
                    viewer.session, viewer.table, _user(w), columns=columns
                ) as stream:
                    batches = list(stream)
                assert sum(batch.values.num_rows for batch in batches) == 10
                if columns is not None:
                    assert all(batch.values.column_names == ["id"] for batch in batches)

        if entry_point.endswith("default"):
            with pytest.raises(TableDestinationUnavailable, match="schema changed"):
                select()
        else:
            select()
        viewer.session.rollback()


def test_chunked_attestation_retains_complete_visible_rows_and_valid_macs(
    world, monkeypatch, field_schema
):
    from backend.core.tables.access import source_rows

    w = world
    w.grant(w.f.first)
    monkeypatch.setattr(source_rows, "_MAX_BATCH_ROWS", 2)
    with w.as_viewer() as viewer:
        with open_governed_table_selection(viewer.session, viewer.table, _user(w)) as stream:
            batches = list(stream)
        assert [value for batch in batches for value in batch.values.column("id").to_pylist()] == [
            0,
            2,
            4,
            6,
            8,
            9,
        ]
        assert sum(batch.source_rows.num_rows for batch in batches) == 6
