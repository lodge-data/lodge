"""
Structured data ingestion: CSV/Excel -> Parquet transaction.

Auto-detects column types and registers a project-scoped DataTable
backed by a Parquet snapshot in object storage. The agent + every
other reader query the data via DuckDB-on-Parquet through the
helpers in ``backend.core.tables.duckdb`` and
``tiered_read``.

History: an early iteration introduced async chunked ingest with
``COPY ... FROM STDIN WITH CSV`` bypassing pandas's row-multi
INSERT path. A later one added per-transaction parquet snapshots
alongside the Postgres projection. The per-asset Postgres
projection was then retired wholesale — Parquet is now the only row
store this function writes; ``commit_snapshot`` (called below)
handles the Parquet write + transaction-row insert. The
``_psql_insert_copy`` helper that drove the COPY path was
removed as dead code at the same time.
"""

import hashlib
import logging
import uuid
from collections.abc import Callable
from typing import Any, Optional

import pandas as pd
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

import backend.core.ingestion.structured_tables as structured_table_parser
import backend.core.tables.ingestion.column_schema as _column_schema
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.security.sql_safety import (
    PG_IDENT_RE,
    identifier_rejection,
)
from backend.core.tables.ingestion.append import (
    append_table_from_dataframe as append_table_from_dataframe,
)
from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    record_table_change,
    require_branch_owned_table,
    visible_table_or_none,
)
from backend.core.tables.ingestion.physical_names import allocate_data_table_name
from backend.core.tables.ingestion.publication import (
    _record_datatable_materialization,
    _record_version_snapshot,
)
from backend.models.projects.projects import get_project_tenant_id
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    STORAGE_FORMAT_NATIVE,
    DataTable,
)

logger = logging.getLogger(__name__)


def resolve_new_table_storage_format() -> str:
    """Pick the storage engine for a newly created DataTable.

    A table's engine is fixed when the table is created: every reader and
    writer dispatches on ``storage_format``, so changing it later would leave
    the earlier transactions unreadable. Iceberg is used only when the engine is
    enabled AND configured as the default for new tables, so a stray config
    can't route writes at a disabled catalog. Read at call time so
    per-environment config changes take effect without a restart.
    """
    from backend.config import settings

    if settings.iceberg_enabled and settings.new_table_storage_format == STORAGE_FORMAT_ICEBERG:
        return STORAGE_FORMAT_ICEBERG
    return STORAGE_FORMAT_NATIVE


MAX_ROWS = structured_table_parser.MAX_ROWS
MAX_COLUMNS = structured_table_parser.MAX_COLUMNS

ALLOWED_OVERRIDE_TYPES = _column_schema.ALLOWED_OVERRIDE_TYPES
INTERNAL_MANAGED_CELL_FINGERPRINTS_COLUMN = _column_schema.INTERNAL_MANAGED_CELL_FINGERPRINTS_COLUMN
INTERNAL_PROVIDER_EVIDENCE_REFS_COLUMN = _column_schema.INTERNAL_PROVIDER_EVIDENCE_REFS_COLUMN
INTERNAL_ROW_ID_COLUMN = _column_schema.INTERNAL_ROW_ID_COLUMN
with_row_ids = _column_schema.with_row_ids
_apply_schema_overrides = _column_schema._apply_schema_overrides
_coerce_geometry_value = _column_schema._coerce_geometry_value
_coerce_series_to_type = _column_schema._coerce_series_to_type
_detect_pg_type = _column_schema._detect_pg_type
_duplicate_column_names = _column_schema._duplicate_column_names
build_schema_snapshot = _column_schema.build_schema_snapshot
deduplicate_sanitized_columns = _column_schema.deduplicate_sanitized_columns
is_internal_column = _column_schema.is_internal_column
sanitize_and_deduplicate_columns = _column_schema.sanitize_and_deduplicate_columns


def parse_file(data: bytes, filename: str) -> pd.DataFrame:
    """Parse CSV or Excel bytes into a DataFrame."""
    tables = structured_table_parser.parse_file_tables(data, filename)
    if not tables:
        raise ValueError("No materializable tables found")
    return tables[0].dataframe


def compute_content_hash(data: bytes) -> str:
    """SHA-256 hex digest of the raw source bytes — the idempotency key
    for async upload retries (see migration 0159)."""
    return hashlib.sha256(data).hexdigest()


