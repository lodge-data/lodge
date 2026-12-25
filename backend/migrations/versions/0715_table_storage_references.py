"""Retained references and deletion tombstones for shared table storage.

The tables and functions are new, so they install in the migration's
transaction. Everything that touches existing tables does not: capture
triggers are installed in short lock-retried steps, and the backfill then runs
in small batches that each commit on their own. A single transaction holding
the triggers' locks through a row-by-row backfill would have
stalled every write to these tables until the statement timeout.

Once a trigger is installed it captures every later write itself. Each backfill
batch reads its rows FOR SHARE, so a concurrent update of the same row waits
for the batch to commit and its trigger then captures the newer version.
``table_storage_capture`` replaces a source's references outright, so
capturing a row twice is harmless and a failed deploy can rerun the backfill.
"""

from __future__ import annotations

import time
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import OperationalError

from backend.migrations.lock_retry import (
    LOCK_RETRY_ATTEMPTS,
    LOCK_RETRY_PAUSE_SECONDS,
    execute_with_lock_retries,
)

revision = "0715"
down_revision = "0714"
branch_labels = None
depends_on = None

BATCH = 500
# Backfills larger than this many (transaction x live file) pairs are not run
# here: production's ~156M would take many hours. Its references stay
# incomplete, and storage deletion refuses, until the range-based reference
# model replaces this materialization with an O(files) backfill.
INLINE_BACKFILL_LIMIT = 2_000_000
# Whether every existing row has been captured. Storage deletion reads it.
_STATE = "lodge_private.table_storage_backfill_state"
# Batches committed so far, by relation, so a rerun resumes instead of
# recapturing every row. Dropped once the backfill completes.
_PROGRESS = "lodge_private.migration_0715_backfill_progress"

_SOURCES = (
    "data_tables",
    "data_table_transactions",
    "data_table_files",
    "asset_versions",
    "workspace_snapshots",
    "datatable_schema_snapshots",
    "ontology_operation_input_snapshots",
    "asset_materializations",
)
# Rows of these relations belong to the project of their parent table.
_BY_TABLE = ("data_table_transactions", "data_table_files")

_BLOB_COLUMN = (
    "(a.attname='blob_key' OR a.attname LIKE '%\\_blob_key' ESCAPE '\\' "
    "OR a.attname LIKE '%\\_object_key' ESCAPE '\\' OR a.attname LIKE '%\\_parquet_key' ESCAPE "
    "'\\')"
)


def _trigger(table: str, function: str) -> str:
    return (
        f"CREATE OR REPLACE TRIGGER lodge_table_storage_reference AFTER INSERT OR UPDATE OR DELETE "
        f"ON public.{table} FOR EACH ROW EXECUTE FUNCTION lodge_private.{function}()"
    )


def _blob_relations(connection: sa.Connection) -> list[tuple[int, str, list[str]]]:
    """Every other uuid-keyed project table that stores a blob or object key."""
    relations = connection.execute(
        sa.text(
            "SELECT c.oid, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname<>ALL(:sources) "
            "AND EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attname='id' "
            "AND a.atttypid='uuid'::regtype) "
            "AND EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid "
            "AND a.attname='project_id' AND a.atttypid='uuid'::regtype) "
            "AND EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid "
            "AND a.attname='tenant_id' AND a.atttypid='uuid'::regtype) "
            f"AND EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid AND NOT "
            f"a.attisdropped "
            f"AND {_BLOB_COLUMN}) ORDER BY c.relname"
        ),
        {"sources": list(_SOURCES)},
    ).all()
    found = []
    for oid, name in relations:
        columns = list(
            connection.scalars(
                sa.text(
                    "SELECT a.attname FROM pg_attribute a WHERE a.attrelid=:oid "
                    f"AND NOT a.attisdropped AND {_BLOB_COLUMN} ORDER BY a.attnum"
                ),
                {"oid": oid},
            )
        )
        found.append((oid, name, columns))
    return found


