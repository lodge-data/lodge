"""The actual principal copy path publishes one independent governed snapshot."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.models.tables.data_tables import DataTable
from backend.tests.integration.tabular.test_table_destination_rows import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    copied_world as copied_world,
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


@pytest.mark.parametrize("destination_format", ["native", "iceberg"])
def test_actual_copy_publishes_one_head_and_fresh_independent_storage(
    copied_world,
    monkeypatch,
    destination_format,
    iceberg_catalog,
):
    from backend.config import settings

    w = copied_world
    monkeypatch.setattr(settings, "new_table_storage_format", destination_format)
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    seen = []
    with w.as_viewer() as viewer:
        copied, floors = copy_selected_table(
            viewer.session,
            viewer.table,
            w.user,
            display_name="Independent copy",
            progress=seen.append,
        )
        copied_id = copied.id
        assert copied.row_count == 10
        assert copied.live_transaction_id is not None
        assert copied.storage_format == destination_format
        assert floors
        assert seen[-1] == 10
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        source = session.get(DataTable, w.table_id)
        copied = session.get(DataTable, copied_id)
        source_rows = read_datatable_arrow(session, source).select(["id", "score", "name"])
        result = read_datatable_arrow(session, copied).select(["id", "score", "name"])
        assert result.to_pylist() == source_rows.to_pylist()
        assert (
            session.scalar(
                text("SELECT count(*) FROM data_table_transactions WHERE datatable_id=:id"),
                {"id": copied_id},
            )
            == 1
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM data_table_branches WHERE datatable_id=:id"),
                {"id": copied_id},
            )
            == 1
        )
        assert copied.live_transaction_id != source.live_transaction_id


def test_exact_publication_does_not_authorize_a_later_extra_write(copied_world):
    w = copied_world
    with w.as_viewer() as viewer:
        copied, _ = copy_selected_table(
            viewer.session, viewer.table, w.user, display_name="Exact copy"
        )
        with pytest.raises(DBAPIError), viewer.session.begin_nested():
            viewer.session.execute(
                text("UPDATE data_tables SET row_count=999 WHERE id=:id"), {"id": copied.id}
            )
        with pytest.raises(DBAPIError), viewer.session.begin_nested():
            viewer.session.execute(
                text("UPDATE data_tables SET display_name='changed' WHERE id=:id"),
                {"id": copied.id},
            )
        viewer.session.commit()


def test_cancel_during_stream_rolls_back_destination_and_fresh_objects(copied_world, monkeypatch):
    from backend.modules.object_storage import get_object_storage

    w = copied_world
    storage = get_object_storage()
    generated = []
    original = storage.put

    def put(key, stream, *args, **kwargs):
        generated.append(key)
        return original(key, stream, *args, **kwargs)

    monkeypatch.setattr(storage, "put", put)

    def cancel(rows):
        if rows:
            raise InterruptedError("Cancelled")

    with w.as_viewer() as viewer:
        with pytest.raises(InterruptedError):
            copy_selected_table(
                viewer.session, viewer.table, w.user, display_name="Cancelled copy", progress=cancel
            )
        viewer.session.rollback()
    assert generated
    assert not any(storage.exists(key) for key in generated)
    with system(monkeypatch), Session(w.owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM data_tables WHERE display_name='Cancelled copy'")
            )
            == 0
        )


@pytest.mark.parametrize("destination_format", ["native", "iceberg"])
def test_empty_admitted_population_keeps_typed_columns_and_one_empty_head(
    copied_world,
    monkeypatch,
    destination_format,
    iceberg_catalog,
):
    from backend.config import settings

    w = copied_world
    w.grant()
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", destination_format)
    with w.as_viewer() as viewer:
        copied, _ = copy_selected_table(
            viewer.session, viewer.table, w.user, display_name="Empty copy"
        )
        copied_id = copied.id
        assert copied.row_count == 0
        assert copied.live_transaction_id is not None
        viewer.session.commit()
    with system(monkeypatch), Session(w.owner_engine) as session:
        result = read_datatable_arrow(session, session.get(DataTable, copied_id))
        assert result.num_rows == 0
        assert str(result.schema.field("id").type) == "int64"
        assert str(result.schema.field("score").type) == "int64"
        assert str(result.schema.field("name").type) in {"string", "large_string"}


@pytest.mark.parametrize("destination_format", ["native", "iceberg"])
def test_real_failed_commit_compensates_fresh_copy_storage(
    copied_world,
    monkeypatch,
    destination_format,
    iceberg_catalog,
):
    from backend.config import settings
    from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
    from backend.core.tables.iceberg.identity import table_identifier
    from backend.modules.object_storage import get_object_storage

    w = copied_world
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", destination_format)
    with w.owner_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE FUNCTION lodge_private.test_copy_commit_failure() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN IF NEW.display_name='Uncommittable copy' THEN "
                "RAISE EXCEPTION 'Injected deferred commit failure' USING ERRCODE='23514'; "
                "END IF; RETURN NULL; END $$"
            )
        )
        connection.execute(
            text(
                "CREATE CONSTRAINT TRIGGER test_copy_commit_failure AFTER INSERT ON data_tables "
                "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
                "EXECUTE FUNCTION lodge_private.test_copy_commit_failure()"
            )
        )
    try:
        with w.as_viewer() as viewer:
            copied, _ = copy_selected_table(
                viewer.session, viewer.table, w.user, display_name="Uncommittable copy"
            )
            copied_id = copied.id
            keys = viewer.session.scalars(
                text("SELECT parquet_object_key FROM data_table_files WHERE datatable_id=:id"),
                {"id": copied_id},
            ).all()
            with pytest.raises(DBAPIError) as error:
                viewer.session.commit()
            assert error.value.orig.pgcode == "23514"
            viewer.session.rollback()
            assert viewer.session.get(DataTable, copied_id) is None
            assert not any(get_object_storage().exists(key) for key in keys)
            if destination_format == "iceberg":
                assert (
                    catalog_pointer(
                        *table_identifier(w.f.project, copied_id, tenant_id=w.f.tenant)
                    ).location
                    is None
                )
                assert not viewer.session.info.get("lodge_failed_iceberg_copies")
    finally:
        with w.owner_engine.begin() as connection:
            connection.execute(text("DROP TRIGGER test_copy_commit_failure ON data_tables"))
            connection.execute(text("DROP FUNCTION lodge_private.test_copy_commit_failure()"))
