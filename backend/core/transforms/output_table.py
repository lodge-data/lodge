"""Finding a transform's existing output table, waiting out access refreshes.

A table that was just written is held from other transactions until the
access worker classifies it. Two pipelines that share a transform hit this
together: one run writes the shared output, and the other run, starting a few
seconds later, cannot see that output at all. Treating the hidden table as
missing either failed the step ("target_datatable_id ... not found") or, on the
Python path, created a second output table. The table is not gone, so the
writer has to wait instead.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    require_branch_owned_table,
    visible_table_or_none,
)
from backend.core.transforms.errors import TransformAccessRefreshing
from backend.models.tables.data_tables import DataTable
from backend.models.transforms.storage import Transform
from backend.modules.permissions.data_access.record_holds import table_held


def existing_output_table(session: Session, transform: Transform) -> DataTable | None:
    """The transform's visible output table, or None when it has none yet.

    The stamped id is Main's once a branch has re-materialized before; the
    overlay lookup returns the branch's own row instead. Raises
    ``TransformAccessRefreshing`` instead of returning None while the
    table exists but project access is hiding it.
    """

    output_id = transform.output_asset_id
    if output_id is None:
        return None
    table = visible_table_or_none(session, output_id)
    if table is None and table_held(session, [output_id]):
        raise TransformAccessRefreshing(
            "This transform's output table is hidden while project access updates. "
            "Run it again once the update finishes."
        )
    return table


def existing_output_for_rewrite(session: Session, transform: Transform) -> DataTable | None:
    """The output table a re-run rewrites in place, owned by the active branch.

    Rewriting pg_table_name/columns/row_count is a mutation, so a branch re-run
    takes its own physical output table first.
    """

    table = existing_output_table(session, transform)
    if table is None:
        return None
    return require_branch_owned_table(
        session,
        branch_for_table_write(session, project_id=transform.project_id),
        table,
        action="re-materialize the transform output into it",
    )


__all__ = ["existing_output_for_rewrite", "existing_output_table"]
