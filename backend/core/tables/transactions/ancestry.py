"""Walk a table's transaction history without opening any table data.

Reads only ``data_table_transactions`` metadata rows, so callers outside the
table engine (pipeline readiness, for one) can ask how two transactions relate
without importing the modules that read table files.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.data_tables import DataTable

# Transaction rows are read in the table's own branch scope, bound to ``:branch``.
_TRANSACTION_IN_SCOPE = same_scope_sql(
    "project_branch_id", ":branch", left_table="data_table_transactions"
)
_PARENT_TRANSACTION_IN_SCOPE = same_scope_sql(
    "parent.project_branch_id", ":branch", left_table="data_table_transactions"
)

MAX_HISTORY = 10_000


class ChangeEvidenceUnavailable(ValueError):
    """Required immutable input evidence is unavailable or inconsistent."""


def transaction_ancestry(
    session: Session, table: DataTable, head: uuid.UUID, stop: uuid.UUID | None = None
) -> list[uuid.UUID]:
    """Transaction ids from ``head`` back to ``stop`` (or the root), newest first."""
    # One bounded metadata round trip. No timestamp-based sibling-branch inference.
    rows = session.execute(
        text(f"""
        WITH RECURSIVE history AS (
          SELECT id, parent_transaction_id, 0 AS depth
          FROM data_table_transactions
          WHERE id=:head AND datatable_id=:table
            AND tenant_id IS NOT DISTINCT FROM :tenant
            AND {_TRANSACTION_IN_SCOPE}
          UNION ALL
          SELECT parent.id, parent.parent_transaction_id, history.depth+1
          FROM data_table_transactions parent
          JOIN history ON parent.id=history.parent_transaction_id
          WHERE parent.datatable_id=:table AND parent.tenant_id IS NOT DISTINCT FROM :tenant
            AND {_PARENT_TRANSACTION_IN_SCOPE} AND history.depth<:maximum
            AND (:stop IS NULL OR history.id<>CAST(:stop AS uuid))
        ) SELECT id,parent_transaction_id FROM history ORDER BY depth
    """),
        {
            "table": table.id,
            "tenant": table.tenant_id,
            "branch": table.project_branch_id,
            "head": head,
            "maximum": MAX_HISTORY,
            "stop": stop,
        },
    ).all()
    ids = [row[0] for row in rows]
    if len(ids) > MAX_HISTORY or len(ids) != len(set(ids)):
        raise ChangeEvidenceUnavailable("invalid_or_excessive_transaction_ancestry")
    if not rows or (rows[-1][0] != stop and rows[-1][1] is not None):
        raise ChangeEvidenceUnavailable("missing_or_foreign_transaction_ancestor")
    return ids
