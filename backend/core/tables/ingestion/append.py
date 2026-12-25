"""Append a chunk to an existing governed table."""

import logging
import uuid

import pandas as pd
from sqlmodel import Session

import backend.core.tables.ingestion.column_schema as _column_schema
from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    record_table_change,
    require_branch_owned_table,
)
from backend.core.tables.ingestion.publication import (
    _record_datatable_materialization,
    _record_version_snapshot,
)
from backend.models.tables.data_tables import DataTable

INTERNAL_ROW_ID_COLUMN = _column_schema.INTERNAL_ROW_ID_COLUMN
_apply_schema_overrides = _column_schema._apply_schema_overrides
_duplicate_column_names = _column_schema._duplicate_column_names
is_internal_column = _column_schema.is_internal_column
logger = logging.getLogger(__name__)


def append_table_from_dataframe(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    project_id: uuid.UUID,
    df: pd.DataFrame,
    source_filename: str = "",
    content_hash: str,
    schema_actor_id: uuid.UUID | None = None,
) -> DataTable:
    """Append rows from a DataFrame to an existing DataTable.

    The chunked-upload path for extracts larger than
    ``settings.max_upload_bytes``: each chunk stays under the per-file
    bound while the table grows without a total-size ceiling. The
    storage layer's ``commit_append`` provides per-table idempotency on
    ``content_hash`` — re-uploading an identical chunk lands on the
    existing transaction instead of duplicating rows.

    Schema contract: the chunk's sanitized columns must exactly match
    the table's registered user columns (names, any order). Anything
    else fails loudly — silently unioning schemas would corrupt every
    downstream reader. Inferred types can be corrected when existing
    values are all null and the new chunk supplies text; operator
    overrides are always re-applied.
    """
    dt = session.get(DataTable, datatable_id)
    if dt is None:
        raise ValueError(f"append target datatable {datatable_id} not found")
    if dt.project_id != project_id:
        # The API pre-check is an optimisation; this is the authority —
        # mirrors the target_datatable_id branch of
        # create_table_from_dataframe so no future caller can append
        # across project boundaries by trusting a queue payload.
        raise ValueError(f"append target datatable {datatable_id} belongs to a different project")
    branch = branch_for_table_write(session, project_id=project_id)
    dt = require_branch_owned_table(session, branch, dt, action="append to it")
    if dt.archived_at is not None:
        raise ValueError(f"append target datatable {datatable_id} is archived")

    if dt.schema_overrides:
        df, _ = _apply_schema_overrides(df, dt.schema_overrides)

    duplicate_columns = _duplicate_column_names(df.columns)
    if duplicate_columns:
        raise ValueError(
            "DataFrame columns must be unique before append: " + ", ".join(duplicate_columns)
        )

    mismatch = _column_schema.user_column_mismatch(dt.columns, list(df.columns))
    if mismatch is not None:
        raise ValueError(f"append schema mismatch: {mismatch}")
    existing_cols = [c["name"] for c in (dt.columns or []) if not is_internal_column(c["name"])]
    incoming_cols = [c for c in df.columns if not is_internal_column(c)]

    # Align column order with the registered schema so parquet chunks
    # are uniform (selection already materializes a new frame; the
    # common chunked-upload case has identical order and skips it),
    # and stamp fresh internal row ids (chunk rows are always new
    # rows; identity preservation is a transform concern). ``assign``
    # returns a new frame sharing column data — the caller's frame is
    # never mutated and no full copy is paid on the 850k-row path.
    if incoming_cols != existing_cols:
        df = df[existing_cols]
    df = df.assign(**{INTERNAL_ROW_ID_COLUMN: [str(uuid.uuid4()) for _ in range(len(df))]})

    schema_snapshot = dt.columns or []
    from backend.core.tables.transactions import commit_append

    commit_append(
        session,
        datatable_id=dt.id,
        df=df,
        schema_snapshot=schema_snapshot,
        idempotency_key=content_hash,
        message=f"append upload: {source_filename}" if source_filename else "append upload",
        reconcile_inferred_types=True,
        schema_actor_id=schema_actor_id,
        committed_by=schema_actor_id,
    )
    # commit_append advances the default branch head, which maintains
    # dt.row_count from cumulative stats — no manual accounting here.
    #
    # Clear the table-level content_hash: after an append the table no
    # longer corresponds to any single source file, so it must fall out
    # of the project-level dedup index. Otherwise a later standalone
    # upload of the first chunk's bytes would dedup to this grown
    # table and silently hand the caller more rows than their file.
    dt.content_hash = None
    session.add(dt)
    session.commit()
    session.refresh(dt)
    if branch is not None:
        record_table_change(
            session,
            branch=branch,
            table=dt,
            change_type="updated",
        )
        session.commit()

    _record_datatable_materialization(session, dt, label="append")
    _record_version_snapshot(session, dt, label="append")

    logger.info(
        "Appended %d rows to table '%s' (now %s rows)",
        len(df),
        dt.pg_table_name,
        dt.row_count,
    )
    return dt
