"""Actual fresh Iceberg allocations are compensated without deleting a competing head."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.config import settings
from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.core.tables.transactions.copy_table_iceberg import (
    FreshIcebergCopy,
    retry_failed_copy_cleanup,
)
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world

pytestmark = pytest.mark.integration


@pytest.fixture
def stages(monkeypatch, iceberg_catalog):
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", "iceberg")
    result = []
    original = FreshIcebergCopy.__init__

    def initialize(self, *args, **kwargs):
        original(self, *args, **kwargs)
        result.append(self)

    monkeypatch.setattr(FreshIcebergCopy, "__init__", initialize)
    return result


def _move(stage, location):
    with stage.catalog.engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE iceberg_tables SET metadata_location=:location "
                "WHERE catalog_name=:catalog AND table_namespace=:namespace "
                "AND table_name=:table"
            ),
            {
                "location": location,
                "catalog": stage.catalog.name,
                "namespace": stage.identifier[0],
                "table": stage.identifier[1],
            },
        )


def test_actual_rollback_removes_every_owned_output_and_catalog(copied_world, stages):
    w = copied_world
    with w.as_viewer() as viewer:
        copy_selected_table(viewer.session, viewer.table, w.user, display_name="Rollback copy")
        assert len(stages) == 1
        stage = stages[0]
        outputs = list(stage.outputs.values())
        assert outputs
        assert all(output.exists() for output in outputs)
        viewer.session.rollback()
        assert catalog_pointer(*stage.identifier).location is None
        assert not any(output.exists() for output in outputs)


def test_one_storage_failure_keeps_retry_state_and_attempts_other_copies(
    copied_world, stages, monkeypatch
):
    w = copied_world
    with w.as_viewer() as viewer:
        for name in ["Older copy", "Newer copy"]:
            copy_selected_table(viewer.session, viewer.table, w.user, display_name=name)
        older, newer = stages
        output = next(iter(newer.outputs.values()))
        failed_location = output.location
        io_type = type(output.owner)
        original = io_type.delete

        def fail_one(io, location):
            if location == failed_location:
                raise OSError("Injected cleanup failure")
            return original(io, location)

        monkeypatch.setattr(io_type, "delete", fail_one)
        viewer.session.rollback()
        assert catalog_pointer(*older.identifier).location is None
        assert not older.outputs
        assert viewer.session.info["lodge_failed_iceberg_copies"] == [newer]
        assert failed_location in newer.outputs
        monkeypatch.setattr(io_type, "delete", original)
        assert retry_failed_copy_cleanup(viewer.session) == 0
        assert catalog_pointer(*newer.identifier).location is None
        assert not newer.outputs


def test_competing_pointer_is_retained_with_all_its_source_bytes(copied_world, stages):
    w = copied_world
    with w.as_viewer() as viewer:
        copy_selected_table(viewer.session, viewer.table, w.user, display_name="Competing copy")
        stage = stages[0]
        owned = stage.metadata_location
        competing = stage.location + "/metadata/competing.json"
        outputs = list(stage.outputs.values())
        _move(stage, competing)
        viewer.session.rollback()
        assert catalog_pointer(*stage.identifier).location == competing
        assert all(output.exists() for output in outputs)
        assert viewer.session.info["lodge_failed_iceberg_copies"] == [stage]
        _move(stage, owned)
        assert retry_failed_copy_cleanup(viewer.session) == 0


def test_catalog_row_lock_closes_check_to_delete_pointer_race(copied_world, stages, monkeypatch):
    w = copied_world
    with w.as_viewer() as viewer:
        copy_selected_table(viewer.session, viewer.table, w.user, display_name="Race copy")
        stage = stages[0]
        io_type = type(next(iter(stage.outputs.values())).owner)
        original = io_type.delete
        observed = []

        def racing_delete(io, location):
            if not observed:

                def writer():
                    with pytest.raises(DBAPIError) as error:
                        with stage.catalog.engine.begin() as connection:
                            connection.execute(text("SET LOCAL lock_timeout='100ms'"))
                            connection.execute(
                                text(
                                    "UPDATE iceberg_tables SET metadata_location='racing' "
                                    "WHERE catalog_name=:catalog AND table_namespace=:namespace "
                                    "AND table_name=:table"
                                ),
                                {
                                    "catalog": stage.catalog.name,
                                    "namespace": stage.identifier[0],
                                    "table": stage.identifier[1],
                                },
                            )
                    assert error.value.orig.pgcode == "55P03"
                    return True

                with ThreadPoolExecutor(max_workers=1) as executor:
                    observed.append(executor.submit(writer).result(timeout=5))
            return original(io, location)

        monkeypatch.setattr(io_type, "delete", racing_delete)
        viewer.session.rollback()
        assert observed == [True]
        assert catalog_pointer(*stage.identifier).location is None
