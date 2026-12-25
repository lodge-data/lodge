"""Shared SQL filters for ontology operation queries."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import col

from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.rules import AccessOperation


def admitted_operation_runs(
    stmt: Any,
    *,
    project_id: uuid.UUID,
    operation: AccessOperation,
) -> Any:
    """Admit the scoped run and its target before ordering, paging or counting.

    One candidate cohort supplies both set-based policy probes. Ambient public
    disclosure also requires embed access, just as ordinary record reads do.
    """
    guards, parameters = [], {}
    for kind, column, prefix in (
        (AssetKind.ONTOLOGY_OPERATION, "id", "operation_run_access"),
        (AssetKind.ENTITY, "target_entity_id", "operation_target_access"),
    ):
        guard, params = operation_admitted_sql(
            kind=kind,
            id_sql="ontology_operation_runs." + column,
            candidate_ids_sql="SELECT " + column + " FROM operation_run_candidates",
            operation=operation,
            prefix=prefix,
        )
        guards.append("(" + guard + ")")
        parameters.update(params)
    if not parameters:
        return stmt
    candidates = (
        stmt.with_only_columns(
            col(OntologyOperationRun.id),
            col(OntologyOperationRun.target_entity_id),
        )
        .order_by(None)
        .cte("operation_run_candidates")
    )
    return stmt.add_cte(candidates).where(
        text(" AND ".join(guards)).bindparams(project_id=project_id, **parameters)
    )


def tenant_filter(stmt: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(model.tenant_id == tenant_id)
