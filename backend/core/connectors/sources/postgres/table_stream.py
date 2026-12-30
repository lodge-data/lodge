"""One Stream per allowlisted table in a PostgresSource.

Stream instances are constructed by `PostgresSource.streams()` at
discovery time — each table's columns, primary key, and cursor
field are determined from `information_schema` up front so the
stream can issue its SELECTs with fully-known query shapes.

Cursor semantics: this stream is `state_mode="internal"`, so the
`StreamReader`'s internal-state branch reads the last
persisted cursor value from `connector_stream_states` and passes
it as `stream_state`. Records are emitted in ascending cursor
order, so `get_updated_state` can compute the new cursor value
from the last record alone.

Cursor field types supported for persistence: int, str, and
datetime (ISO-formatted in `get_updated_state` before going into
the JSONB state column). Other types fall back to `str()` which
works for anything orderable but may not roundtrip cleanly.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

from backend.core.connectors.sources.base import (
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.postgres.errors import PostgresSchemaError
from backend.core.connectors.sources.postgres.skipped import SKIPPED_KIND, SKIPPED_REASON

if TYPE_CHECKING:
    from backend.core.connectors.sources.postgres import PostgresSource

logger = logging.getLogger(__name__)

# Per-batch size for iterative table reads. Large enough to
# amortize the psycopg2 round-trip cost, small enough that a
# memory-constrained worker doesn't blow up on wide tables.
_BATCH_SIZE = 1000


class PostgresTableStream(Stream):
    """Read a single Postgres table in cursor-ordered batches.

    Name / primary_key / cursor_field are instance attributes
    (not class attributes) because they're discovered at runtime
    from the table's schema. Python allows shadowing ClassVars
    with instance values, but mypy needs explicit annotations on
    the subclass so it doesn't infer back to the ABC's typing.
    """

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(
        self,
        source: "PostgresSource",
        table_name: str,
        schema: str,
        columns: list[str],
        primary_key: str | list[str],
        cursor_field: str,
    ) -> None:
        self._source = source
        self._table_name = table_name
        self._schema = schema
        self._columns = columns
        # Shadow the ClassVars declared on Stream with instance values.
        self.name = table_name  # type: ignore[misc]
        self.primary_key = primary_key  # type: ignore[misc]
        self.cursor_field = cursor_field  # type: ignore[misc]
        self.emit_documents = not getattr(source, "_materialize_tables", False)  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        """Stream rows past the stored cursor in ascending order.

        Each batch is fetched in a thread via `asyncio.to_thread`
        so the blocking psycopg2 call doesn't freeze the event
        loop. The in-memory `last_seen_cursor` advances as we go,
        so subsequent batches only ask for rows strictly greater
        than what we've already yielded — even within a single
        `read_records` call the cursor is advancing, not just
        across calls.
        """
        del sync_mode  # Postgres streams always do incremental
        # Narrow from the ABC's Optional[str] to str. PostgresSource
        # guarantees a non-None cursor_field when constructing this
        # stream (it raises PostgresSchemaError otherwise), but
        # mypy doesn't see that invariant.
        cursor_field = self.cursor_field
        if cursor_field is None:
            raise RuntimeError("PostgresTableStream requires a cursor_field")
        last_seen_cursor: Any = (stream_state or {}).get(cursor_field)
        # When the source is configured for DataTable
        # materialization, each yielded row also lands in the
        # source's per-stream accumulator. ``finalize_sync`` drains
        # this and writes a DataTable. Done as a side-effect of
        # iteration so we don't double-fetch the records.
        materialize = getattr(self._source, "_materialize_tables", False)
        if materialize:
            self._source._accumulator.setdefault(self.name, [])
            self._source._stream_meta[self.name] = {
                "primary_key": self.primary_key,
                "cursor_field": cursor_field,
                "schema": self._schema,
                "table": self._table_name,
            }
        while True:
            batch = await self._fetch_batch_or_skip(last_seen_cursor)
            if not batch:
                return
            for row in batch:
                if materialize:
                    self._source._accumulator[self.name].append(row)
                yield StreamRecord(data=row, file_info=None)
            advanced = batch[-1].get(cursor_field)
            if advanced is None:
                # Rows with no cursor value sort last, so nothing follows them.
                return
            last_seen_cursor = advanced

    async def _fetch_batch_or_skip(self, after_cursor: Any) -> list[dict[str, Any]]:
        """The next batch, or none when the table was dropped or revoked mid-sync.

        Discovery already skips a table that is gone, but the table can still
        be dropped, or this user's SELECT revoked, between discovery and the
        read. That table is recorded as skipped so the other tables still sync,
        and the rows read from it before the refusal are kept.
        """
        from psycopg2 import errors as pg_errors

        try:
            return await asyncio.to_thread(self._fetch_batch_sync, after_cursor, _BATCH_SIZE)
        except (pg_errors.InsufficientPrivilege, pg_errors.UndefinedTable):
            skipped = self._source.skipped_items
            skipped.add(SKIPPED_KIND, self._table_name, SKIPPED_REASON)
            skipped.fail_if_all_skipped(self._source._tables, PostgresSchemaError)
            return []

    def _fetch_batch_sync(self, after_cursor: Any, limit: int) -> list[dict[str, Any]]:
        """Synchronous batched SELECT, called from `asyncio.to_thread`.

        A batch never ends between rows that share a cursor value: the next batch
        asks for rows after that value, so the rest of them would be lost. Rows with
        no cursor value come last, once every other row has been read.
        """
        from psycopg2 import sql as psql

        cursor_field = self.cursor_field
        if cursor_field is None:
            raise RuntimeError("PostgresTableStream requires a cursor_field")

        conn = self._source._connect()
        try:
            with conn.cursor() as cur:
                # Build the parameterized query with proper identifier
                # quoting. Table + column names go through
                # psycopg2.sql.Identifier so they can never be
                # string-interpolated into the SQL directly.
                query = psql.SQL("SELECT {cols} FROM {schema}.{table}").format(
                    cols=psql.SQL(", ").join(psql.Identifier(c) for c in self._columns),
                    schema=psql.Identifier(self._schema),
                    table=psql.Identifier(self._table_name),
                )
                params: list[Any] = []
                if after_cursor is not None:
                    query = query + psql.SQL(" WHERE {cf} > %s").format(
                        cf=psql.Identifier(cursor_field)
                    )
                    params.append(after_cursor)
                query = query + psql.SQL(" ORDER BY {cf} ASC").format(
                    cf=psql.Identifier(cursor_field)
                )
                # Before Postgres 13 there is no WITH TIES; read the rest at once.
                if conn.server_version >= 130000:
                    query = query + psql.SQL(" FETCH FIRST %s ROWS WITH TIES")
                    params.append(limit)

                # `query` is a psycopg2.sql.Composed object built with
                # sql.Identifier for schema/table/column names, so there
                # is no string concatenation. All user-supplied cursor
                # values flow through `params` as %s placeholders. The
                # semgrep rule pattern-matches on `cur.execute(query,
                # ...)` and can't see the Composed-object provenance,
                # so we suppress it explicitly on the next line.
                # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query  # noqa: E501
                cur.execute(query, params)
                col_names = [desc[0] for desc in cur.description]
                rows = cur.fetchall()
                if not rows and after_cursor is not None:
                    undated = psql.SQL(
                        "SELECT {cols} FROM {schema}.{table} WHERE {cf} IS NULL"
                    ).format(
                        cols=psql.SQL(", ").join(psql.Identifier(c) for c in self._columns),
                        schema=psql.Identifier(self._schema),
                        table=psql.Identifier(self._table_name),
                        cf=psql.Identifier(cursor_field),
                    )
                    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query  # noqa: E501
                    cur.execute(undated)
                    rows = cur.fetchall()
                return [dict(zip(col_names, row)) for row in rows]
        finally:
            conn.close()

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Advance the cursor to the latest record's cursor_field value.

        datetime values are stringified to ISO 8601 so they can
        survive the JSONB round-trip via
        `connector_stream_states.state_json`. Next sync's
        `after_cursor` passes the ISO string directly to psycopg2,
        which compares it against the timestamp column — Postgres
        auto-casts ISO strings to timestamps in comparisons, so
        this works even though we store a string.
        """
        cursor_field = self.cursor_field
        if cursor_field is None:
            raise RuntimeError("PostgresTableStream requires a cursor_field")
        new_value = latest_record_data.get(cursor_field)
        if new_value is None:
            return dict(current_stream_state or {})
        if isinstance(new_value, datetime):
            new_value = new_value.isoformat()
        # Replace whatever was there — the reader already ensures
        # monotonic progress by ORDER BY cursor_field ASC.
        return {cursor_field: new_value}
