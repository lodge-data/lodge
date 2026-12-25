"""Exact table objects remain retained across copies, history and deletion claims."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.storage.archive import archive_to_parquet
from backend.models.assets.edges import AssetEdge
from backend.models.assets.versions import AssetVersion
from backend.models.file_asset import FileAsset
from backend.models.tables.data_tables import DataTable
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("edge_before_delete", [True, False])
def test_lineage_retains_foreign_producer_archive_through_copy_deletion(
    world, monkeypatch, edge_before_delete
):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        archive = archive_to_parquet(session, w.table_id)
        session.commit()
        copied = DataTable(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            display_name="Shared source",
            pg_table_name=f"data_{w.f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
            columns=[],
            storage_format="native",
            archived_parquet_key=archive.key,
        )
        session.add(copied)
        session.commit()
        edge = AssetEdge(
            tenant_id=w.f.tenant,
            upstream_kind="datatable",
            upstream_id=copied.id,
            downstream_kind="datatable",
            downstream_id=w.table_id,
            edge_type="derived_from",
        )
        copied_id = copied.id
        if edge_before_delete:
            session.add(edge)
            session.commit()
        session.delete(copied)
        session.commit()
        if not edge_before_delete:
            session.add(edge)
            session.commit()
        assert session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_references "
                "WHERE project_id=:p AND object_key=:key "
                "AND source_relation='asset_edges_datatable' "
                "AND source_id=:copy)"
            ),
            {"p": w.f.project, "key": archive.key, "copy": copied_id},
        )
        session.delete(edge)
        session.commit()
        assert not session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_references "
                "WHERE project_id=:p AND source_relation='asset_edges_datatable' "
                "AND source_id=:copy)"
            ),
            {"p": w.f.project, "copy": copied_id},
        )


def test_typed_file_reference_retains_table_archive(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        archive = archive_to_parquet(session, w.table_id)
        session.commit()
        linked_file = FileAsset(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            name="Shared archive",
            filename="archive.parquet",
            blob_key=archive.key,
        )
        session.add(linked_file)
        session.commit()
        assert session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_references "
                "WHERE project_id=:p AND object_key=:key "
                "AND source_relation='files' AND source_id=:file)"
            ),
            {"p": w.f.project, "key": archive.key, "file": linked_file.id},
        )
        session.delete(linked_file)
        session.commit()


def test_saved_revision_and_live_copy_keep_exact_archive_after_source_deletion(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        archive = archive_to_parquet(session, table.id)
        head = table.live_transaction_id
        version = AssetVersion(
            tenant_id=w.f.tenant,
            asset_kind="datatable",
            asset_id=table.id,
            snapshot={"live_transaction_id": str(head), "archived_parquet_key": archive.key},
        )
        session.add(version)
        other = DataTable(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            display_name="Shared archive",
            pg_table_name=f"data_{w.f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
            columns=table.columns,
            storage_format="native",
            archived_parquet_key=archive.key,
        )
        session.add(other)
        session.commit()
        source_id, other_id, history_id = table.id, other.id, version.id
        session.delete(table)
        session.commit()
        refs = session.execute(
            text(
                "SELECT source_relation,source_id FROM lodge_private.table_storage_references "
                "WHERE project_id=:p AND object_key=:key"
            ),
            {"p": w.f.project, "key": archive.key},
        ).all()
        assert ("data_tables", source_id) not in refs
        assert ("data_tables", other_id) in refs
        assert ("asset_versions", history_id) in refs
        # Root history relabeling after source deletion must not discard its
        # captured revision evidence once the source transaction has cascaded.
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.table_storage_references "
                    "WHERE source_relation='asset_versions' AND source_id=:id"
                ),
                {"id": history_id},
            )
            >= 2
        )


def test_deletion_tombstone_blocks_new_shared_reference(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        archive = archive_to_parquet(session, table.id)
        session.commit()
        session.execute(
            text(
                "UPDATE lodge_private.table_storage_objects SET state='deleting' "
                "WHERE project_id=:p AND object_key=:key"
            ),
            {"p": w.f.project, "key": archive.key},
        )
        session.commit()
        copied = DataTable(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            display_name="Copy",
            pg_table_name=f"data_{w.f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
            columns=[],
            storage_format="native",
            archived_parquet_key=archive.key,
        )
        session.add(copied)
        with pytest.raises(DBAPIError) as error:
            session.commit()
        assert error.value.orig.pgcode == "55000"


def test_lineage_group_follows_multi_row_edge_statements(world, monkeypatch):
    """One statement inserting or deleting many row edges groups the table once
    and leaves the same references the per-edge trigger left."""

    w = world

    def referenced(session: Session, table_id: uuid.UUID) -> bool:
        return bool(
            session.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_references "
                    "WHERE project_id=:p AND source_relation='asset_edges_datatable' "
                    "AND source_id=:t)"
                ),
                {"p": w.f.project, "t": table_id},
            )
        )

    with system(monkeypatch), Session(w.owner_engine) as session:
        archive_to_parquet(session, w.table_id)
        session.commit()
        edge_ids = [uuid.uuid4() for _ in range(3)]
        session.execute(
            text(
                "INSERT INTO asset_edges (id, tenant_id, upstream_kind, upstream_id, "
                "downstream_kind, downstream_id, edge_type, locator, emitter_kind, created_at, "
                "updated_at) "
                "SELECT edge_id, :tenant, 'datatable', :table, 'datatable', :table, "
                "'derived_from', jsonb_build_object('row_ids', jsonb_build_array(n)), "
                "'system', now(), now() "
                "FROM unnest(CAST(:ids AS uuid[])) WITH ORDINALITY AS item(edge_id, n)"
            ),
            {"tenant": w.f.tenant, "table": w.table_id, "ids": edge_ids},
        )
        session.commit()
        assert referenced(session, w.table_id)

        session.execute(
            text("DELETE FROM asset_edges WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": edge_ids[:2]},
        )
        session.commit()
        assert referenced(session, w.table_id)

        session.execute(text("DELETE FROM asset_edges WHERE id = :id"), {"id": edge_ids[2]})
        session.commit()
        assert not referenced(session, w.table_id)
