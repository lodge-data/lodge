"""Batched operation-run counts and latest-run summaries for operational runtime rows."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, desc, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.ontology_operations import (
    OPEN_RUN_STATUSES,
    REVIEW_PENDING_RUN_STATUSES,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_survivors import foldable_members_of
from backend.modules.ontology.operations.protected_values import (
    WITHHELD_ERROR,
    withheld_disclosure_ids,
)
from backend.modules.ontology.operations.query_filters import admitted_operation_runs, tenant_filter
from backend.modules.ontology.operations.runtime_models import RuntimeOperationRunRead


def operation_run_context(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
    withheld_target_ids: set[uuid.UUID],
    checked_withheld_ids: set[uuid.UUID] | None = None,
    foldable_members: dict[uuid.UUID, list[uuid.UUID]] | None = None,
) -> tuple[dict[uuid.UUID, dict[str, int]], dict[uuid.UUID, RuntimeOperationRunRead]]:
    """Return open/pending run counts and the latest admitted run per runtime entity."""
    if not entity_ids:
        return {}, {}
    # Runs stay on the entity they targeted; a survivor shows the runs of the
    # members it shows. Counted and ranked per stored target, then folded.
    members = (
        foldable_members
        if foldable_members is not None
        else foldable_members_of(session, canonical_ids=entity_ids)
    )
    family = {
        entity_id: [entity_id, *members.get(entity_id, ())]
        for entity_id in dict.fromkeys(entity_ids)
    }
    searched_ids = list(dict.fromkeys(member for ids in family.values() for member in ids))
    unchecked_ids = (
        [eid for eid in searched_ids if eid not in checked_withheld_ids]
        if checked_withheld_ids is not None
        else searched_ids
    )
    if unchecked_ids:
        withheld_target_ids = withheld_target_ids | withheld_disclosure_ids(
            session, project_id, AssetKind.ENTITY, unchecked_ids
        )
    run_scope = (
        select(OntologyOperationRun)
        .where(OntologyOperationRun.project_id == project_id)
        .where(col(OntologyOperationRun.target_entity_id).in_(searched_ids))
        .where(branch_scope_clause(OntologyOperationRun))
    )
    run_scope = tenant_filter(run_scope, OntologyOperationRun, tenant_id)
    count_stmt = (
        admitted_operation_runs(
            run_scope.where(col(OntologyOperationRun.status).in_(OPEN_RUN_STATUSES)),
            project_id=project_id,
            operation="aggregate",
        )
        .with_only_columns(
            col(OntologyOperationRun.target_entity_id),
            col(OntologyOperationRun.status),
            func.count(col(OntologyOperationRun.id)),
        )
        .group_by(
            col(OntologyOperationRun.target_entity_id),
            col(OntologyOperationRun.status),
        )
    )
    counts_by_target: dict[uuid.UUID, dict[str, int]] = {}
    for target_entity_id, status, count in session.execute(count_stmt).all():
        bucket = counts_by_target.setdefault(target_entity_id, {"open": 0, "pending": 0})
        if status in OPEN_RUN_STATUSES:
            bucket["open"] += int(count or 0)
        if status in REVIEW_PENDING_RUN_STATUSES:
            bucket["pending"] += int(count or 0)
    counts: dict[uuid.UUID, dict[str, int]] = {}
    for entity_id, ids in family.items():
        merged_counts = [counts_by_target[target] for target in ids if target in counts_by_target]
        if merged_counts:
            counts[entity_id] = {
                "open": sum(bucket["open"] for bucket in merged_counts),
                "pending": sum(bucket["pending"] for bucket in merged_counts),
            }

    latest_stmt = (
        admitted_operation_runs(run_scope, project_id=project_id, operation="read")
        .with_only_columns(
            col(OntologyOperationRun.id),
            col(OntologyOperationRun.operation_type_id),
            col(OntologyOperationRun.target_entity_id),
            col(OntologyOperationRun.status),
            col(OntologyOperationRun.error),
            col(OntologyOperationRun.created_at),
            col(OntologyOperationRun.updated_at),
            col(OntologyOperationRun.approved_at),
            col(OntologyOperationRun.executed_at),
        )
        .distinct(col(OntologyOperationRun.target_entity_id))
        .order_by(
            col(OntologyOperationRun.target_entity_id),
            desc(OntologyOperationRun.updated_at),
            desc(OntologyOperationRun.id),
        )
    )
    latest_rows = session.execute(latest_stmt).all()
    type_ids = {row.operation_type_id for row in latest_rows}
    types_by_id = (
        {
            row.id: row
            for row in session.exec(
                select(OntologyOperationTypeDefinition)
                .where(
                    col(OntologyOperationTypeDefinition.id).in_(type_ids),
                    OntologyOperationTypeDefinition.project_id == project_id,
                    branch_scope_clause(OntologyOperationTypeDefinition),
                )
                .where(
                    col(OntologyOperationTypeDefinition.tenant_id).is_(None)
                    if tenant_id is None
                    else OntologyOperationTypeDefinition.tenant_id == tenant_id
                )
            ).all()
        }
        if type_ids
        else {}
    )
    # Use the same disclosure rules as the action detail and audit routes.
    error_run_ids = [row.id for row in latest_rows if row.error]
    errors: dict[uuid.UUID, str | None] = {}
    if error_run_ids:
        from backend.api.ontology.operations_context import _run_reads_with_context

        error_runs = list(
            session.exec(
                admitted_operation_runs(
                    run_scope.where(col(OntologyOperationRun.id).in_(error_run_ids)),
                    project_id=project_id,
                    operation="read",
                )
            ).all()
        )
        errors = {
            row.id: read.error
            for row, read in zip(
                error_runs,
                _run_reads_with_context(session, error_runs, caller_capabilities=frozenset()),
                strict=True,
            )
        }
    latest_by_target: dict[uuid.UUID, Any] = {}
    for row in latest_rows:
        latest_by_target.setdefault(row.target_entity_id, row)
    latest: dict[uuid.UUID, RuntimeOperationRunRead] = {}
    for entity_id, ids in family.items():
        candidates = [latest_by_target[target] for target in ids if target in latest_by_target]
        if not candidates:
            continue
        row = max(candidates, key=lambda run: (run.updated_at, str(run.id)))
        operation_type = types_by_id.get(row.operation_type_id)
        latest[entity_id] = RuntimeOperationRunRead(
            id=row.id,
            operation_type_id=row.operation_type_id,
            operation_name=operation_type.name if operation_type else None,
            operation_display_name=operation_type.display_name if operation_type else None,
            status=row.status,
            error=(
                WITHHELD_ERROR
                if row.error and row.target_entity_id in withheld_target_ids
                else errors.get(row.id)
            ),
            created_at=row.created_at,
            updated_at=row.updated_at,
            approved_at=row.approved_at,
            executed_at=row.executed_at,
        )
    return counts, latest


__all__ = ["operation_run_context"]