def find_datatable_by_content_hash(
    session: Session,
    project_id: uuid.UUID,
    content_hash: str,
) -> Optional[DataTable]:
    """Return the live DataTable with this content_hash, or None.

    The partial unique index in 0159 is the actual constraint; this is
    the worker-side dedup short-circuit so a duplicate enqueue never
    reaches the parse + COPY path. Filtering on archived_at IS NULL
    matches the index predicate so a re-upload after archive works.
    """
    from backend.core.ontology.branch_scope import branch_scope_clause

    stmt = select(DataTable).where(
        DataTable.project_id == project_id,
        DataTable.content_hash == content_hash,
        DataTable.archived_at.is_(None),  # type: ignore[union-attr]
        branch_scope_clause(DataTable),
    )
    return session.scalars(stmt).first()


def create_table_from_dataframe(
    session: Session,
    project_id: uuid.UUID,
    display_name: str,
    df: pd.DataFrame,
    source_filename: str = "",
    *,
    connector_config_id: Optional[uuid.UUID] = None,
    source_path: Optional[str] = None,
    document_id: Optional[uuid.UUID] = None,
    content_hash: Optional[str] = None,
    target_datatable_id: Optional[uuid.UUID] = None,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    physical_name_hint: str | None = None,
    emit_materialization: bool = True,
    transaction_message: str | None = None,
    idempotency_key: str | None = None,
    producer_kind: str | None = None,
    producer_ref: str | None = None,
    before_snapshot: Callable[[Session, DataTable], None] | None = None,
    before_publish: Callable[[Session, DataTable], None] | None = None,
    skip_unchanged: bool = False,
    emit_unchanged_materialization: bool = False,
    transactional: bool = False,
    _branch_copy_source: DataTable | None = None,
) -> DataTable:
    """Create a Postgres table from a DataFrame and register it.

    `connector_config_id`, `source_path`, and `document_id` are populated
    when this is being called from a connector sync; the manual upload path
    leaves them None. `physical_name_hint` lets connector callers keep a
    clean operator-facing display name while deriving the hidden
    Postgres identifier from a source-specific stable identity.
    ``transaction_message`` replaces the default ``"ingested"`` message on the
    snapshot transaction so a producer can name the run that wrote it.
    `content_hash` is the SHA-256 of the parsed source bytes — when
    provided, it both seeds the idempotency short-circuit (re-uploads of
    the same bytes return the existing row) and is persisted on the
    DataTable so the partial unique index in 0159 can enforce dedup at
    the DB layer too.

    ``emit_materialization``: records the DataTable materialization
    checkpoint that binds this table as a readable source snapshot.
    Callers that emit their own lineage for the same output pass
    False -- the SQL transform executor's ``finalize_transform_run``
    does, and two events for one write would double-count the
    freshness stream.

    ``skip_unchanged``: a re-ingest whose rows equal the table's head snapshot
    keeps that snapshot (see ``commit_snapshot``) and records no table change,
    materialization or version. For writers that rewrite a table wholesale on
    a cadence; anything that must leave a new revision behind leaves it off.
    ``emit_unchanged_materialization`` still records the materialization, bound
    to the kept snapshot, for a producer whose every run is an event that
    ``upstream_materialization`` triggers wait for.

    ``target_datatable_id``: when set, the helper looks up
    that specific DataTable row and re-materialises into it
    (drops the old projection if pg_table_name changed, COPYs the
    new rows, advances the live transaction, updates columns +
    row_count). Used by the SQL transform executor where each
    re-run must update the same DataTable row identified by
    ``transform.output_asset_id``. Distinct from the connector
    branch (which looks up by connector_config_id + source_path)
    so a transform re-run isn't conflated with a connector sync.

    ``producer_kind`` / ``producer_ref`` stamp which surface created a new
    table (see ``DataTable.producer_kind``); rewriting an existing table never
    changes them.

    ``_branch_copy_source`` is internal copy-on-write state. It requires an
    active branch and a Main-owned source from this project, and forces a new
    branch row instead of connector identity lookup.
    """
    if transactional and (connector_config_id is not None or content_hash is not None):
        raise ValueError("transactional ingestion does not support connector or hash deduplication")
    branch = branch_for_table_write(session, project_id=project_id)
    # Idempotency short-circuit: if a live DataTable with this content
    # hash already exists in the project, return it without re-running
    # parse + COPY. Connector syncs that pass connector_config_id +
    # source_path skip this — they already dedupe on that triple and
    # benefit from the re-materialize semantics below. Explicit
    # target_datatable_id callers (transforms) also skip — they
    # always want the side-effect. A branch copy carries its Main
    # source's hash and must never dedup back to that Main row.
    if (
        content_hash is not None
        and connector_config_id is None
        and target_datatable_id is None
        and _branch_copy_source is None
    ):
        existing = find_datatable_by_content_hash(session, project_id, content_hash)
        if existing is not None and (
            existing.live_transaction_id is not None or existing.archived_parquet_key is not None
        ):
            logger.info(
                "Skipping ingest for project=%s content_hash=%s (already materialized as %s)",
                project_id,
                content_hash,
                existing.id,
            )
            return existing
        if existing is not None:
            logger.warning(
                "Repairing unreadable dedup target for project=%s content_hash=%s table=%s",
                project_id,
                content_hash,
                existing.id,
            )
            target_datatable_id = existing.id

    # Resolve the target DataTable for re-materialization. Three
    # ways to land here:
    #   1. Explicit target_datatable_id (transform re-runs).
    #   2. Connector resync match on (connector_config_id, source_path).
    #   3. None of the above — fresh DataTable, dt stays None.
    dt: DataTable | None = None
    unarchive_on_write = False
    if _branch_copy_source is not None:
        if branch is None:
            raise ValueError("a branch copy requires an active project branch")
        if target_datatable_id is not None:
            raise ValueError("a branch copy cannot also target an existing DataTable")
        if _branch_copy_source.project_id != project_id:
            raise ValueError("branch copy source belongs to a different project")
        if not is_main_owned(_branch_copy_source):
            raise ValueError("branch copy source must be owned by Main")
        # Copy-on-write deliberately creates a new branch-owned row. Do not
        # run connector identity lookup here: the source carries the same
        # (connector_config_id, source_path) pair as its fork, so lookup would
        # rediscover the inherited Main row and recurse back through
        # require_branch_owned_table indefinitely.
    elif target_datatable_id is not None:
        dt = visible_table_or_none(session, target_datatable_id)
        if dt is None:
            raise ValueError(f"target_datatable_id={target_datatable_id} not found")
        if dt.project_id != project_id:
            raise ValueError(
                f"target_datatable_id={target_datatable_id} belongs to a different project"
            )
        if dt.archived_at is not None:
            # Refuse to silently un-archive a soft-deleted asset.
            # Operator must explicitly unarchive before a transform
            # can re-materialise into it; otherwise a re-run would
            # resurrect a row the operator thought was retired.
            raise ValueError(
                f"target_datatable_id={target_datatable_id} is archived; "
                "unarchive before re-materialising"
            )
    elif connector_config_id is not None and source_path:
        base_connector_match = (
            DataTable.project_id == project_id,
            DataTable.connector_config_id == connector_config_id,
            DataTable.source_path == source_path,
        )
        dt = session.scalars(
            select(DataTable).where(
                *base_connector_match,
                DataTable.archived_at.is_(None),  # type: ignore[union-attr]
            )
        ).first()
        if dt is None:
            dt = session.scalars(
                select(DataTable)
                .where(
                    *base_connector_match,
                    DataTable.archived_at.is_not(None),  # type: ignore[union-attr]
                )
                .order_by(DataTable.updated_at.desc())  # type: ignore[attr-defined]
            ).first()
            if dt is not None:
                # Deferred until after the branch copy below: un-archiving here
                # would mutate an inherited Main row before the branch owns one.
                unarchive_on_write = True

    # Apply operator-supplied schema overrides BEFORE inferring
    # column types. The override dict was set on a prior PATCH /schema
    # call; today's transaction is when it actually takes effect on
    # the live projection.
    applied_overrides: dict = {}
    if dt is not None and dt.schema_overrides:
        df, applied_overrides = _apply_schema_overrides(df, dt.schema_overrides)

    duplicate_columns = _duplicate_column_names(df.columns)
    if duplicate_columns:
        raise ValueError(
            "DataFrame columns must be unique before materialization: "
            + ", ".join(duplicate_columns)
            + ". Call sanitize_and_deduplicate_columns() first."
        )

    df = with_row_ids(df)

    # Pick the Postgres identifier. Display names are not unique, so every
    # new name is allocated to be free of any other table's:
    # - target_datatable_id: follow the *new* display_name so a transform
    #   rename doesn't leave the row pointing at the old pg_table_name.
    #   Callers that pass a physical_name_hint own stable hidden table
    #   identity, so re-runs keep the existing pg_table_name instead of
    #   collapsing back to display_name. The connector branch keeps the
    #   existing dt.pg_table_name because connector resyncs never rename.
    # - Connector / fresh: existing-or-fresh as before.
    if target_datatable_id is not None and physical_name_hint is None:
        pg_name = allocate_data_table_name(session, project_id, display_name, owner=dt)
    else:
        pg_name = (
            dt.pg_table_name
            if dt is not None
            else allocate_data_table_name(session, project_id, physical_name_hint or display_name)
        )
    if not PG_IDENT_RE.fullmatch(pg_name):
        raise ValueError(f"Refusing to create table with unsafe name: {pg_name!r}")

    # Build columns_meta from the DataFrame's dtype +
    # any operator overrides, but DO NOT create a per-asset
    # Postgres projection. Parquet (via the transaction commit
    # below) is the canonical row store; every reader has been
    # migrated to DuckDB-on-Parquet. Existing
    # legacy tables continue to exist on disk until the
    # operator-run cleanup migration drops them.
    columns_meta = []
    for col_name in df.columns:
        if not PG_IDENT_RE.fullmatch(str(col_name)):
            raise ValueError(identifier_rejection(str(col_name)))
        # When the operator pinned a type for this column AND the
        # coercion succeeded, the override wins regardless of what
        # _detect_pg_type would say about the coerced series's
        # dtype. The columns_meta dict is operator-facing
        # metadata (consumed by the schema-history snapshot, the
        # admin tables view, the agent's tools_meta) — even
        # though no Postgres projection is created any more, the
        # type names need to stay consistent with what readers
        # expect.
        pg_type = applied_overrides.get(col_name) or _detect_pg_type(df[col_name])
        columns_meta.append({"name": col_name, "type": pg_type})

    project_tenant_id = get_project_tenant_id(session, project_id)
    # Register in data_tables.
    is_new_table = dt is None
    if dt is None:
        dt = DataTable(
            tenant_id=project_tenant_id,
            project_id=project_id,
            project_branch_id=branch.id if branch is not None else None,
            display_name=display_name,
            pg_table_name=pg_name,
            columns=columns_meta,
            row_count=len(df),
            source_filename=source_filename,
            connector_config_id=connector_config_id,
            source_path=source_path,
            document_id=document_id,
            content_hash=content_hash,
            # A branch working copy is the same logical table as its source,
            # in the same engine, so the merge back to Main never crosses engines.
            storage_format=(
                resolve_new_table_storage_format()
                if _branch_copy_source is None
                else _branch_copy_source.storage_format
            ),
            # ...and keeps the source's producer.
            producer_kind=(
                producer_kind if _branch_copy_source is None else _branch_copy_source.producer_kind
            ),
            producer_ref=(
                producer_ref if _branch_copy_source is None else _branch_copy_source.producer_ref
            ),
        )
    else:
        inherited = dt
        dt = require_branch_owned_table(session, branch, inherited, action="replace it")
        if dt.id != inherited.id:
            # The copy-on-write helper allocates a globally unique physical
            # name for the branch snapshot. ``pg_name`` was resolved from the
            # inherited Main row before the fork, so assigning it below would
            # collide with Main and undo the branch namespace.
            pg_name = dt.pg_table_name
        if unarchive_on_write:
            dt.archived_at = None
        if dt.tenant_id is not None and dt.tenant_id != project_tenant_id:
            raise ValueError(
                f"DataTable {dt.id} belongs to tenant {dt.tenant_id}; "
                f"project {project_id} belongs to tenant {project_tenant_id}"
            )
        if dt.tenant_id is None:
            dt.tenant_id = project_tenant_id
        dt.display_name = display_name
        dt.pg_table_name = pg_name
        dt.columns = columns_meta
        dt.row_count = len(df)
        dt.source_filename = source_filename
        dt.document_id = document_id
        dt.status = "active"
        # Re-syncs (connector_config_id + source_path match) keep their
        # original content_hash unless the caller passed a new one. Manual
        # re-uploads of an already-materialized DataTable take the new
        # bytes' hash so the partial unique index reflects the live row.
        # An explicit target write replaces the rows, so the old hash no
        # longer describes them and must not keep deduping uploads to it.
        if content_hash is not None or target_datatable_id is not None:
            dt.content_hash = content_hash

    # The DataTable row and its first canonical snapshot are one database
    # transaction. Parquet is the row store; committing metadata first would
    # advertise a table that no reader can open if object storage rejects the
    # write. A successful blob put followed by a database rollback can leave an
    # unreferenced blob for maintenance to collect, but never a false-success
    # DataTable.
    try:
        session.add(dt)
        session.flush()
        if before_snapshot is not None:
            before_snapshot(session, dt)
        from backend.core.tables.transactions import commit_snapshot

        committed = commit_snapshot(
            session,
            datatable_id=dt.id,
            df=df,
            schema_snapshot=columns_meta,
            idempotency_key=idempotency_key or content_hash or f"tx:{uuid.uuid4()}",
            message=transaction_message or "ingested",
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
            skip_unchanged=skip_unchanged,
        )
        # A re-ingest of the rows the table already holds is not a change.
        unchanged = committed.unchanged
        if not unchanged:
            record_table_change(
                session,
                branch=branch,
                table=dt,
                change_type="created" if is_new_table else "updated",
            )
        if before_publish is not None:
            # Same database transaction as the row and its first snapshot, so
            # the table is never committed without its access requirements.
            before_publish(session, dt)
        if not transactional:
            session.commit()
    except IntegrityError:
        # Race-loser path: another worker (or a parallel API request)
        # already inserted a live row with this content_hash and won
        # the partial unique index. Roll back and return the winning
        # row so the upstream job reports as a successful dedup
        # instead of a hard failure. Without this, two concurrent
        # identical uploads turn one job into a 500.
        if transactional:
            raise
        session.rollback()
        if content_hash is None or target_datatable_id is not None:
            # No content_hash means the violation was something else
            # (e.g. a pg_table_name collision); re-raise so it surfaces.
            # A target write asked for that table: another table winning
            # the hash is not a successful write to it.
            raise
        winner = find_datatable_by_content_hash(session, project_id, content_hash)
        if winner is None:
            raise
        logger.info(
            "Dedup race resolved for project=%s content_hash=%s -> %s",
            project_id,
            content_hash,
            winner.id,
        )
        return winner
    except Exception:
        if not transactional:
            session.rollback()
        logger.exception("failed to persist canonical rows for datatable=%s", dt.id)
        raise
    session.refresh(dt)

    # Append a schema snapshot for the new table's initial column set.
    # Imported lazily so the schema_history module stays off the
    # ingest hot path's import graph for images that don't ship it
    # yet (older alembic HEADs).
    try:
        from backend.modules.schema_history import (
            emit_drift_event_if_drifted,
            record_schema_snapshot_if_changed,
        )

        record_schema_snapshot_if_changed(
            session,
            datatable_id=dt.id,
            columns=columns_meta,
            tenant_id=dt.tenant_id,
        )
        # Drift check after the snapshot lands. NULL expected_schema
        # is a no-op, so new tables stay quiet until an operator
        # pins the canonical shape.
        emit_drift_event_if_drifted(
            session,
            table=dt,
            observed_schema=columns_meta,
        )
        if transactional:
            session.flush()
        else:
            session.commit()
    except Exception:  # noqa: BLE001
        if transactional:
            raise
        logger.exception("failed to record schema snapshot for datatable=%s", dt.id)

    # Connector syncs are lineage roots. Emit ``connector -> datatable`` after
    # the table row and its live transaction are durable; failure here must not
    # roll back the ingest.
    if connector_config_id is not None:
        try:
            from backend.core.connectors.lineage.emission import emit_connector_output_lineage
            from backend.modules.assets import AssetKind

            with session.begin_nested():
                emit_connector_output_lineage(
                    session,
                    connector_config_id=connector_config_id,
                    project_id=project_id,
                    downstream_kind=AssetKind.DATATABLE,
                    downstream_id=dt.id,
                    source_path=source_path,
                    source_filename=source_filename,
                )
            session.commit()
        except Exception:  # noqa: BLE001
            logger.exception("failed to emit connector lineage for datatable=%s", dt.id)

    # Bind this table as a readable source snapshot for anything
    # downstream that records which materialization it read.
    if emit_materialization and (not unchanged or emit_unchanged_materialization):
        _record_datatable_materialization(
            session,
            dt,
            label="ingested",
            connector_config_id=connector_config_id,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
            transactional=transactional,
        )

    # Capture an AssetVersion snapshot of the newly-materialized
    # table so the history UI has a v1 from birth and subsequent
    # re-ingests land as v2, v3, ... Isolated in a SAVEPOINT so a
    # snapshot failure rolls back only the snapshot insert — a
    # plain ``session.rollback()`` would expire ``dt``'s attribute
    # state and leave the caller holding a session-detached row.
    if not unchanged:
        _record_version_snapshot(session, dt, label="ingested", transactional=transactional)

    logger.info(
        "Created table '%s' (%d rows, %d cols) for project %s",
        pg_name,
        len(df),
        len(df.columns),
        project_id,
    )
    return dt
