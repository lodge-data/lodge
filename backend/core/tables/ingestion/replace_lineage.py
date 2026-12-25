"""Lineage of a table whose rows an upload replaced.

A table promoted from a Library file carries a ``File -> DataTable``
``produces`` edge: the File's page lists the table among the tables made from
it, and lineage traces walk from the table's rows back to that File. A table
upload stores no File of its own; the table names the uploaded file in
``source_filename``. So once a replace upload swaps the rows, no File produced
them, and every ``File -> table`` edge is retired in the scope that wrote the
new rows. The earlier rows stay readable as the table's earlier version.

On a project branch the replace writes the branch's working copy, which has no
File edge, while Main keeps the File's rows and its edge until the branch
merges. The merge retires Main's edge when the working copy it promotes was
replaced (``working_copy_was_replaced``).
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.assets.edges import AssetEdge
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import delete_edges

#: Prefix of the idempotency key of every transaction a replace upload commits.
REPLACE_IDEMPOTENCY_PREFIX = "replace:"

_PRODUCES = "produces"


def replace_idempotency_key() -> str:
    """A fresh key for one replace upload's transaction.

    Content hashes key upload dedup; reusing one here would make replacing A,
    then B, then A again land on A's first transaction and leave B's rows live.
    """

    return f"{REPLACE_IDEMPOTENCY_PREFIX}{uuid.uuid4()}"


def retire_file_lineage(session: Session, table: DataTable) -> int:
    """Delete the ``File -> table`` produces edges in the table's own scope.

    Only edges owned by the scope that holds ``table`` are touched: a branch
    working copy never removes Main's edge. Returns the number retired.
    """

    edge_ids = list(
        session.exec(
            select(AssetEdge.id)
            .where(col(AssetEdge.upstream_kind) == AssetKind.FILE.value)
            .where(col(AssetEdge.downstream_kind) == AssetKind.DATATABLE.value)
            .where(col(AssetEdge.downstream_id) == table.id)
            .where(col(AssetEdge.edge_type) == _PRODUCES)
            .where(owned_by_clause(AssetEdge, table.project_branch_id))
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    return delete_edges(session, edge_ids)


def working_copy_was_replaced(
    session: Session, *, working_id: uuid.UUID, branch_id: uuid.UUID
) -> bool:
    """Whether a replace upload wrote any of this branch working copy's versions.

    Read before the merge moves the working copy's transactions onto Main.
    """

    return (
        session.exec(
            select(DataTableTransaction.id)
            .where(col(DataTableTransaction.datatable_id) == working_id)
            .where(col(DataTableTransaction.project_branch_id) == branch_id)
            .where(col(DataTableTransaction.idempotency_key).startswith(REPLACE_IDEMPOTENCY_PREFIX))
            .limit(1)
            .execution_options(include_all_project_branches=True)
        ).first()
        is not None
    )


__all__ = [
    "REPLACE_IDEMPOTENCY_PREFIX",
    "replace_idempotency_key",
    "retire_file_lineage",
    "working_copy_was_replaced",
]
