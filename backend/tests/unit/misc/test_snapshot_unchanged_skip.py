"""An identical re-commit keeps the head snapshot instead of writing a new one.

Google Sheets syncs and pipeline transforms rewrite every row of their tables
every few minutes. Each identical rewrite used to land as a new transaction,
which marked every mapping on the table stale, re-dispatched them, and had
them contend for the table's storage lock. These tests pin the opt-in skip:
same rows (``__row_id`` aside) keep the head, publish nothing and record no
version; any real change, a schema-only one included, still commits; and
writers that did not opt in still leave a new revision behind.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session, func, select

import backend.core.tables.iceberg as iceberg_pkg
from backend.config import Settings
from backend.core.tables.iceberg import get_catalog
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.storage.tiered_read import read_rows
from backend.core.tables.transactions import commit_snapshot
from backend.core.tables.transactions.fingerprint import snapshot_fingerprint
from backend.core.transforms.lineage.row_sources import encode_row_sources
from backend.models.assets.versions import AssetVersion
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    STORAGE_FORMAT_NATIVE,
    DataTable,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.object_storage.local import LocalFilesystemBackend

_SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "label", "type": "TEXT"}]
_CATALOG_SCHEMA = "snapshot_unchanged_test"


def _rows(**overrides: list) -> pd.DataFrame:
    frame = {
        "id": [1, 2],
        "label": ["a", "b"],
        "__row_id": [str(uuid.uuid4()) for _ in range(2)],
    }
    frame.update(overrides)
    return pd.DataFrame(frame)


# --------------------------------------------------------------------------- #
# The fingerprint itself
# --------------------------------------------------------------------------- #


def test_fingerprint_ignores_row_ids_but_sees_every_real_difference() -> None:
    base = snapshot_fingerprint(_rows(), _SCHEMA)
    assert snapshot_fingerprint(_rows(), _SCHEMA) == base  # fresh __row_id values
    assert snapshot_fingerprint(_rows(label=["a", "c"]), _SCHEMA) != base
    assert snapshot_fingerprint(_rows(id=[2, 1], label=["b", "a"]), _SCHEMA) != base  # order
    assert (
        snapshot_fingerprint(_rows(), [{"name": "id", "type": "TEXT"}, _SCHEMA[1]]) != base
    )  # declared type
    assert (
        snapshot_fingerprint(_rows(), [_SCHEMA[0], {**_SCHEMA[1], "markings": ["pii"]}]) != base
    )  # declared marking
    assert snapshot_fingerprint(_rows().iloc[:1], _SCHEMA) != base  # row count


def test_fingerprint_keeps_lookalike_values_apart() -> None:
    def text_column(*values: object) -> str:
        return snapshot_fingerprint(pd.DataFrame({"note": list(values)}), [])

    # An emptied Sheets cell and the literal text "None" are different content.
    assert text_column(None) != text_column("None")
    assert text_column(float("nan")) != text_column("nan")
    assert text_column(1, "a") != text_column("1", "a")
    assert text_column("", "a") != text_column(None, "a")


def test_fingerprint_records_row_identity_presence_and_schema() -> None:
    rows = _rows()
    schema = [*_SCHEMA, {"name": "__row_id", "type": "TEXT"}]
    fingerprint = snapshot_fingerprint(rows, schema)

    assert snapshot_fingerprint(rows.drop(columns="__row_id"), _SCHEMA) != fingerprint
    assert snapshot_fingerprint(rows.drop(columns="__row_id"), schema) != fingerprint
    assert snapshot_fingerprint(rows, _SCHEMA) != fingerprint
    assert snapshot_fingerprint(_rows(), schema) == fingerprint


def test_fingerprint_hashes_unhashable_cells_by_their_text() -> None:
    frame = pd.DataFrame({"id": [1], "tags": [["x", "y"]]})
    other = pd.DataFrame({"id": [1], "tags": [["x", "z"]]})
    assert snapshot_fingerprint(frame, []) == snapshot_fingerprint(frame.copy(), [])
    assert snapshot_fingerprint(frame, []) != snapshot_fingerprint(other, [])


# --------------------------------------------------------------------------- #
# commit_snapshot on both storage engines
# --------------------------------------------------------------------------- #


@pytest.fixture
def native_storage(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    storage = LocalFilesystemBackend(tmp_path / "table-storage")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)
    monkeypatch.setattr(
        "backend.core.tables.ingestion.core.resolve_new_table_storage_format",
        lambda: STORAGE_FORMAT_NATIVE,
    )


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
        database_migration_url=database_url,
    )
    catalog = get_catalog(cfg)
    monkeypatch.setattr(iceberg_pkg, "get_catalog", lambda *a, **k: catalog)
    yield catalog
    engine = create_engine(database_url.replace("+asyncpg", ""))
    try:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{_CATALOG_SCHEMA}" CASCADE'))
    finally:
        engine.dispose()


def _table(session: Session, project: Project, storage_format: str) -> DataTable:
    dt = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=f"sheet tab {uuid.uuid4().hex[:6]}",
        pg_table_name=f"data_{project.id.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=_SCHEMA,
        row_count=0,
        storage_format=storage_format,
    )
    session.add(dt)
    session.commit()
    session.refresh(dt)
    return dt


def _commit(
    session: Session,
    dt: DataTable,
    df: pd.DataFrame,
    *,
    schema: list[dict] = _SCHEMA,
    skip_unchanged: bool = True,
):
    result = commit_snapshot(
        session,
        datatable_id=dt.id,
        df=df,
        schema_snapshot=schema,
        idempotency_key=f"tx:{uuid.uuid4()}",
        skip_unchanged=skip_unchanged,
    )
    session.commit()
    session.refresh(dt)
    return result


def _count(session: Session, model, *where) -> int:
    return int(session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


def _transactions(session: Session, dt: DataTable) -> int:
    return _count(session, DataTableTransaction, DataTableTransaction.datatable_id == dt.id)


def _materialized_events(session: Session, dt: DataTable) -> int:
    return _count(
        session,
        DomainEvent,
        DomainEvent.verb == "datatable.materialized",
        DomainEvent.asset_id == dt.id,
    )


def _versions(session: Session, dt: DataTable) -> int:
    return _count(
        session,
        AssetVersion,
        AssetVersion.asset_kind == "datatable",
        AssetVersion.asset_id == dt.id,
    )


@pytest.mark.integration
@pytest.mark.parametrize("storage_format", [STORAGE_FORMAT_NATIVE, STORAGE_FORMAT_ICEBERG])
def test_identical_recommit_keeps_the_head_and_publishes_nothing(
    request: pytest.FixtureRequest,
    db_session: Session,
    project: Project,
    storage_format: str,
) -> None:
    request.getfixturevalue(
        "native_storage" if storage_format == STORAGE_FORMAT_NATIVE else "iceberg_catalog"
    )
    dt = _table(db_session, project, storage_format)

    first = _commit(db_session, dt, _rows())
    assert first.unchanged is False
    head = dt.live_transaction_id
    events = _materialized_events(db_session, dt)

    again = _commit(db_session, dt, _rows())  # same rows, fresh __row_id values
    assert again.unchanged is True
    assert again.transaction_id == head
    assert dt.live_transaction_id == head
    assert _transactions(db_session, dt) == 1
    assert _materialized_events(db_session, dt) == events

    changed = _commit(db_session, dt, _rows(label=["a", "changed"]))
    assert changed.unchanged is False
    assert dt.live_transaction_id == changed.transaction_id != head
    assert _transactions(db_session, dt) == 2


@pytest.mark.integration
def test_writers_that_did_not_opt_in_still_commit_identical_rows(
    native_storage: None, db_session: Session, project: Project
) -> None:
    dt = _table(db_session, project, STORAGE_FORMAT_NATIVE)
    _commit(db_session, dt, _rows())
    head = dt.live_transaction_id

    # A restore, merge or pipeline output must leave its own revision behind.
    result = _commit(db_session, dt, _rows(), skip_unchanged=False)

    assert result.unchanged is False
    assert dt.live_transaction_id == result.transaction_id != head


@pytest.mark.integration
@pytest.mark.parametrize("storage_format", [STORAGE_FORMAT_NATIVE, STORAGE_FORMAT_ICEBERG])
def test_lineage_repairs_persist_when_user_values_are_unchanged(
    request: pytest.FixtureRequest,
    db_session: Session,
    project: Project,
    storage_format: str,
) -> None:
    request.getfixturevalue(
        "native_storage" if storage_format == STORAGE_FORMAT_NATIVE else "iceberg_catalog"
    )
    dt = _table(db_session, project, storage_format)
    schema = [*_SCHEMA, {"name": "__lodge_row_sources", "type": "TEXT"}]
    old = _rows().drop(columns="__row_id").assign(__lodge_row_sources=encode_row_sources([]))
    legacy = _commit(db_session, dt, old, schema=schema)

    # The first repair adds identities without changing any business values.
    identified = old.assign(__row_id=[str(uuid.uuid4()) for _ in old.index])
    schema = [*schema, {"name": "__row_id", "type": "TEXT"}]
    repaired_ids = _commit(db_session, dt, identified, schema=schema)
    assert repaired_ids.unchanged is False
    assert repaired_ids.transaction_id != legacy.transaction_id
    persisted = read_rows(db_session, dt, include_internal_columns=True).rows
    assert [row["__row_id"] for row in persisted] == identified["__row_id"].tolist()

    # The next repair fills in the previously empty trail, again with the same values.
    upstream, snapshot = uuid.uuid4(), uuid.uuid4()
    traced = identified.assign(
        __lodge_row_sources=[
            encode_row_sources([(upstream, snapshot, f"source-{index}")]) for index in old.index
        ]
    )
    repaired_sources = _commit(db_session, dt, traced, schema=schema)
    assert repaired_sources.unchanged is False
    assert repaired_sources.transaction_id != repaired_ids.transaction_id
    persisted = read_rows(db_session, dt, include_internal_columns=True).rows
    assert [row["__lodge_row_sources"] for row in persisted] == traced[
        "__lodge_row_sources"
    ].tolist()

    # A normal identical rerun still retains the row ids downstream trails reference.
    again = _commit(
        db_session,
        dt,
        traced.assign(__row_id=[str(uuid.uuid4()) for _ in old.index]),
        schema=schema,
    )
    assert again.unchanged is True
    assert again.transaction_id == repaired_sources.transaction_id
    persisted = read_rows(db_session, dt, include_internal_columns=True).rows
    assert [row["__row_id"] for row in persisted] == identified["__row_id"].tolist()


@pytest.mark.integration
def test_a_schema_only_change_such_as_a_marking_still_commits(
    native_storage: None, db_session: Session, project: Project
) -> None:
    dt = _table(db_session, project, STORAGE_FORMAT_NATIVE)
    _commit(db_session, dt, _rows())
    head = dt.live_transaction_id

    marked = [_SCHEMA[0], {**_SCHEMA[1], "markings": ["pii"]}]
    result = _commit(db_session, dt, _rows(), schema=marked)

    assert result.unchanged is False
    assert dt.live_transaction_id != head


@pytest.mark.integration
def test_reingest_of_the_same_rows_records_no_new_version(
    native_storage: None, db_session: Session, project: Project
) -> None:
    rows = pd.DataFrame({"athlete": ["A. Smith", "B. Jones"], "tier": ["Gold", "Silver"]})

    def ingest(frame: pd.DataFrame, target: uuid.UUID | None = None) -> DataTable:
        return create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="Roster tab",
            df=frame,
            target_datatable_id=target,
            skip_unchanged=True,
        )

    dt = ingest(rows)
    versions = _versions(db_session, dt)
    head = dt.live_transaction_id

    again = ingest(rows.copy(), dt.id)
    assert again.id == dt.id
    assert again.live_transaction_id == head
    assert _versions(db_session, dt) == versions

    edited = ingest(rows.assign(tier=["Gold", "Bronze"]), dt.id)
    assert edited.live_transaction_id != head
    assert _versions(db_session, dt) == versions + 1
