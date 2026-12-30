"""The Postgres reader against a real server: which tables it lists, and that no row is lost."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg2
import pytest
from psycopg2 import sql
from sqlalchemy.engine import make_url

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.postgres import PostgresSource, table_stream
from backend.core.connectors.sources.postgres.listing import list_tables

pytestmark = pytest.mark.integration


@pytest.fixture
def customer_database(database_url: str) -> Iterator[tuple[dict, str, str]]:
    """Its own schema and a user who may only read it, as a customer would set up."""

    url = make_url(database_url)
    schema = f"shop_{uuid.uuid4().hex[:8]}"
    connection = psycopg2.connect(
        host=url.host,
        port=url.port or 5432,
        dbname=url.database,
        user=url.username,
        password=url.password,
    )
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        cursor.execute(f"SET search_path TO {schema}")
        cursor.execute(
            """
            CREATE TABLE stores (store_number integer PRIMARY KEY, city text);
            CREATE TABLE orders (id uuid PRIMARY KEY, updated_at timestamptz);
            CREATE TABLE notes (body text);
            CREATE TABLE hidden (id integer PRIMARY KEY);
            CREATE VIEW open_orders AS SELECT * FROM orders;
            """
        )
        cursor.execute(f"CREATE ROLE {schema} LOGIN PASSWORD 'reader-pw'")
        cursor.execute(f"GRANT USAGE ON SCHEMA {schema} TO {schema}")
        cursor.execute(
            f"GRANT SELECT ON {schema}.stores, {schema}.orders, {schema}.notes, "
            f"{schema}.open_orders TO {schema}"
        )
        cursor.execute("INSERT INTO stores SELECT n, 'City' FROM generate_series(1, 3) n")
        cursor.execute("ANALYZE stores")
    config = {
        "host": url.host,
        "port": url.port or 5432,
        "database": url.database,
        "username": schema,
        "schema": schema,
    }
    try:
        yield config, "reader-pw", schema
    finally:
        with connection.cursor() as cursor:
            cursor.execute(f"DROP SCHEMA {schema} CASCADE")
            cursor.execute(f"DROP OWNED BY {schema}")
            cursor.execute(f"DROP ROLE {schema}")
        connection.close()


def test_lists_what_the_sign_in_can_read_and_what_can_sync(customer_database) -> None:
    config, password, schema = customer_database

    tables, more = list_tables(config, password)

    mine = {table.name: table for table in tables if table.schema == schema}
    assert more is False
    assert set(mine) == {"stores", "orders", "notes", "open_orders"}
    assert mine["stores"].rows == 3
    assert mine["stores"].columns == ["store_number", "city"]
    assert mine["orders"].rows is None  # never analyzed, so no estimate to show
    assert {name: table.can_sync for name, table in mine.items()} == {
        "stores": True,  # a whole-number key under any name
        "orders": True,
        "notes": False,
        "open_orders": True,
    }


@pytest.mark.asyncio
async def test_rows_that_share_a_time_or_have_none_are_all_read(
    customer_database, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, password, schema = customer_database
    monkeypatch.setattr(table_stream, "_BATCH_SIZE", 10)
    url = make_url(database_url)
    with psycopg2.connect(
        host=url.host,
        port=url.port or 5432,
        dbname=url.database,
        user=url.username,
        password=url.password,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO {schema}.orders
                SELECT gen_random_uuid(),
                       CASE WHEN n <= 35 THEN timestamptz '2026-01-01'
                            WHEN n <= 47 THEN timestamptz '2026-01-01' + n * interval '1 day'
                       END
                FROM generate_series(1, 52) n
                """
            )
    connection.close()
    source = PostgresSource(
        {"password": password},
        {**config, "tables": ["orders"], "materialize_tables": True},
    )
    (stream,) = source.streams()
    assert stream.primary_key == "id"
    assert stream.emit_documents is False

    rows = [record.data async for record in stream.read_records(SyncMode.INCREMENTAL)]

    assert len(rows) == 52
    assert len({row["id"] for row in rows}) == 52
