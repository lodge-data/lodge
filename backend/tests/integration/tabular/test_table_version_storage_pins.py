"""A table's history version must not retain every object its table owns."""

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.storage.archive import archive_to_parquet
from backend.modules.assets import AssetKind
from backend.modules.versions.core.service import create_version
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.integration.tabular.test_table_row_rule_backfill import world as world

pytestmark = pytest.mark.integration


def _version_keys(session, version_id) -> set[str]:
    return set(
        session.scalars(
            text(
                "SELECT object_key FROM lodge_private.table_storage_references "
                "WHERE source_relation='asset_versions' AND source_id=:s"
            ),
            {"s": version_id},
        )
    )


def test_table_version_does_not_pin_objects_its_table_owns(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        for _ in range(2):
            archive_to_parquet(session, w.table_id)
            session.commit()
        owned = session.scalar(
            text(
                "SELECT count(*) FROM lodge_private.table_storage_table_objects WHERE table_id=:t"
            ),
            {"t": w.table_id},
        )

        version = create_version(
            session,
            AssetKind.DATATABLE,
            w.table_id,
            {"datatable_id": str(w.table_id), "display_name": "Roster", "columns": []},
            label="ingested",
        )
        session.flush()

        assert owned >= 2
        assert _version_keys(session, version.id) == set()
        session.rollback()


def test_table_version_sample_values_named_like_storage_do_not_pin(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        archived = archive_to_parquet(session, w.table_id)
        session.commit()
        sample = {"parquet_object_key": archived.key, "transaction_id": str(w.table_id)}

        version = create_version(
            session,
            AssetKind.DATATABLE,
            w.table_id,
            {"datatable_id": str(w.table_id), "sample_rows": [sample]},
            label="ingested",
        )
        session.flush()

        assert _version_keys(session, version.id) == set()
        session.rollback()


def test_table_version_still_pins_an_archive_its_snapshot_names(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        named = archive_to_parquet(session, w.table_id)
        session.commit()
        archive_to_parquet(session, w.table_id)
        session.commit()

        version = create_version(
            session,
            AssetKind.DATATABLE,
            w.table_id,
            {"datatable_id": str(w.table_id), "archived_parquet_key": named.key},
            label="ingested",
        )
        session.flush()

        assert _version_keys(session, version.id) == {named.key}
        session.rollback()
