"""Postgres read-only connector source.

First non-file connector and first multi-stream source. Each
allowlisted table maps to one `PostgresTableStream`, and each
stream persists its own incremental cursor via
`connector_stream_states` — independent of the Documents table
dedup the file sources use.

Security model (operator-visible):

- `tables` is a required allowlist in `config_json`. Queries are
  constructed with `psycopg2.sql.Identifier` quoting, so table names
  never reach the DB as raw string interpolation. This prevents
  SQL injection through the allowlist values, but the allowlist
  itself is trust-boundary: the operator chooses what this
  connector can read.
- Connections open in read-only transaction mode (`SET TRANSACTION
  READ ONLY`) and set `statement_timeout` to
  `LODGE_CONNECTOR_POSTGRES_STATEMENT_TIMEOUT_SECONDS` (default 30s)
  as defense-in-depth against runaway queries.
- Credentials (password) are stored in the encrypted
  `credentials_encrypted` column like every other connector. The
  plaintext never touches disk outside of the running worker's
  memory.

Cursor discovery:

- `updated_at` (any type) wins if the column exists
- else `created_at`
- else a numeric primary key `id`
- else raise at stream-discovery time so the operator sees "this
  table has no incremental signal" rather than silent full-refresh
  re-ingestion on every sync.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from backend.core.connectors.sources.base import ConnectorError, Source, SourceOutputKind, Stream
from backend.core.connectors.sources.postgres.errors import (
    PostgresConfigError,
    PostgresSchemaError,
    categorize_postgres_error,
)
from backend.core.connectors.sources.postgres.skipped import SKIPPED_KIND, SKIPPED_REASON
from backend.core.connectors.sources.postgres.spec import build_postgres_spec
from backend.core.connectors.sources.postgres.table_stream import PostgresTableStream
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec

logger = logging.getLogger(__name__)


@SourceRegistry.register
class PostgresSource(Source):
    """Read-only Postgres database source.

    `config` keys:
    - `host` (str, required)
    - `port` (int, default 5432)
    - `database` (str, required)
    - `username` (str, required)
    - `schema` (str, default "public")
    - `tables` (list[str], required, non-empty)

    `credentials` keys:
    - `password` (str, required)
    """

    connector_type = "postgres_readonly"
    OUTPUT_KINDS = ("documents",)
    SCOPE_FIELDS = ["host", "database", "schema", "tables"]

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        tables = config.get("tables") or []
        if not isinstance(tables, list):
            return None
        return [str(t).strip() for t in tables if isinstance(t, str) and t.strip()]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("documents", "tables") if bool(config.get("materialize_tables")) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        for key in ("host", "database", "username"):
            if not config.get(key):
                raise PostgresConfigError(f"Postgres source missing required config.{key}")
        if not credentials.get("password"):
            raise PostgresConfigError("Postgres source missing credentials.password")
        tables = config.get("tables") or []
        if not isinstance(tables, list) or not tables:
            raise PostgresConfigError(
                "Postgres source requires config.tables to be a non-empty list"
            )
        for t in tables:
            if not isinstance(t, str) or not t:
                raise PostgresConfigError(
                    f"Postgres source config.tables contains non-string entry: {t!r}"
                )

        self._host: str = config["host"]
        self._port: int = int(config.get("port") or 5432)
        self._database: str = config["database"]
        self._username: str = config["username"]
        self._password: str = credentials["password"]
        self._schema: str = config.get("schema") or "public"
        self._tables: list[str] = list(tables)
        # Opt-in DataTable production. Default off so existing
        # connectors keep landing rows as Documents (the legacy
        # behavior). When True, finalize_sync materializes each
        # stream's records as a DataTable bound to ``connector_config_id``
        # + ``source_path = "{schema}.{table}"``; first sync writes a
        # snapshot, subsequent syncs commit_upsert with the stream's
        # primary key as the merge key.
        self._materialize_tables: bool = bool(config.get("materialize_tables"))
        # Per-stream record accumulator. PostgresTableStream pushes
        # each yielded row into the matching list as it streams; the
        # finalize hook drains the dict and writes DataTables.
        # Living on the source (not the stream) so multiple streams
        # share one finalize boundary without each stream having to
        # know about the others.
        self._accumulator: dict[str, list[dict[str, Any]]] = {}
        # Captured per-stream metadata (primary_key) so finalize can
        # build commit_upsert calls without re-discovering the
        # schema. Populated alongside the accumulator entry.
        self._stream_meta: dict[str, dict[str, Any]] = {}

    def _connect(self) -> Any:
        """Open a read-only psycopg2 connection with statement_timeout set.

        Deferred import so scheduler startup doesn't pull in psycopg2
        unless a Postgres connector actually runs.
        """
        import psycopg2

        from backend.config import settings

        conn = psycopg2.connect(
            host=self._host,
            port=self._port,
            dbname=self._database,
            user=self._username,
            password=self._password,
            connect_timeout=10,
        )
        conn.set_session(readonly=True, autocommit=False)
        with conn.cursor() as cur:
            # Session-level statement timeout. Applied to every query
            # issued on this connection. Default 30s.
            cur.execute(
                "SET statement_timeout = %s",
                (f"{settings.connector_postgres_statement_timeout_seconds}s",),
            )
        conn.commit()
        return conn

    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Connection checks are disabled for the synchronous connector health path."""
        raise NotImplementedError("check_connection is not yet implemented")

    def streams(self) -> list[Stream]:
        """Discover one stream per allowlisted table.

        Opens a single connection, queries `information_schema` to
        resolve columns + primary keys + cursor fields for each
        allowlisted table, closes the connection, and returns a list
        of `PostgresTableStream` instances. Streams opened this way
        each open their own connection when they read records, so
        the discovery connection doesn't need to stay alive.
        """
        streams: list[Stream] = []
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                for table_name in self._tables:
                    stream = self._stream_for_table(conn, cur, table_name)
                    if stream is not None:
                        streams.append(stream)
        finally:
            conn.close()
        self.skipped_items.fail_if_all_skipped(self._tables, PostgresSchemaError)
        logger.info(
            "Postgres source discovered %d streams in schema=%s",
            len(streams),
            self._schema,
        )
        return streams

    def _stream_for_table(self, conn: Any, cur: Any, table_name: str) -> PostgresTableStream | None:
        """The stream for one allowlisted table, or None when the table is skipped.

        A table that does not exist, or that this database user can no longer
        read, is recorded as skipped so the other tables still sync. The rows
        already synced from it stay as they are. A table that exists but has no
        cursor field is a setup mistake and still raises.
        """
        from psycopg2 import errors as pg_errors

        try:
            columns = self._discover_columns(cur, table_name)
        except pg_errors.InsufficientPrivilege:
            # The failed statement aborted the transaction, so later tables
            # need it rolled back before they can be read.
            conn.rollback()
            columns = []
        if not columns:
            # information_schema lists only tables this user may read, so a
            # missing table and an unreadable one look the same here.
            self.skipped_items.add(SKIPPED_KIND, table_name, SKIPPED_REASON)
            return None
        primary_key = self._discover_primary_key(cur, table_name)
        cursor_field = self._discover_cursor_field(columns)
        if cursor_field is None:
            raise PostgresSchemaError(
                f"Table {self._schema}.{table_name} has no cursor field. "
                "Expected an 'updated_at', 'created_at', or numeric 'id' "
                "column. Add one or remove the table from the allowlist."
            )
        return PostgresTableStream(
            source=self,
            table_name=table_name,
            schema=self._schema,
            columns=[c[0] for c in columns],
            primary_key=primary_key,
            cursor_field=cursor_field,
        )

    def _discover_columns(self, cur: Any, table_name: str) -> list[tuple[str, str]]:
        """Return (column_name, data_type) tuples ordered by ordinal_position."""
        cur.execute(
            "SELECT column_name, data_type "
            "FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s "
            "ORDER BY ordinal_position",
            (self._schema, table_name),
        )
        return [(row[0], row[1]) for row in cur.fetchall()]

    def _discover_primary_key(self, cur: Any, table_name: str) -> str | list[str]:
        """Return the PK column name, or a list for composite keys.

        Falls back to 'id' if no PK is declared — the stream will
        fail clearly if the column doesn't exist or isn't unique.
        """
        cur.execute(
            "SELECT kcu.column_name "
            "FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu "
            "  ON tc.constraint_name = kcu.constraint_name "
            "  AND tc.table_schema = kcu.table_schema "
            "WHERE tc.constraint_type = 'PRIMARY KEY' "
            "  AND tc.table_schema = %s "
            "  AND tc.table_name = %s "
            "ORDER BY kcu.ordinal_position",
            (self._schema, table_name),
        )
        rows = [r[0] for r in cur.fetchall()]
        if not rows:
            return "id"
        if len(rows) == 1:
            return rows[0]
        return rows

    def _discover_cursor_field(self, columns: list[tuple[str, str]]) -> Optional[str]:
        """Pick a column to use as the incremental cursor.

        Preference order: updated_at > created_at > numeric id.
        Returns None if none of these exist — the caller is
        responsible for deciding whether that's fatal.
        """
        col_names = {c[0] for c in columns}
        if "updated_at" in col_names:
            return "updated_at"
        if "created_at" in col_names:
            return "created_at"
        for name, dtype in columns:
            if name == "id" and dtype in ("integer", "bigint", "smallint"):
                return "id"
        return None

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        schema_name = getattr(stream, "_schema", self._schema)
        table_name = getattr(stream, "_table_name", stream.name)
        return f"{schema_name}.{table_name}"

    def finalize_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        """Drain the per-stream accumulator into DataTables.

        Each stream's records — already cursor-bounded by the
        ``connector_stream_states`` filter applied during
        ``read_records`` — become the delta for that stream's
        DataTable. First sync (no existing DataTable) writes a
        ``commit_snapshot`` that creates the row + initial parquet;
        subsequent syncs hit ``commit_upsert`` keyed on the stream's
        primary key, so only the changed rows write to a delta
        parquet, and compaction folds those back into one snapshot
        when the active file count crosses threshold.

        ``materialize_tables`` config gate keeps existing connectors
        unchanged: when False (the default), this is a no-op and
        records still land as Documents through the standard stream
        ingester. When True, records BOTH land as Documents AND get
        materialized as a DataTable — operators can have both
        representations from one sync.

        DataTables are matched by ``(connector_config_id, source_path)``
        where ``source_path = "{schema}.{table}"``. Same identity
        function the file-source connectors use; resyncs find the
        existing row instead of duplicating.
        """
        del processed_document_ids
        if not self._materialize_tables:
            return {}
        if not self._accumulator:
            return {"postgres": {"tables": []}}

        # Lazy imports keep the source module loadable without
        # pandas / table-write deps when materialization is off.
        import pandas as pd
        from sqlmodel import col, select

        from backend.core.tables.ingestion.column_schema import source_columns_as_user_data
        from backend.core.tables.ingestion.core import (
            build_schema_snapshot,
            create_table_from_dataframe,
        )
        from backend.core.tables.transactions import commit_upsert
        from backend.models.tables.data_tables import DataTable

        out: dict[str, Any] = {"postgres": {"tables": []}}
        for stream_name, records in self._accumulator.items():
            if not records:
                continue
            df = pd.DataFrame(records)
            source_columns = [str(column) for column in df.columns]
            df.columns = source_columns_as_user_data(source_columns)
            renamed = dict(zip(source_columns, df.columns, strict=True))
            meta = self._stream_meta.get(stream_name) or {}
            schema_name = meta.get("schema", self._schema)
            table_name = meta.get("table", stream_name)
            primary_key = meta.get("primary_key") or "id"
            key_columns = [
                renamed.get(column, column)
                for column in ([primary_key] if isinstance(primary_key, str) else list(primary_key))
            ]
            source_path = f"{schema_name}.{table_name}"

            with session_factory() as session:
                existing = session.scalars(
                    select(DataTable).where(
                        DataTable.connector_config_id == connector.id,
                        DataTable.source_path == source_path,
                        col(DataTable.archived_at).is_(None),
                    )
                ).first()

                schema_snapshot = build_schema_snapshot(df)

                if existing is None or existing.live_transaction_id is None:
                    # First materialization — snapshot creates the
                    # DataTable row + initial parquet via the
                    # canonical write path. ``content_hash`` is the
                    # frame-bytes hash so a re-run with no changes
                    # short-circuits at the dedup index.
                    dt = create_table_from_dataframe(
                        session=session,
                        project_id=connector.project_id,
                        display_name=table_name,
                        df=df,
                        source_filename=source_path,
                        connector_config_id=connector.id,
                        source_path=source_path,
                    )
                    # The ingest helper sets pk_columns to None by
                    # default; populate it now so subsequent upserts
                    # can default to the discovered primary key
                    # without the caller having to pass it.
                    if dt.pk_columns is None:
                        dt.pk_columns = key_columns
                        session.add(dt)
                    session.commit()
                    out["postgres"]["tables"].append(
                        {
                            "name": table_name,
                            "id": str(dt.id),
                            "rows": len(df),
                            "mode": "snapshot",
                        }
                    )
                else:
                    # Subsequent sync — commit_upsert with the
                    # stream's primary_key as the merge key. The
                    # records are already cursor-bounded so the
                    # frame is the delta since last sync.
                    idem = (
                        f"sync:{connector.id}:{stream_name}:"
                        f"{datetime.now(timezone.utc).isoformat()}"
                    )
                    commit_upsert(
                        session,
                        datatable_id=existing.id,
                        df=df,
                        schema_snapshot=schema_snapshot,
                        key_columns=key_columns,
                        idempotency_key=idem,
                        message=(f"connector sync {connector.connector_type} stream={stream_name}"),
                    )
                    session.commit()
                    out["postgres"]["tables"].append(
                        {
                            "name": table_name,
                            "id": str(existing.id),
                            "rows": len(df),
                            "mode": "upsert",
                        }
                    )

        # Reset the accumulator so the next sync in this process does
        # not double-write the previous batch.
        self._accumulator.clear()
        self._stream_meta.clear()

        logger.info(
            "Postgres finalize_sync: connector=%s materialized %d tables",
            connector.id,
            len(out["postgres"]["tables"]),
        )
        return out

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_postgres_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        return categorize_postgres_error(exc)
