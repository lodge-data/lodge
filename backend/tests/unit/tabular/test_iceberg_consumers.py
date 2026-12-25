"""Integration tests for DataTable consumers made engine-aware for Iceberg.

Three consumers used to read ``DataTableTransaction.parquet_object_key`` (or its
blob) directly, which breaks on an Iceberg-backed table where that field is an
``iceberg://{namespace}/{table}`` sentinel rather than a real object key:

- Python input staging (``stage_inputs_to_tmpdir``);
- queued table storage cleanup;
- web-corpus foundry availability (``table_storage_status``).

These tests pin the load-bearing properties on iceberg tables, plus the latent
native-append-merge fix (the old loader read only the live transaction's blob,
which for an appended native table is just the last delta).
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pandas as pd
import pyarrow.parquet as pq
import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

import backend.core.tables.iceberg as iceberg_pkg
from backend.api.foundry_web_corpus.storage import table_storage_status
from backend.config import Settings
from backend.core.tables.iceberg import get_catalog, table_identifier
from backend.core.tables.transactions import commit_append, commit_snapshot
from backend.core.transforms.runners.stage_inputs import stage_inputs_to_tmpdir
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    STORAGE_FORMAT_NATIVE,
    DataTable,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.support.table_storage_cleanup import drain_table_cleanup, remove_table_history

pytestmark = pytest.mark.integration

_CATALOG_SCHEMA = "iceberg_consumers_test"
_SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "label", "type": "TEXT"}]
_ROW_CAP = 1000


@pytest.fixture
def iceberg_catalog(database_url: str, tmp_path, monkeypatch):
    cfg = Settings(
        iceberg_enabled=True,
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path / "objstore"),
        iceberg_warehouse_prefix="iceberg",
        iceberg_catalog_schema=_CATALOG_SCHEMA,
        iceberg_catalog_name="lodge_test",
        database_url=database_url,
    )
    catalog = get_catalog(cfg)
    monkeypatch.setattr(iceberg_pkg, "get_catalog", lambda *a, **k: catalog)
    yield catalog
    sync = database_url.replace("+asyncpg", "")
    engine = create_engine(sync)
    try:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{_CATALOG_SCHEMA}" CASCADE'))
    finally:
        engine.dispose()


def _make_dt(session: Session, project: Project, *, name: str, storage_format: str) -> DataTable:
    dt = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=name,
        pg_table_name=f"data_{project.id.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=_SCHEMA,
        row_count=0,
        storage_format=storage_format,
    )
    session.add(dt)
    session.commit()
    session.refresh(dt)
    return dt


def _seed_snapshot(session: Session, dt: DataTable, df: pd.DataFrame, key: str) -> None:
    commit_snapshot(
        session, datatable_id=dt.id, df=df, schema_snapshot=_SCHEMA, idempotency_key=key
    )
    session.commit()
    session.refresh(dt)


def _append(session: Session, dt: DataTable, df: pd.DataFrame, key: str) -> None:
    commit_append(session, datatable_id=dt.id, df=df, schema_snapshot=_SCHEMA, idempotency_key=key)
    session.commit()
    session.refresh(dt)


# --------------------------------------------------------------------------- #
# FIX 2: Python input staging
# --------------------------------------------------------------------------- #


def test_stage_inputs_writes_iceberg_parquet(db_session, project, iceberg_catalog, tmp_path):
    dt = _make_dt(db_session, project, name="stg-ice", storage_format=STORAGE_FORMAT_ICEBERG)
    _seed_snapshot(
        db_session,
        dt,
        pd.DataFrame({"id": [1, 2, 3, 4, 5], "label": list("abcde")}),
        "s",
    )

    resolved = [SimpleNamespace(name="input_a", datatable=dt, dataframe=None)]
    staged_inputs = stage_inputs_to_tmpdir(
        db_session,
        resolved,
        tmp_path,
        row_cap=_ROW_CAP,
        too_large_message="too large",
        error_cls=RuntimeError,
    )
    meta_path = staged_inputs.manifest_path

    assert meta_path.exists()
    assert json.loads(meta_path.read_text()) == [{"name": "input_a", "path": "in_input_a.parquet"}]
    staged = pq.read_table(tmp_path / "in_input_a.parquet").to_pandas()
    assert sorted(staged["id"].tolist()) == [1, 2, 3, 4, 5]


def test_stage_inputs_native_append_writes_merged_rows(db_session, project, tmp_path):
    dt = _make_dt(db_session, project, name="stg-native", storage_format=STORAGE_FORMAT_NATIVE)
    _seed_snapshot(db_session, dt, pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}), "s")
    _append(db_session, dt, pd.DataFrame({"id": [3, 4], "label": ["c", "d"]}), "a")

    resolved = [SimpleNamespace(name="input_a", datatable=dt, dataframe=None)]
    stage_inputs_to_tmpdir(
        db_session,
        resolved,
        tmp_path,
        row_cap=_ROW_CAP,
        too_large_message="too large",
        error_cls=RuntimeError,
    )

    staged = pq.read_table(tmp_path / "in_input_a.parquet").to_pandas()
    assert sorted(staged["id"].tolist()) == [1, 2, 3, 4]


def test_stage_inputs_no_committed_data_raises(db_session, project, iceberg_catalog, tmp_path):
    dt = _make_dt(db_session, project, name="stg-empty", storage_format=STORAGE_FORMAT_ICEBERG)

    resolved = [SimpleNamespace(name="input_a", datatable=dt, dataframe=None)]
    with pytest.raises(RuntimeError):
        stage_inputs_to_tmpdir(
            db_session,
            resolved,
            tmp_path,
            row_cap=_ROW_CAP,
            too_large_message="too large",
            error_cls=RuntimeError,
        )


# --------------------------------------------------------------------------- #
# FIX 3: table hard-delete cleanup
# --------------------------------------------------------------------------- #


def test_delete_iceberg_drops_unreferenced_catalog_and_skips_sentinel(
    db_session, owner_engine, project, iceberg_catalog, monkeypatch
):
    dt = _make_dt(db_session, project, name="del-ice", storage_format=STORAGE_FORMAT_ICEBERG)
    _seed_snapshot(db_session, dt, pd.DataFrame({"id": [1, 2, 3], "label": list("abc")}), "s")
    _append(db_session, dt, pd.DataFrame({"id": [4], "label": ["d"]}), "a")
    db_session.commit()
    identifier = table_identifier(dt.project_id, dt.id, tenant_id=dt.tenant_id)
    assert iceberg_catalog.table_exists(identifier)
    table_id = dt.id
    remove_table_history(owner_engine, table_id, harness_session=db_session)
    db_session.delete(dt)
    db_session.commit()
    # Bytes and catalog remain until the committed cleanup request is run.
    assert iceberg_catalog.table_exists(identifier)
    result = drain_table_cleanup(
        owner_engine, project.id, table_id, monkeypatch, harness_session=db_session
    )
    assert result["deleted"] >= 1
    assert not iceberg_catalog.table_exists(identifier)


def test_delete_iceberg_missing_catalog_table_does_not_raise(
    db_session, owner_engine, project, iceberg_catalog, monkeypatch
):
    dt = _make_dt(db_session, project, name="del-gone", storage_format=STORAGE_FORMAT_ICEBERG)
    table_id = dt.id
    db_session.delete(dt)
    db_session.commit()
    drain_table_cleanup(owner_engine, project.id, table_id, monkeypatch, harness_session=db_session)


def test_delete_native_purges_only_unreferenced_transaction_blobs(
    db_session, owner_engine, project, monkeypatch
):
    dt = _make_dt(db_session, project, name="del-native", storage_format=STORAGE_FORMAT_NATIVE)
    _seed_snapshot(db_session, dt, pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}), "s")
    db_session.commit()
    table_id = dt.id
    remove_table_history(owner_engine, table_id, harness_session=db_session)
    db_session.delete(dt)
    db_session.commit()
    assert (
        drain_table_cleanup(
            owner_engine, project.id, table_id, monkeypatch, harness_session=db_session
        )["deleted"]
        > 0
    )


# --------------------------------------------------------------------------- #
# FIX 4: web-corpus foundry availability
# --------------------------------------------------------------------------- #


def test_foundry_status_available_for_iceberg(db_session, project, iceberg_catalog):
    dt = _make_dt(db_session, project, name="foundry-ice", storage_format=STORAGE_FORMAT_ICEBERG)
    _seed_snapshot(db_session, dt, pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}), "s")

    tx = db_session.get(DataTableTransaction, dt.live_transaction_id)
    assert tx is not None
    assert tx.iceberg_snapshot_id is not None
    # The sentinel key would make get_object_storage().exists(...) false/raise;
    # the engine-aware path must short-circuit to "available".
    assert tx.parquet_object_key.startswith("iceberg://")

    status, error = table_storage_status(db_session, dt, tx)

    assert status == "available"
    assert error is None


def test_foundry_status_missing_for_iceberg_without_snapshot(db_session, project):
    dt = _make_dt(db_session, project, name="foundry-nosnap", storage_format=STORAGE_FORMAT_ICEBERG)
    tx = DataTableTransaction(
        id=uuid.uuid4(),
        tenant_id=dt.tenant_id,
        datatable_id=dt.id,
        transaction_type="snapshot",
        parquet_object_key="iceberg://ns/tbl",
        row_count=0,
        iceberg_snapshot_id=None,
    )
    dt.live_transaction_id = tx.id

    status, error = table_storage_status(db_session, dt, tx)

    assert status == "missing_blob"
    assert error is not None


# --------------------------------------------------------------------------- #
# FIX 5: tabular-ontology source health (engine-aware)
# --------------------------------------------------------------------------- #


def test_source_health_iceberg_no_false_missing_files(
    db_session, project, iceberg_catalog, tmp_path
):
    # Iceberg tables have no DataTableFile rows; the native "rows but no active
    # data files" check must NOT fire — the snapshot is the source of truth.
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.modules.ontology.tabular_mapping.sources.health import (
        _transaction_storage_issues,
    )

    dt = _make_dt(db_session, project, name="health-ice", storage_format=STORAGE_FORMAT_ICEBERG)
    _seed_snapshot(db_session, dt, pd.DataFrame({"id": [1, 2, 3], "label": list("abc")}), "s")

    issues = _transaction_storage_issues(
        db_session, datatable=dt, backend=LocalFilesystemBackend(str(tmp_path / "hb"))
    )
    assert issues == []


# --------------------------------------------------------------------------- #
# FIX 6: project delete drops iceberg catalog tables (no orphaned warehouse)
# --------------------------------------------------------------------------- #


def test_project_cleanup_drops_iceberg_catalog_table(db_session, project, iceberg_catalog):
    from backend.modules.ontology.e2e_scale.project_cleanup import (
        _delete_project_harness_artifacts,
    )

    dt = _make_dt(db_session, project, name="proj-del-ice", storage_format=STORAGE_FORMAT_ICEBERG)
    _seed_snapshot(db_session, dt, pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}), "s")
    identifier = table_identifier(dt.project_id, dt.id, tenant_id=dt.tenant_id)
    assert iceberg_catalog.table_exists(identifier)

    _delete_project_harness_artifacts(db_session, project)

    # The catalog table (warehouse data) is dropped, not orphaned.
    assert iceberg_catalog.table_exists(identifier) is False


def test_strict_project_purge_can_resume_after_partial_metadata_deletion(
    db_session, project, iceberg_catalog
):
    from backend.core.tables.iceberg.writer import drop_datatable_table

    dt = _make_dt(
        db_session, project, name="strict-project-purge", storage_format=STORAGE_FORMAT_ICEBERG
    )
    _seed_snapshot(db_session, dt, pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}), "strict")
    identifier = table_identifier(dt.project_id, dt.id, tenant_id=dt.tenant_id)
    table = iceberg_catalog.load_table(identifier)
    table.io.delete(table.metadata_location)
    assert drop_datatable_table(dt, strict=True) > 0
    assert iceberg_catalog.table_exists(identifier) is False
    assert drop_datatable_table(dt, strict=True) == 0


def test_strict_project_purge_stops_between_files_and_retains_catalog(
    db_session, project, iceberg_catalog
):
    from backend.core.tables.iceberg.writer import drop_datatable_table

    dt = _make_dt(
        db_session, project, name="cancel-project-purge", storage_format=STORAGE_FORMAT_ICEBERG
    )
    _seed_snapshot(db_session, dt, pd.DataFrame({"id": [1], "label": ["a"]}), "cancel")
    identifier = table_identifier(dt.project_id, dt.id, tenant_id=dt.tenant_id)
    visited = 0

    def stop():
        nonlocal visited
        visited += 1
        if visited == 2:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        drop_datatable_table(dt, strict=True, checkpoint=stop)
    assert iceberg_catalog.table_exists(identifier)
    drop_datatable_table(dt, strict=True)
    assert iceberg_catalog.table_exists(identifier) is False
