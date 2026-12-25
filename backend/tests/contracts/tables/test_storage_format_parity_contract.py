"""Native and Iceberg DataTables behave identically on every key table path.

Each behavior runs once per storage engine, so a feature built and tested only
against one engine fails here instead of in the deployment that enables the
other. Beyond plain parity, the cases a deployment meets when it turns Iceberg
on for new tables only:

- an existing table keeps its engine when it is re-ingested;
- a branch working copy takes its Main table's engine, whatever new tables get,
  and merges back without changing Main's engine;
- a commit whose transaction rolls back leaves no rows behind for the next one;
- deleting a table releases its storage;
- a tenant cannot see another tenant's Iceberg catalog rows.
"""
# ruff: noqa: F811

from __future__ import annotations

import uuid
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session, select

import backend.core.tables.iceberg as iceberg_pkg
from backend.config import settings
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.duckdb import query_datatable, read_datatable_arrow
from backend.core.tables.duckdb.export import write_datatable_parquet
from backend.core.tables.iceberg import table_identifier
from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
from backend.core.tables.iceberg.writer import drop_datatable_table
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.storage.tiered_read import read_rows
from backend.core.tables.transactions import commit_append, commit_snapshot, commit_upsert
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    STORAGE_FORMAT_NATIVE,
    DataTable,
)
from backend.models.tenants.tenants import Tenant
from backend.tests.integration.branches.branch_merge_helpers import commit_everything, merge, new_branch
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.iceberg_warehouse import warehouse  # noqa: F401
from backend.tests.support.table_storage_cleanup import drain_table_cleanup, remove_table_history

pytestmark = pytest.mark.integration

ENGINES = (STORAGE_FORMAT_NATIVE, STORAGE_FORMAT_ICEBERG)
COLUMNS = ["id", "label"]
SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "label", "type": "TEXT"}]


def _frame(*rows: tuple[int, str]) -> pd.DataFrame:
    return pd.DataFrame({"id": [r[0] for r in rows], "label": [r[1] for r in rows]})


def _other(engine: str) -> str:
    return STORAGE_FORMAT_NATIVE if engine == STORAGE_FORMAT_ICEBERG else STORAGE_FORMAT_ICEBERG


def _new_tables_use(monkeypatch: pytest.MonkeyPatch, engine: str) -> None:
    """What a deployment's LODGE_NEW_TABLE_STORAGE_FORMAT says. The engine stays
    enabled: tables created under Iceberg need it to stay readable."""
    monkeypatch.setattr(settings, "new_table_storage_format", engine)


@pytest.fixture(params=ENGINES)
def storage_engine(request: pytest.FixtureRequest, warehouse: Path, monkeypatch) -> str:
    _new_tables_use(monkeypatch, request.param)
    return str(request.param)


def _rows(session: Session, table: DataTable, transaction_id: uuid.UUID | None = None) -> list:
    arrow = read_datatable_arrow(session, table, transaction_id=transaction_id)
    frame = arrow.to_pandas()[COLUMNS].sort_values("id").reset_index(drop=True)
    return [tuple(row) for row in frame.itertuples(index=False)]


def _ingest(session: Session, project: Project, df: pd.DataFrame, **kwargs) -> DataTable:
    table = create_table_from_dataframe(
        session, project_id=project.id, display_name="parity", df=df, **kwargs
    )
    session.commit()
    session.refresh(table)
    return table


def _append(session: Session, table: DataTable, df: pd.DataFrame, key: str) -> uuid.UUID:
    committed = commit_append(
        session,
        datatable_id=table.id,
        df=df,
        schema_snapshot=table.columns,
        idempotency_key=key,
    )
    return committed.transaction_id


def test_a_new_table_takes_the_configured_engine_and_reads_back(
    db_session: Session, project: Project, storage_engine: str
) -> None:
    table = _ingest(db_session, project, _frame((1, "a"), (2, "b")))

    assert table.storage_format == storage_engine
    assert _rows(db_session, table) == [(1, "a"), (2, "b")]


