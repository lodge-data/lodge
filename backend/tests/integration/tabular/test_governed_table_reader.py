"""Viewer reads of data table rows apply the viewer's tuples and clearances."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

import backend.core.tables.iceberg as iceberg_pkg
from backend.config import Settings, settings
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.duckdb import (
    open_duckdb_session,
    query_datatable,
    query_multi_table,
    read_datatable_arrow,
)
from backend.core.tables.iceberg import get_catalog
from backend.core.tables.ingestion.core import build_schema_snapshot
from backend.core.tables.storage.tiered_read import open_row_stream, read_rows
from backend.core.tables.transactions import commit_append, commit_snapshot
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    STORAGE_FORMAT_NATIVE,
    DataTable,
)
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration
TUPLE = "__lodge_access_tuple"


@pytest.fixture(autouse=True)
def native_storage(monkeypatch: pytest.MonkeyPatch, engine) -> None:
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")
    # Admission and capacity checks open their own sessions on the control pool.
    monkeypatch.setattr(
        "backend.modules.metering.operation.get_control_session", lambda: Session(engine)
    )
    monkeypatch.setattr(
        "backend.modules.object_storage.capacity.get_control_session", lambda: Session(engine)
    )


_CATALOG_SCHEMA = "governed_reader_test"
_COLUMNS = [
    {"name": "id", "type": "BIGINT"},
    {"name": "score", "type": "BIGINT"},
    {"name": "name", "type": "TEXT"},
]


@pytest.fixture
def iceberg_catalog(database_url: str, tmp_path, monkeypatch, engine):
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
    sync = create_engine(database_url.replace("+asyncpg", ""))
    try:
        with sync.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{_CATALOG_SCHEMA}" CASCADE'))
    finally:
        sync.dispose()


class World:
    """A table of ten rows: even ids are athlete one's, odd are two's, id 9 is open."""

    def __init__(self, owner_engine, engine, f: AccessFixture, storage_format: str) -> None:
        self.owner_engine, self.engine, self.f = owner_engine, engine, f
        self.grant_source = uuid.uuid4()
        self.storage_format = storage_format
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, display_name, status, settings_json, "
                    "created_at, updated_at) VALUES (:id, :slug, :slug, :slug, 'active', "
                    "'{}'::jsonb, now(), now()) ON CONFLICT DO NOTHING"
                ),
                {"id": f.tenant, "slug": f"access-{f.tenant}"},
            )
        with Session(owner_engine) as session:
            self.first = intern_requirements(
                session,
                f.project,
                AccessRequirements(
                    frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})
                ),
            )
            self.second = intern_requirements(
                session,
                f.project,
                AccessRequirements(
                    frozenset({ScopeRequirement(f.dimension, frozenset({f.second}))})
                ),
            )
            session.commit()
        self.tuples = [
            None if i == 9 else str(self.first if i % 2 == 0 else self.second) for i in range(10)
        ]
        frame = pd.DataFrame(
            {
                "id": list(range(10)),
                "score": [i * 10 for i in range(10)],
                "name": list("abcdefghij"),
            }
        )
        with Session(owner_engine) as session:
            dt = DataTable(
                tenant_id=f.tenant,
                project_id=f.project,
                display_name="games",
                pg_table_name=f"data_{f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
                columns=_COLUMNS,
                row_count=0,
                storage_format=storage_format,
            )
            session.add(dt)
            session.commit()
            self.table_id = dt.id
            commit_snapshot(
                session,
                datatable_id=dt.id,
                df=frame.assign(**{TUPLE: self.tuples}),
                schema_snapshot=build_schema_snapshot(frame),
                idempotency_key="stamped",
            )
            session.commit()

    def grant(self, *keys: uuid.UUID) -> None:
        with Session(self.owner_engine) as session:
            replace_principal_grants(
                session,
                self.f.project,
                self.f.principal,
                source_kind="direct",
                source_id=self.grant_source,
                key_ids=list(keys),
            )
            session.commit()

    def as_viewer(self):
        class _Scope:
            def __enter__(inner):
                inner.stack = [tenant_scope(self.f.tenant), principal_scope(self.f.principal)]
                for scope in inner.stack:
                    scope.__enter__()
                inner.session = Session(self.engine)
                inner.table = inner.session.get(DataTable, self.table_id)
                return inner

            def __exit__(inner, *exc):
                inner.session.close()
                for scope in reversed(inner.stack):
                    scope.__exit__(*exc)

        return _Scope()


@pytest.fixture(params=[STORAGE_FORMAT_NATIVE, STORAGE_FORMAT_ICEBERG])
def world(request, monkeypatch, engine, owner_engine, access_fixture: AccessFixture) -> World:
    if request.param == STORAGE_FORMAT_ICEBERG:
        request.getfixturevalue("iceberg_catalog")
        monkeypatch.setattr(settings, "iceberg_enabled", True)
    # Every runtime process registers a control pool for short side transactions.
    from backend.core.db import session as session_module

    monkeypatch.setattr(session_module, "_control_session_factory", lambda: Session(engine))
    return World(owner_engine, engine, access_fixture, request.param)


def _ids(table) -> list[int]:
    return table.column("id").to_pylist()


def test_viewer_arrow_read_returns_open_and_granted_rows_only(world: World) -> None:
    with world.as_viewer() as v:
        assert _ids(read_datatable_arrow(v.session, v.table)) == [9]
    world.grant(world.f.first)
    with world.as_viewer() as v:
        table = read_datatable_arrow(v.session, v.table)
        assert _ids(table) == [0, 2, 4, 6, 8, 9]
        assert TUPLE not in table.column_names


def test_offset_and_cap_count_visible_rows(world: World) -> None:
    world.grant(world.f.first)
    with world.as_viewer() as v:
        page = read_datatable_arrow(v.session, v.table, row_offset=2, row_cap=3)
        assert _ids(page) == [4, 6, 8]


def test_sql_cannot_reach_hidden_rows(world: World) -> None:
    world.grant(world.f.second)
    with world.as_viewer() as v:
        result = query_datatable(
            v.session, v.table, "SELECT count(*) AS n, sum(score) AS s FROM dt"
        )
        assert result.rows == [{"n": 5, "s": 10 + 30 + 50 + 70 + 90}]
        multi = query_multi_table(
            v.session, f'SELECT id FROM "{v.table.pg_table_name}" ORDER BY id', [v.table]
        )
        assert [row["id"] for row in multi.rows] == [1, 3, 5, 7, 9]
        with pytest.raises(Exception):
            query_datatable(v.session, v.table, f'SELECT "{TUPLE}" FROM dt')


def test_streams_and_tiered_reads_agree_with_the_arrow_read(world: World) -> None:
    world.grant(world.f.first)
    with world.as_viewer() as v:
        rows = read_rows(v.session, v.table).rows
        assert [r["id"] for r in rows] == [0, 2, 4, 6, 8, 9]
        with open_row_stream(v.session, v.table, limit=2, offset=1) as stream:
            assert [r["id"] for batch in stream.iter_batches() for r in batch] == [2, 4]
            assert stream.row_count == 2
        with open_row_stream(v.session, v.table) as stream:
            assert stream.row_count == 6
            assert [t[0] for b in stream.iter_columns(["id"]) for t in b] == [0, 2, 4, 6, 8, 9]
            assert [r["id"] for r in stream.take_rows([0, 5])] == [0, 9]


def test_revoking_a_grant_removes_rows_on_the_next_read(world: World) -> None:
    world.grant(world.f.first, world.f.second)
    with world.as_viewer() as v:
        assert len(_ids(read_datatable_arrow(v.session, v.table))) == 10
    world.grant()
    with world.as_viewer() as v:
        assert _ids(read_datatable_arrow(v.session, v.table)) == [9]


def test_code_with_no_principal_cannot_read_even_open_rows(world: World) -> None:
    world.grant(world.f.first, world.f.second)
    with world.as_viewer() as v:
        with principal_scope(None):
            with pytest.raises(PermissionError, match="require an authenticated principal"):
                read_datatable_arrow(v.session, v.table)


def test_missing_file_summary_does_not_expose_counts_or_skip_visible_rows(world: World) -> None:
    if world.storage_format != STORAGE_FORMAT_NATIVE:
        pytest.skip("native file summaries do not control Iceberg scans")
    with world.owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE data_table_files SET metadata_json = '{}'::jsonb WHERE datatable_id = :id"
            ),
            {"id": world.table_id},
        )
    world.grant(world.f.first)
    with world.as_viewer() as v:
        with open_row_stream(v.session, v.table) as stream:
            assert stream.row_count == 6
            assert [row["id"] for batch in stream.iter_batches() for row in batch] == [
                0,
                2,
                4,
                6,
                8,
                9,
            ]
        assert _ids(read_datatable_arrow(v.session, v.table, row_offset=5, row_cap=1)) == [9]


def test_system_scope_reads_every_row_and_keeps_the_tuple_column(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("backend.workers.access_context.system_access_active", lambda: True)
    monkeypatch.setattr("backend.workers.access_context.require_system_access", lambda: None)
    with Session(world.owner_engine) as session:
        table = session.get(DataTable, world.table_id)
        full = read_datatable_arrow(session, table)
        assert _ids(full) == list(range(10))
        assert TUPLE in full.column_names


def test_a_viewer_who_cannot_see_everything_cannot_archive(world: World) -> None:
    from backend.core.tables.storage.archive import DataTableArchiveError, archive_to_parquet

    world.grant(world.f.first)
    with world.as_viewer() as v:
        with pytest.raises(DataTableArchiveError, match="all of its rows"):
            archive_to_parquet(v.session, world.table_id)
    world.grant(world.f.first, world.f.second)
    with world.as_viewer() as v:
        archive_to_parquet(v.session, world.table_id)
        v.session.commit()


def test_files_with_nothing_visible_are_never_fetched(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    if world.storage_format == STORAGE_FORMAT_ICEBERG:
        pytest.skip("Iceberg prunes files in its own scan; per-file summaries are native only")
    with Session(world.owner_engine) as session:
        extra = pd.DataFrame({"id": [100, 101], "score": [1, 2], "name": ["x", "y"]})
        commit_append(
            session,
            datatable_id=world.table_id,
            df=extra.assign(**{TUPLE: [str(world.second)] * 2}),
            schema_snapshot=build_schema_snapshot(extra),
            idempotency_key="second-only",
            enqueue_compaction=False,
        )
        session.commit()
    world.grant(world.f.first)
    fetched: list[str] = []
    from backend.core.tables.duckdb import storage

    real = storage._load_arrow_table
    monkeypatch.setattr(
        storage, "_load_arrow_table", lambda key, **kw: fetched.append(key) or real(key, **kw)
    )
    with world.as_viewer() as v:
        assert _ids(read_datatable_arrow(v.session, v.table)) == [0, 2, 4, 6, 8, 9]
        assert len(fetched) == 1


def test_open_duckdb_session_governs_every_registered_table(world: World) -> None:
    world.grant(world.f.first)
    with world.as_viewer() as v:
        with open_duckdb_session(v.session, [v.table]) as duck:
            rows = duck.query(f'SELECT count(*) AS n FROM "{v.table.pg_table_name}"').rows
            assert rows[0]["n"] == 6


def _mark_column(world: World, column: str) -> None:
    with Session(world.owner_engine) as session:
        table = session.get(DataTable, world.table_id)
        table.columns = [
            {**definition, "access_markings": [str(world.f.marking)]}
            if definition["name"] == column
            else definition
            for definition in table.columns
        ]
        session.add(table)
        session.commit()


def test_columns_need_the_viewers_clearance(world: World) -> None:
    _mark_column(world, "score")
    world.grant(world.f.first, world.f.second)
    with world.as_viewer() as v:
        assert "score" not in read_datatable_arrow(v.session, v.table).column_names
        assert "score" not in read_rows(v.session, v.table).columns
        with pytest.raises(Exception):
            query_datatable(v.session, v.table, "SELECT score FROM dt")
        with open_row_stream(v.session, v.table) as stream:
            assert "score" not in stream.columns
            assert all("score" not in row for batch in stream.iter_batches() for row in batch)
    world.grant(world.f.first, world.f.second, world.f.marking)
    with world.as_viewer() as v:
        assert "score" in read_datatable_arrow(v.session, v.table).column_names
        assert (
            query_datatable(v.session, v.table, "SELECT sum(score) AS s FROM dt").rows[0]["s"]
            == 450
        )


def test_clearance_for_one_viewer_is_not_visible_to_another(world: World, engine) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.core.tables.access import current_scope

    _mark_column(world, "score")
    world.grant(world.f.first, world.f.marking)
    other = AccessPrincipal("user", str(uuid.uuid4()))
    with tenant_scope(world.f.tenant), principal_scope(other), Session(engine) as session:
        scope = current_scope(session)
        assert scope.visible_tuples == frozenset()
        assert scope.cleared_markings == frozenset()


def test_archive_keeps_every_row_and_tuple_and_serves_the_same_rules(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.tables.storage.archive import archive_to_parquet

    with monkeypatch.context() as system:
        system.setattr("backend.workers.access_context.system_access_active", lambda: True)
        system.setattr("backend.workers.access_context.require_system_access", lambda: None)
        with Session(world.owner_engine) as session:
            archive_to_parquet(session, world.table_id)
            table = session.get(DataTable, world.table_id)
            table.live_transaction_id = None
            session.add(table)
            session.commit()
    world.grant(world.f.first)
    with world.as_viewer() as v:
        result = read_rows(v.session, v.table)
        assert result.source == "archive"
        assert [row["id"] for row in result.rows] == [0, 2, 4, 6, 8, 9]
        with open_row_stream(v.session, v.table, offset=1, limit=2) as stream:
            assert stream.source == "archive"
            assert [r["id"] for batch in stream.iter_batches() for r in batch] == [2, 4]
            assert stream.row_count == 2
