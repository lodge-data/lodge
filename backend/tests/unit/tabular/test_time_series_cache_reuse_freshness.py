"""Reuse is tied to an exact reference revision and immutable input."""

import pytest
from sqlalchemy import MetaData, Table, create_engine, select, text, true

from backend.modules.ontology.timeseries.cache_freshness import (
    cache_freshness_clause,
    cache_freshness_sql,
)


@pytest.fixture
def database():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(
            text("""
            CREATE TABLE source (
              id TEXT PRIMARY KEY, definition_fingerprint TEXT,
              updated_at TEXT, identity_filter_key TEXT
            )
        """)
        )
        connection.execute(
            text("""
            CREATE TABLE cache (
              definition_fingerprint TEXT, source_transaction_id TEXT, updated_at TEXT
            )
        """)
        )
        connection.execute(
            text("""
            CREATE TABLE entity_timeseries_cache_reuse (
              source_ref_id TEXT, cache_fingerprint TEXT, definition_fingerprint TEXT,
              source_transaction_id TEXT, source_updated_at TEXT,
              identity_filter_key TEXT, verified_at TEXT, cache_updated_at TEXT
            )
        """)
        )
        connection.execute(text("INSERT INTO source VALUES ('ref', 'new', '2026-01-02', 'key')"))
        connection.execute(text("INSERT INTO cache VALUES ('old', 'transaction', '2026-01-01')"))
        connection.execute(
            text("""
            INSERT INTO entity_timeseries_cache_reuse
            VALUES ('ref', 'old', 'new', 'transaction',
                    '2026-01-02', 'key', '2026-01-03', '2026-01-01')
        """)
        )
        yield connection
    engine.dispose()


def accepted(connection, renderer):
    if renderer == "sql":
        return connection.execute(
            text(f"SELECT {cache_freshness_sql('cache', 'source')} FROM cache, source")
        ).scalar_one()
    metadata = MetaData()
    cache = Table("cache", metadata, autoload_with=connection)
    source = Table("source", metadata, autoload_with=connection)
    return connection.execute(
        select(cache_freshness_clause(cache.c, source.c)).select_from(cache.join(source, true()))
    ).scalar_one()


@pytest.mark.parametrize("renderer", ["sql", "orm"])
def test_verified_transition_accepts_existing_values(database, renderer):
    assert accepted(database, renderer)


@pytest.mark.parametrize("renderer", ["sql", "orm"])
@pytest.mark.parametrize(
    "mutation",
    [
        "DELETE FROM entity_timeseries_cache_reuse",
        "UPDATE source SET id='another-reference'",
        "UPDATE source SET definition_fingerprint='another-definition'",
        "UPDATE source SET updated_at='2026-01-04'",
        "UPDATE source SET identity_filter_key='another-identity'",
        "UPDATE cache SET source_transaction_id='another-transaction'",
        "UPDATE cache SET definition_fingerprint='unverified-definition'",
        "UPDATE cache SET updated_at='2026-01-04'",
        "UPDATE cache SET updated_at='2025-12-31'",
    ],
)
def test_later_or_unverified_changes_invalidate_reuse(database, renderer, mutation):
    database.execute(text(mutation))
    assert not accepted(database, renderer)


@pytest.mark.parametrize("renderer", ["sql", "orm"])
def test_ordinary_fresh_cache_needs_no_reuse_record(database, renderer):
    database.execute(text("DELETE FROM entity_timeseries_cache_reuse"))
    database.execute(text("UPDATE cache SET definition_fingerprint='new',updated_at='2026-01-02'"))
    assert accepted(database, renderer)


def test_sql_aliases_cannot_inject_expressions():
    with pytest.raises(ValueError):
        cache_freshness_sql("cache; SELECT 1", "source")