def test_append_upsert_and_replace_read_back_at_every_version(
    db_session: Session, project: Project, storage_engine: str
) -> None:
    table = _ingest(db_session, project, _frame((1, "a"), (2, "b")))
    first = table.live_transaction_id

    appended = _append(db_session, table, _frame((3, "c")), "append")
    upserted = commit_upsert(
        db_session,
        datatable_id=table.id,
        df=_frame((2, "B"), (4, "d")),
        schema_snapshot=table.columns,
        idempotency_key="upsert",
        key_columns=["id"],
    ).transaction_id
    replaced = commit_snapshot(
        db_session,
        datatable_id=table.id,
        df=_frame((9, "z")),
        schema_snapshot=SCHEMA,
        idempotency_key="replace",
    ).transaction_id
    db_session.commit()
    db_session.refresh(table)

    assert _rows(db_session, table, first) == [(1, "a"), (2, "b")]
    assert _rows(db_session, table, appended) == [(1, "a"), (2, "b"), (3, "c")]
    assert _rows(db_session, table, upserted) == [(1, "a"), (2, "B"), (3, "c"), (4, "d")]
    assert _rows(db_session, table, replaced) == [(9, "z")]
    assert _rows(db_session, table) == [(9, "z")]


def test_sql_rows_and_export_agree(
    db_session: Session, project: Project, storage_engine: str, tmp_path: Path
) -> None:
    table = _ingest(db_session, project, _frame((1, "a"), (2, "b"), (3, "c")))

    result = query_datatable(db_session, table, "SELECT id, label FROM dt WHERE id > 1 ORDER BY id")
    rows = read_rows(db_session, table)
    dest = tmp_path / "export.parquet"
    write_datatable_parquet(db_session, table, dest)

    assert [(r["id"], r["label"]) for r in result.rows] == [(2, "b"), (3, "c")]
    assert sorted((r["id"], r["label"]) for r in rows.rows) == [(1, "a"), (2, "b"), (3, "c")]
    exported = pd.read_parquet(dest)[COLUMNS].sort_values("id")
    assert [tuple(r) for r in exported.itertuples(index=False)] == [(1, "a"), (2, "b"), (3, "c")]


def test_a_rolled_back_commit_leaves_nothing_for_the_next_one(
    db_session: Session, project: Project, storage_engine: str
) -> None:
    table = _ingest(db_session, project, _frame((1, "a")))

    savepoint = db_session.begin_nested()
    _append(db_session, table, _frame((2, "discarded")), "discarded")
    savepoint.rollback()
    _append(db_session, table, _frame((3, "kept")), "kept")
    db_session.commit()
    db_session.refresh(table)

    assert _rows(db_session, table) == [(1, "a"), (3, "kept")]