def _blob_function(oid: int, columns: list[str]) -> tuple[str, str]:
    name = f"table_blob_reference_{oid}"
    new_values = ",".join(f'NEW."{c}"' for c in columns)
    old_values = ",".join(f'OLD."{c}"' for c in columns)
    body = f"""
            BEGIN
                IF TG_OP='DELETE' THEN
                    PERFORM lodge_private.table_storage_capture(
                        OLD.project_id,OLD.tenant_id,TG_TABLE_NAME,OLD.id,'{{}}'::jsonb);
                    RETURN OLD;
                END IF;
                IF TG_OP='UPDATE'
                    AND (NEW.project_id,NEW.tenant_id,jsonb_build_array({new_values}))
                    IS NOT DISTINCT FROM
                    (OLD.project_id,OLD.tenant_id,jsonb_build_array({old_values}))
                THEN RETURN NEW; END IF;
                PERFORM lodge_private.table_storage_capture(
                    NEW.project_id,NEW.tenant_id,TG_TABLE_NAME,NEW.id,
                    jsonb_build_object('parquet_object_key',jsonb_build_array({new_values})));
                RETURN NEW;
            END
        """
    sql = (
        f"CREATE OR REPLACE FUNCTION lodge_private.{name}() RETURNS trigger LANGUAGE plpgsql "
        f"SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $body${body}$body$; "
        f"REVOKE ALL ON FUNCTION lodge_private.{name}() FROM PUBLIC"
    )
    return name, sql


def _batch(connection: sa.Connection, statement: sa.TextClause, params: dict) -> str | None:
    """Run one committed batch, waiting out row locks held by concurrent writers."""
    for attempt in range(1, LOCK_RETRY_ATTEMPTS + 1):
        try:
            return connection.execute(statement, params).one()[1]
        except OperationalError as exc:
            if getattr(exc.orig, "pgcode", None) != "55P03" or attempt == LOCK_RETRY_ATTEMPTS:
                raise
            time.sleep(LOCK_RETRY_PAUSE_SECONDS)
    raise AssertionError("unreachable")


def _resume(connection: sa.Connection, key: str) -> str | None:
    return connection.scalar(
        sa.text(f"SELECT after_id FROM {_PROGRESS} WHERE relation=:k"), {"k": key}
    )


def _record(key: str) -> str:
    return (
        f", progress AS (INSERT INTO {_PROGRESS}(relation, after_id) "
        f"SELECT CAST('{key}' AS text), max(id::text) FROM batch HAVING count(*) > 0 "
        "ON CONFLICT (relation) DO UPDATE SET after_id = EXCLUDED.after_id RETURNING 1) "
    )


def _backfill(connection: sa.Connection, relation: str, payload: str, source: str) -> None:
    """Capture every existing row of one relation in committed batches."""
    join = "JOIN public.data_tables t ON t.id=x.datatable_id " if relation in _BY_TABLE else ""
    statement = sa.text(
        "WITH batch AS MATERIALIZED ("
        f"SELECT x.id, {source}, {payload} AS payload FROM public.{relation} x "
        f"{join}"
        "WHERE CAST(:after AS uuid) IS NULL OR x.id > CAST(:after AS uuid) "
        f"ORDER BY x.id LIMIT {BATCH} FOR SHARE OF x), "
        "captured AS (SELECT lodge_private.table_storage_capture("
        "project_id, tenant_id, CAST(:relation AS text), id, payload) FROM batch)"
        f"{_record(relation)}"
        "SELECT (SELECT count(*) FROM captured) + (SELECT count(*) FROM progress), "
        "(SELECT max(id::text) FROM batch)"
    )
    after = _resume(connection, relation)
    while True:
        after_next = _batch(connection, statement, {"after": after, "relation": relation})
        if after_next is None:
            return
        after = after_next


