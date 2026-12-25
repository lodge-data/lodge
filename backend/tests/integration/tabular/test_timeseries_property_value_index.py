"""The online categorical index preserves exact row-secured results."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.migrations.concurrent_indexes import ensure_index_concurrently
from backend.tests.integration.tabular import test_filtered_timeseries_candidates as filtered
from backend.tests.integration.tabular import test_indexed_timeseries_candidates as existing
from backend.tests.support.data_access import access_fixture as access_fixture


def test_composite_index_is_valid_and_keeps_visible_matches(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source, _ = existing._prepare(session, project, monkeypatch)
        filtered._many_sources(session, source)
        index = session.execute(
            text("""
            SELECT i.indisvalid, pg_get_indexdef(i.indexrelid)
            FROM pg_index i
            WHERE i.indexrelid = 'ix_entity_timeseries_cache_property_value_gin'::regclass
        """)
        ).one()
    assert index.indisvalid
    assert "USING gin (property_name, value_string)" in index.pg_get_indexdef
    assert "WHERE (value_string IS NOT NULL)" in index.pg_get_indexdef
    query = text("""
        SELECT cache.source_ref_id
        FROM entity_timeseries_cache cache
        JOIN entity_timeseries_source_refs source ON source.id = cache.source_ref_id
        WHERE source.project_id = :project AND cache.property_name = 'score'
          AND cache.value_string IS NOT NULL AND cache.value_string && ARRAY['selected']::text[]
    """)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        session.execute(text("SET LOCAL enable_seqscan = off"))
        indexed = set(session.execute(query, {"project": project.id}).scalars())
        session.execute(text("SET LOCAL enable_seqscan = on"))
        session.execute(text("SET LOCAL enable_indexscan = off"))
        session.execute(text("SET LOCAL enable_bitmapscan = off"))
        scanned = set(session.execute(query, {"project": project.id}).scalars())
    assert indexed == scanned
    assert len(indexed) == 301


def test_interrupted_concurrent_index_can_be_rebuilt(owner_engine):
    suffix = uuid4().hex[:12]
    table = f"categorical_index_retry_{suffix}"
    index = f"ix_categorical_retry_{suffix}"
    try:
        with owner_engine.begin() as connection:
            connection.execute(text(f'CREATE TABLE "{table}" (value integer NOT NULL)'))
            connection.execute(text(f'INSERT INTO "{table}" VALUES (1), (1)'))
        with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(f'CREATE UNIQUE INDEX CONCURRENTLY "{index}" ON "{table}" (value)')
                )
        with owner_engine.begin() as connection:
            assert not connection.scalar(
                text("SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:index)"),
                {"index": index},
            )
            connection.execute(
                text(f'DELETE FROM "{table}" WHERE ctid IN (SELECT ctid FROM "{table}" LIMIT 1)')
            )
        with owner_engine.connect() as connection:
            context = MigrationContext.configure(connection)
            with context.begin_transaction():
                ensure_index_concurrently(
                    Operations(context),
                    index_name=index,
                    table_name=table,
                    columns=["value"],
                    expected_fragments=("unique index", "value"),
                    unique=True,
                )
            assert connection.scalar(
                text("SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:index)"),
                {"index": index},
            )
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