def test_reingesting_keeps_the_engine_the_table_was_created_with(
    db_session: Session, project: Project, storage_engine: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = _ingest(db_session, project, _frame((1, "a")))
    _new_tables_use(monkeypatch, _other(storage_engine))

    again = _ingest(db_session, project, _frame((2, "b")), target_datatable_id=table.id)

    assert again.id == table.id
    assert again.storage_format == storage_engine
    assert _rows(db_session, again) == [(2, "b")]


def test_a_branch_copy_keeps_main_s_engine_and_merges_back_into_it(
    owner_engine, access_fixture, storage_engine: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    f = access_fixture
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants(id,name,slug,display_name,status,settings_json,created_at,"
                "updated_at) VALUES(:id,:slug,:slug,:slug,'active','{}'::jsonb,now(),now()) "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": f.tenant, "slug": f"parity-{f.tenant}"},
        )
    # Allocation ownership commits independently before I/O, so this workflow
    # uses durable project/actor rows instead of an outer savepoint fixture.
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        project = session.get(Project, f.project)
        main = _ingest(session, project, _frame((1, "a")))
        main_id = main.id
        _new_tables_use(monkeypatch, _other(storage_engine))
        branch = new_branch(session, project)
        with selected_branch_scope(branch.id):
            _append(session, main, _frame((2, "branch")), "branch-append")
            session.commit()
        commit_everything(session, branch)
        working = session.exec(
            select(DataTable)
            .where(DataTable.project_branch_id == branch.id)
            .execution_options(include_all_project_branches=True)
        ).one()
        working_engine = working.storage_format
        merge(session, branch)
        main = session.get(DataTable, main_id)
        assert working_engine == storage_engine
        assert main.storage_format == storage_engine
        assert _rows(session, main) == [(1, "a"), (2, "branch")]


def test_deleting_a_table_releases_its_unreferenced_storage_after_commit(
    db_session: Session,
    owner_engine,
    project: Project,
    storage_engine: str,
    warehouse: Path,
    monkeypatch,
) -> None:
    table = _ingest(db_session, project, _frame((1, "a"), (2, "b")))
    _append(db_session, table, _frame((3, "c")), "append")
    db_session.commit()
    namespace, name = table_identifier(project.id, table.id, tenant_id=table.tenant_id)
    table_dir = warehouse / "iceberg" / namespace / name
    assert table_dir.exists() == (storage_engine == STORAGE_FORMAT_ICEBERG)

    table_id = table.id
    remove_table_history(owner_engine, table_id, harness_session=db_session)
    db_session.delete(table)
    db_session.commit()
    purged = drain_table_cleanup(
        owner_engine, project.id, table_id, monkeypatch, harness_session=db_session
    )["deleted"]

    if storage_engine == STORAGE_FORMAT_ICEBERG:
        assert catalog_pointer(namespace, name).location is None
        assert not table_dir.exists()
    else:
        assert purged > 0


def test_a_delete_never_follows_a_table_location_outside_its_own_directory(
    db_session: Session, project: Project, warehouse: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _new_tables_use(monkeypatch, STORAGE_FORMAT_ICEBERG)
    neighbour = _ingest(db_session, project, _frame((1, "a")))
    stray = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="stray",
        pg_table_name=f"data_{uuid.uuid4().hex[:12]}",
        columns=SCHEMA,
        storage_format=STORAGE_FORMAT_ICEBERG,
    )
    namespace, name = table_identifier(project.id, neighbour.id, tenant_id=project.tenant_id)
    neighbour_dir = warehouse / "iceberg" / namespace / name
    stray_identifier = table_identifier(project.id, stray.id, tenant_id=project.tenant_id)
    catalog = iceberg_pkg.get_catalog()
    catalog.create_table(
        stray_identifier,
        schema=catalog.load_table((namespace, name)).schema(),
        location=neighbour_dir.as_uri(),
    )

    deleted = drop_datatable_table(stray)

    assert deleted == 0
    assert catalog_pointer(*stray_identifier).location is None
    assert _rows(db_session, neighbour) == [(1, "a")]


def test_a_tenant_cannot_see_another_tenant_s_iceberg_catalog_rows(
    db_session: Session, project: Project, warehouse: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _new_tables_use(monkeypatch, STORAGE_FORMAT_ICEBERG)
    table = _ingest(db_session, project, _frame((1, "a")))
    other = Tenant(id=uuid.uuid4(), name="Other", slug=f"other-{uuid.uuid4().hex[:8]}")
    db_session.add(other)
    db_session.commit()
    identifier = table_identifier(project.id, table.id, tenant_id=table.tenant_id)

    with tenant_scope(project.tenant_id):
        own = catalog_pointer(*identifier)
    with tenant_scope(other.id):
        foreign = catalog_pointer(*identifier)
    with tenant_scope(None):
        system = catalog_pointer(*identifier)

    assert own.location is not None
    assert foreign.location is None
    assert system.location == own.location