def upgrade() -> None:
    bind = op.get_bind()
    # The definitions are one atomic statement. A deploy that failed later in
    # this migration already committed them, because the lock-retried steps
    # below commit the migration's transaction; the rest is rerun-safe.
    if bind.scalar(sa.text("SELECT to_regclass('lodge_private.table_storage_objects')")) is None:
        source = Path(__file__).parents[1] / "sql" / "0715_table_storage_references.sql"
        op.execute(source.read_text())
    blob_relations = _blob_relations(bind)
    functions = []
    for oid, _name, columns in blob_relations:
        function, sql = _blob_function(oid, columns)
        op.execute(sql)
        functions.append(function)
    execute_with_lock_retries(
        op,
        [_trigger("asset_edges", "table_storage_lineage_changed")]
        + [_trigger(relation, "table_storage_source_changed") for relation in _SOURCES]
        + [
            _trigger(name, function)
            for (_oid, name, _columns), function in zip(blob_relations, functions, strict=True)
        ],
    )
    with op.get_context().autocommit_block():
        connection = op.get_bind()
        connection.execute(
            sa.text(
                f"CREATE TABLE IF NOT EXISTS {_STATE} (singleton boolean PRIMARY KEY DEFAULT true "
                "CHECK (singleton), complete boolean NOT NULL, estimated_pairs bigint NOT NULL, "
                "updated_at timestamptz NOT NULL DEFAULT now())"
            )
        )
        connection.execute(sa.text(f"REVOKE ALL ON {_STATE} FROM PUBLIC"))
        pairs = connection.scalar(
            sa.text(
                "SELECT coalesce(sum(tx * files), 0) FROM ("
                "SELECT count(*) AS tx, (SELECT count(*) FROM public.data_table_files f "
                "WHERE f.datatable_id = x.datatable_id) AS files "
                "FROM public.data_table_transactions x GROUP BY x.datatable_id) per_table"
            )
        )
        if pairs > INLINE_BACKFILL_LIMIT:
            connection.execute(
                sa.text(
                    f"INSERT INTO {_STATE}(complete, estimated_pairs) VALUES (false, :pairs) "
                    "ON CONFLICT (singleton) DO UPDATE SET complete=false, "
                    "estimated_pairs=EXCLUDED.estimated_pairs, updated_at=now()"
                ),
                {"pairs": pairs},
            )
            return
        connection.execute(
            sa.text(
                f"CREATE TABLE IF NOT EXISTS {_PROGRESS} "
                "(relation text PRIMARY KEY, after_id text NOT NULL)"
            )
        )
        # Canonical references come before retained snapshots resolve transaction ids.
        for relation in _SOURCES:
            if relation in _BY_TABLE:
                _backfill(connection, relation, "to_jsonb(x)", "t.project_id, t.tenant_id")
            else:
                _backfill(connection, relation, "to_jsonb(x)", "x.project_id, x.tenant_id")
        _backfill_lineage_groups(connection)
        for _oid, name, columns in blob_relations:
            keys = ",".join(f'x."{c}"' for c in columns)
            _backfill(
                connection,
                name,
                f"jsonb_build_object('parquet_object_key', jsonb_build_array({keys}))",
                "x.project_id, x.tenant_id",
            )
        connection.execute(sa.text(f"DROP TABLE {_PROGRESS}"))
        connection.execute(
            sa.text(
                f"INSERT INTO {_STATE}(complete, estimated_pairs) VALUES (true, :pairs) "
                "ON CONFLICT (singleton) DO UPDATE SET complete=true, "
                "estimated_pairs=EXCLUDED.estimated_pairs, updated_at=now()"
            ),
            {"pairs": pairs},
        )


def _backfill_lineage_groups(connection: sa.Connection) -> None:
    statement = sa.text(
        "WITH batch AS MATERIALIZED ("
        "SELECT DISTINCT producer_table_id AS id FROM lodge_private.table_storage_objects "
        "WHERE CAST(:after AS uuid) IS NULL OR producer_table_id > CAST(:after AS uuid) "
        f"ORDER BY producer_table_id LIMIT {BATCH}), "
        "pairs AS (SELECT DISTINCT o.producer_table_id, o.tenant_id "
        "FROM lodge_private.table_storage_objects o JOIN batch ON batch.id = o.producer_table_id), "
        "grouped AS (SELECT lodge_private.table_storage_lineage_group("
        "producer_table_id, tenant_id) FROM pairs)"
        f"{_record('lineage_groups')}"
        "SELECT (SELECT count(*) FROM grouped) + (SELECT count(*) FROM progress), "
        "(SELECT max(id::text) FROM batch)"
    )
    after = _resume(connection, "lineage_groups")
    while True:
        after_next = _batch(connection, statement, {"after": after})
        if after_next is None:
            return
        after = after_next


def downgrade() -> None:
    raise RuntimeError("Table storage references and deletion tombstones must be retained")
