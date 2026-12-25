"""Replace an uploaded DataTable's rows with a new file's rows.

The table keeps its id, display name, and physical name. The new rows land as
a new snapshot transaction on the table, so version history, time-travel
reads, tabular mappings, and lineage all see a new revision of the same asset
rather than a new asset.

The table's provenance moves to the replacing upload: ``source_filename``
names the new file, and any Library File the table was promoted from stops
claiming its rows (``replace_lineage``).
"""

from __future__ import annotations

import logging
import uuid

import pandas as pd
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    visible_table_or_none,
)
from backend.core.tables.ingestion.column_schema import user_column_mismatch
from backend.core.tables.ingestion.replace_lineage import (
    replace_idempotency_key,
    retire_file_lineage,
)
from backend.core.tables.producers import UPLOAD_PRODUCER_KIND
from backend.models.tables.data_tables import DataTable

logger = logging.getLogger(__name__)

_SAME_BRANCH_SQL = same_scope_sql(
    "project_branch_id", "CAST(:branch_id AS uuid)", left_table="data_tables"
)


class ReplaceTargetError(ValueError):
    """The table cannot take replaced contents (archived or producer-owned)."""


class ReplaceTargetNotFound(ReplaceTargetError):
    """The table is not visible in this project and branch."""


def replace_target(
    session: Session, *, datatable_id: uuid.UUID, project_id: uuid.UUID
) -> DataTable:
    """Return the visible table whose contents may be replaced by an upload.

    Only a plain upload qualifies, decided by the server-set producer, never
    by a filename. Anything a producer rewrites (connector syncs, transforms,
    pipeline and stream outputs, model runs) is refused: its next write would
    silently overwrite the uploaded rows, and the upload would misattribute
    that producer's output in lineage.

    A table bound to a spreadsheet workspace qualifies. Opening a table from
    the Library binds one, so refusing it would stop any table anyone viewed
    from taking its next export. The spreadsheet cannot overwrite the new
    rows: it records the table version it was seeded from, and materialize
    refuses once the table has a newer one until the sheet is synced from
    the table (``materialize_spreadsheet_to_datatable``).
    """

    table = visible_table_or_none(session, datatable_id)
    if table is None or table.project_id != project_id:
        raise ReplaceTargetNotFound("replace_table_id not found in this project")
    if table.archived_at is not None:
        raise ReplaceTargetError("replace target is archived; unarchive it first")
    if table.connector_config_id is not None:
        raise ReplaceTargetError(
            "replace target is synced by a connector; run the connector sync instead"
        )
    if table.producer_kind != UPLOAD_PRODUCER_KIND:
        raise ReplaceTargetError(
            "replace target was not created by a table upload; update it through the "
            "transform, pipeline, connector or model that produces it"
        )
    return table


def replace_table_from_dataframe(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    project_id: uuid.UUID,
    df: pd.DataFrame,
    source_filename: str,
    content_hash: str,
) -> DataTable:
    """Replace every row of an uploaded table with ``df`` as a new transaction.

    Schema contract matches appends: the file must carry exactly the table's
    user columns (any order), and the table's operator type overrides are
    re-applied. On a project branch the first write takes a branch-owned
    copy, exactly as appends and re-materializations do.

    The table then names ``source_filename`` as its file, and its ``File ->
    table`` produces edges in the written scope are retired with the same
    commit: a Library File it was promoted from no longer holds its rows.
    """

    from backend.core.tables.ingestion.core import create_table_from_dataframe

    table = replace_target(session, datatable_id=datatable_id, project_id=project_id)
    mismatch = user_column_mismatch(table.columns, [str(c) for c in df.columns])
    if mismatch is not None:
        raise ValueError(f"replace schema mismatch: {mismatch}")

    # These bytes take the table's dedup slot unless another live table in
    # the same project and branch already holds them.
    branch = branch_for_table_write(session, project_id=project_id)
    held_elsewhere = _content_hash_held_elsewhere(
        session,
        project_id=project_id,
        branch_id=branch.id if branch is not None else None,
        table_id=table.id,
        content_hash=content_hash,
    )
    replaced = create_table_from_dataframe(
        session,
        project_id,
        display_name=table.display_name,
        df=df,
        # The rows now come from this upload, so the table names its file.
        source_filename=source_filename,
        content_hash=None if held_elsewhere else content_hash,
        target_datatable_id=table.id,
        # Keeps the existing physical name: SQL that names it keeps working.
        physical_name_hint=table.pg_table_name,
        transaction_message=f"replace upload: {source_filename}",
        idempotency_key=replace_idempotency_key(),
        # Same database transaction as the new rows: a File the table was
        # promoted from never claims rows it does not contain.
        before_publish=_retire_file_lineage,
    )
    logger.info(
        "Replaced contents of table %s from %s (%s rows)",
        replaced.id,
        source_filename,
        replaced.row_count,
    )
    return replaced


def _retire_file_lineage(session: Session, written: DataTable) -> None:
    retired = retire_file_lineage(session, written)
    if retired:
        logger.info("Retired %s file lineage edge(s) of replaced table %s", retired, written.id)


def _content_hash_held_elsewhere(
    session: Session,
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    table_id: uuid.UUID,
    content_hash: str,
) -> bool:
    """Whether another live table in the written project branch has these bytes.

    That table owns the dedup slot (the unique index is per project and
    branch); the replaced table then carries no hash, the same way a table
    grown by appends stops matching any single file. ``table_id`` is the
    visible row, which is already the branch's own copy when one exists.
    """

    return (
        session.execute(
            text(
                "SELECT 1 FROM data_tables WHERE project_id = :project_id "
                "AND content_hash = :content_hash AND archived_at IS NULL "
                f"AND {_SAME_BRANCH_SQL} AND id <> :table_id LIMIT 1"
            ),
            {
                "project_id": project_id,
                "content_hash": content_hash,
                "branch_id": branch_id,
                "table_id": table_id,
            },
        ).first()
        is not None
    )


__all__ = [
    "ReplaceTargetError",
    "ReplaceTargetNotFound",
    "replace_table_from_dataframe",
    "replace_target",
]
