"""Entity graph revision manifest and membership helpers."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)


def _revision_manifest(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_kind: str,
    source_run_id: uuid.UUID | None,
    source_run_ids: list[uuid.UUID] | None = None,
    source_decision_id: uuid.UUID | None,
    source_decision_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    run_ids = _source_run_ids(source_run_id=source_run_id, source_run_ids=source_run_ids)
    decision_ids = _source_decision_ids(
        source_decision_id=source_decision_id,
        source_decision_ids=source_decision_ids,
    )
    runs = [
        run
        for run_id in run_ids
        if (run := session.get(EntityResolutionRun, run_id)) is not None
        and run.project_id == project_id
        and run.tenant_id == tenant_id
    ]
    run = runs[0] if len(runs) == 1 else None
    contract = session.get(EntityResolutionContract, run.contract_id) if run else None
    batch_contracts = _batch_contract_summary(session, runs=runs) if len(runs) > 1 else []
    return {
        "source_kind": source_kind,
        "source_run_id": str(source_run_id) if source_run_id else None,
        "source_run_ids": [str(run_id) for run_id in run_ids],
        "source_decision_id": str(source_decision_id) if source_decision_id else None,
        "source_decision_ids": [str(decision_id) for decision_id in decision_ids],
        "source_decision_count": len(decision_ids),
        "contract_id": str(contract.id) if contract else None,
        "contract_version": contract.version if contract else None,
        "contract_strategy": contract.strategy if contract else None,
        "contract_entity_type_name": contract.entity_type_name if contract else None,
        "contracts": batch_contracts,
        "candidate_summary": dict((run.metadata_json or {}).get("candidate_summary") or {})
        if run
        else {},
        "run_counts": dict(run.counts or {}) if run else _merged_run_counts(runs),
        "claim_snapshot": _claim_snapshot_summary(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            # '*' governs every type; claims are concrete-typed, so the
            # wildcard means all-types here (None), not a literal match.
            entity_type_name=(
                contract.entity_type_name if contract and contract.entity_type_name != "*" else None
            ),
        ),
        "membership_mode": "canonical_overrides",
        "revision_first": True,
    }


def _source_run_ids(
    *,
    source_run_id: uuid.UUID | None,
    source_run_ids: list[uuid.UUID] | None,
) -> list[uuid.UUID]:
    values = list(source_run_ids or [])
    if source_run_id is not None:
        values.append(source_run_id)
    if values:
        return list(dict.fromkeys(values))
    return []


def _source_decision_ids(
    *,
    source_decision_id: uuid.UUID | None,
    source_decision_ids: list[uuid.UUID] | None,
) -> list[uuid.UUID]:
    values = list(source_decision_ids or [])
    if source_decision_id is not None:
        values.append(source_decision_id)
    return list(dict.fromkeys(values))


def _batch_contract_summary(
    session: Session,
    *,
    runs: list[EntityResolutionRun],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for run in runs:
        contract = session.get(EntityResolutionContract, run.contract_id)
        if contract is None:
            continue
        rows.append(
            {
                "run_id": str(run.id),
                "contract_id": str(contract.id),
                "contract_version": contract.version,
                "contract_strategy": contract.strategy,
                "contract_entity_type_name": contract.entity_type_name,
                "run_counts": dict(run.counts or {}),
                "candidate_summary": dict((run.metadata_json or {}).get("candidate_summary") or {}),
            }
        )
    return rows


def _merged_run_counts(runs: list[EntityResolutionRun]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for run in runs:
        for key, value in dict(run.counts or {}).items():
            if isinstance(value, bool):
                continue
            if isinstance(value, int | float):
                counts[key] = counts.get(key, 0) + int(value)
    return counts


def _claim_snapshot_summary(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
) -> dict[str, Any]:
    stmt = (
        select(
            col(EntityIdentifierClaim.namespace_name),
            func.count(col(EntityIdentifierClaim.id)),
            func.max(col(EntityIdentifierClaim.updated_at)),
        )
        .where(col(EntityIdentifierClaim.project_id) == project_id)
        .where(col(EntityIdentifierClaim.revoked_at).is_(None))
        .group_by(col(EntityIdentifierClaim.namespace_name))
        .order_by(col(EntityIdentifierClaim.namespace_name))
    )
    if entity_type_name is not None:
        stmt = stmt.where(col(EntityIdentifierClaim.entity_type_name) == entity_type_name)
    if tenant_id is None:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == tenant_id)
    namespaces: dict[str, dict[str, Any]] = {}
    total = 0
    for namespace_name, count, updated_at in session.exec(stmt):
        count_int = int(count or 0)
        total += count_int
        namespaces[str(namespace_name)] = {
            "count": count_int,
            "updated_at": updated_at.isoformat() if updated_at else None,
        }
    return {"total": total, "namespaces": namespaces}


def _revision_snapshot(row: EntityGraphRevision) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "tenant_id": str(row.tenant_id) if row.tenant_id else None,
        "project_id": str(row.project_id),
        "revision_number": row.revision_number,
        "status": row.status,
        "parent_revision_id": str(row.parent_revision_id) if row.parent_revision_id else None,
        "label": row.label,
        "source_kind": row.source_kind,
        "source_run_id": str(row.source_run_id) if row.source_run_id else None,
        "graph_signature": row.graph_signature,
        "activated_at": row.activated_at.isoformat() if row.activated_at else None,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def _next_revision_number(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> int:
    # Numbered across Main and every branch, so a merge that promotes a
    # branch's revisions to Main never collides on
    # uq_entity_graph_revision_number. Callers hold the project revision lock.
    stmt = select(func.max(col(EntityGraphRevision.revision_number))).where(
        col(EntityGraphRevision.project_id) == project_id
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityGraphRevision.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityGraphRevision.tenant_id) == tenant_id)
    value = session.exec(stmt.execution_options(include_all_project_branches=True)).one()
    return int(value or 0) + 1


def lock_entity_graph_revision_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> None:
    """Serialize revision compilation and activation for one project."""

    lock_key = f"entity_graph_revision:{tenant_id or ''}:{project_id}"
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": lock_key},
    )
