"""Ingested DataTables must record a materialization checkpoint.

Transform outputs always emitted one; ingested tables did not. Anything that
binds itself to the source snapshot it read looks this up -- most visibly
``start_tabular_materialization_projection``, which fills a projection run's
``source_materialization_id`` from it, and the ``asset_boundary`` projection
proof, which then requires that field. With no checkpoint the proof failed
for every projection off an uploaded table, permanently.
"""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.tables.ingestion.core import (
    append_table_from_dataframe,
    create_table_from_dataframe,
)
from backend.models.assets.materializations import AssetMaterialization
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE
from backend.modules.assets import AssetKind
from backend.modules.lineage import latest_materialization
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _native_tables(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    storage = LocalFilesystemBackend(tmp_path / "table-storage")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)
    monkeypatch.setattr(
        "backend.core.tables.ingestion.core.resolve_new_table_storage_format",
        lambda: STORAGE_FORMAT_NATIVE,
    )


def _materializations(session: Session, asset_id) -> list[AssetMaterialization]:
    return list(
        session.exec(
            select(AssetMaterialization)
            .where(AssetMaterialization.asset_kind == AssetKind.DATATABLE.value)
            .where(AssetMaterialization.asset_id == asset_id)
        ).all()
    )


def test_ingesting_a_table_records_a_materialization(db_session: Session, project: Project) -> None:
    table = create_table_from_dataframe(
        db_session,
        project.id,
        "Coach Roster",
        pd.DataFrame({"first_name": ["Rick"], "last_name": ["Penlow"]}),
        source_filename="roster.csv",
        content_hash="hash-ingest-1",
    )

    rows = _materializations(db_session, table.id)

    assert len(rows) == 1, "an ingested table must be bindable as a source"
    assert rows[0].metadata_json["materialization_role"] == "ingest_output"
    assert rows[0].metadata_json["label"] == "ingested"


def test_the_checkpoint_pins_the_committed_transaction(
    db_session: Session, project: Project
) -> None:
    """The point of the checkpoint is naming the snapshot that was read."""
    table = create_table_from_dataframe(
        db_session,
        project.id,
        "Coach Roster",
        pd.DataFrame({"first_name": ["Rick"], "last_name": ["Penlow"]}),
        content_hash="hash-ingest-2",
    )

    rows = _materializations(db_session, table.id)

    assert table.live_transaction_id is not None
    assert rows[0].metadata_json["transaction_id"] == str(table.live_transaction_id)


def test_latest_materialization_finds_it_the_way_the_projector_does(
    db_session: Session, project: Project
) -> None:
    """This is the exact lookup start_tabular_materialization_projection runs."""
    table = create_table_from_dataframe(
        db_session,
        project.id,
        "Coach Roster",
        pd.DataFrame({"first_name": ["Rick"], "last_name": ["Penlow"]}),
        content_hash="hash-ingest-3",
    )

    found = latest_materialization(
        db_session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=table.id,
        tenant_id=table.tenant_id,
    )

    assert found is not None, "the projector must be able to bind this source"
    assert found.asset_id == table.id


def test_appending_records_a_further_checkpoint(db_session: Session, project: Project) -> None:
    """An append advances the live transaction, so it is a new snapshot."""
    table = create_table_from_dataframe(
        db_session,
        project.id,
        "Coach Roster",
        pd.DataFrame({"first_name": ["Rick"], "last_name": ["Penlow"]}),
        content_hash="hash-ingest-4",
    )
    append_table_from_dataframe(
        db_session,
        datatable_id=table.id,
        project_id=project.id,
        df=pd.DataFrame({"first_name": ["Rickard"], "last_name": ["Penlow"]}),
        content_hash="hash-append-4",
    )

    labels = sorted(r.metadata_json["label"] for r in _materializations(db_session, table.id))

    assert labels == ["append", "ingested"]


def test_ingest_survives_a_failing_materialization_emit(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rows are already durable; a lineage hiccup must not lose them."""
    import backend.modules.lineage as lineage_module

    def boom(*args, **kwargs):
        raise RuntimeError("lineage down")

    monkeypatch.setattr(lineage_module, "record_materialization", boom)

    table = create_table_from_dataframe(
        db_session,
        project.id,
        "Coach Roster",
        pd.DataFrame({"first_name": ["Rick"], "last_name": ["Penlow"]}),
        content_hash="hash-ingest-5",
    )

    assert table.id is not None
    assert table.live_transaction_id is not None


def test_callers_that_emit_their_own_lineage_can_opt_out(
    db_session: Session, project: Project
) -> None:
    """One write must put exactly one event on the freshness stream.

    The SQL transform executor materializes through this helper and then
    emits the output's materialization itself, with the transform's own
    metadata. Emitting from both would double-count.
    """
    table = create_table_from_dataframe(
        db_session,
        project.id,
        "Transform Output",
        pd.DataFrame({"first_name": ["Rick"], "last_name": ["Penlow"]}),
        content_hash="hash-optout",
        emit_materialization=False,
    )

    assert _materializations(db_session, table.id) == []


def test_background_ingest_scopes_canonical_storage_to_table_tenant(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """A worker with no request context must still write and read its table."""
    from backend.config import settings
    from backend.core.tables.duckdb import read_datatable_rows
    from backend.core.tables.storage import parquet

    inner = LocalFilesystemBackend(tmp_path, signing_secret="test-signing-secret-32-chars")
    scoped = TenantScopedBackend(inner)
    monkeypatch.setattr(parquet, "_get_backend", lambda: scoped)
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")

    with tenant_scope(None):
        table = create_table_from_dataframe(
            db_session,
            project.id,
            "Worker Output",
            pd.DataFrame({"school_code": ["A01", "A02"]}),
            content_hash="hash-worker-tenant-scope",
        )
        assert get_tenant_id() is None

        rows = read_datatable_rows(db_session, table).rows
        assert get_tenant_id() is None

    assert [row["school_code"] for row in rows] == ["A01", "A02"]
    assert any(
        key.startswith(f"tenants/{project.tenant_id}/datatables/{project.id}/{table.id}/")
        for key in inner.list("")
    )
