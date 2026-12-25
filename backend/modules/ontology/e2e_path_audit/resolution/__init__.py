"""Resolution collectors for ontology path audits."""

from __future__ import annotations

from collections.abc import Callable
from time import perf_counter
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
    project_active_entity_graph_revision_pointer,
)
from backend.modules.ontology.e2e_path_audit.resolution.findings import (
    add_resolution_findings,
)
from backend.modules.ontology.e2e_path_audit.resolution.run_coverage import (
    active_entity_types_without_latest_run,
)
from backend.modules.ontology.e2e_path_audit.revision_counts import revision_count_payload
from backend.modules.ontology.e2e_path_audit.shared import (
    row_dict,
    rows,
    scalar,
    tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.contracts import validate_resolution_contract
from backend.modules.ontology.identity_resolution.duplicates.duplicate_blocks import (
    active_contract_lookup,
    duplicate_identifier_blocks,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.modules.ontology.scale_probe.diagnostics import (
    duplicate_identifier_actionability_summary,
    duplicate_identifier_risk_summary,
)

ACTIONABLE_DUPLICATE_RISKS = {
    "entity_unique_duplicate_block",
    "unconfigured_identifier_claim",
    "uncontracted_duplicate_identifier",
}


def active_revision(session: Session, project: Project) -> EntityGraphRevision | None:
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    if active_revision_id is None:
        return None
    return session.get(EntityGraphRevision, active_revision_id)


def resolution_payload(
    session: Session,
    project: Project,
    revision: EntityGraphRevision | None,
    *,
    limit: int,
) -> dict[str, Any]:
    stage_timings: dict[str, float] = {}
    active_revision_payload = _timed(
        stage_timings,
        "active_revision",
        lambda: revision_payload(session, revision),
    )
    active_revision_rows = _timed(
        stage_timings,
        "active_revision_rows",
        lambda: active_revision_row_payload(session, project),
    )
    contracts = _timed(
        stage_timings,
        "contracts_by_strategy",
        lambda: rows(
            session,
            f"""
            SELECT strategy, count(*)::bigint AS contracts
            FROM entity_resolution_contracts c
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND c.enabled
            GROUP BY strategy
            ORDER BY contracts DESC, strategy ASC
            """,
            project,
        ),
    )
    latest_runs = _timed(
        stage_timings,
        "latest_runs_by_type",
        lambda: rows(
            session,
            f"""
            SELECT DISTINCT ON (c.id)
                r.entity_type_name,
                r.contract_id,
                r.contract_version,
                r.status,
                r.engine,
                r.started_at,
                r.completed_at,
                r.counts,
                r.metadata_json,
                c.strategy AS contract_strategy,
                c.qa_sample_size,
                c.activation_gate_config,
                c.candidate_storage_policy
            FROM entity_resolution_contracts c
            JOIN entity_resolution_runs r ON r.contract_id = c.id
            WHERE c.project_id = :project_id
              AND c.enabled
              AND c.strategy <> 'disabled'
              AND {tenant_predicate_sql("c")}
              AND r.project_id = :project_id
              AND {tenant_predicate_sql("r")}
            ORDER BY c.id, r.started_at DESC NULLS LAST, r.created_at DESC
            """,
            project,
        ),
    )
    missing_latest_runs = _timed(
        stage_timings,
        "active_entity_types_without_latest_run",
        lambda: active_entity_types_without_latest_run(session, project),
    )
    contract_lookup = _timed(
        stage_timings,
        "active_contract_lookup",
        lambda: active_contract_lookup(session, project),
    )
    duplicate_blocks = _timed(
        stage_timings,
        "duplicate_identifier_blocks",
        lambda: duplicate_identifier_blocks(
            session,
            project,
            contract_lookup=contract_lookup,
            stage_timings_sec=stage_timings,
        ),
    )
    invalid_contracts = _timed(
        stage_timings,
        "invalid_contracts",
        lambda: _invalid_contracts(session, project, limit=limit),
    )
    risk_summary = _timed(
        stage_timings,
        "duplicate_blocks_by_resolution_risk",
        lambda: duplicate_identifier_risk_summary(duplicate_blocks),
    )
    actionability_summary = _timed(
        stage_timings,
        "duplicate_blocks_by_actionability",
        lambda: duplicate_identifier_actionability_summary(duplicate_blocks),
    )
    actionable_duplicate_blocks = _timed(
        stage_timings,
        "actionable_duplicate_identifier_blocks",
        lambda: _actionable_duplicate_identifier_blocks(duplicate_blocks, limit=limit),
    )
    source_data_conflicts = _timed(
        stage_timings,
        "source_data_conflicts",
        lambda: source_data_conflict_payload(duplicate_blocks, limit=limit),
    )
    return {
        "active_revision": active_revision_payload,
        "active_revision_rows": active_revision_rows,
        "contracts_by_strategy": [row_dict(row) for row in contracts],
        "invalid_contracts": invalid_contracts,
        "latest_runs_by_type": [row_dict(row) for row in latest_runs],
        "active_entity_types_without_latest_run": missing_latest_runs,
        "duplicate_identifier_blocks_top": duplicate_blocks[:limit],
        "actionable_duplicate_identifier_blocks": actionable_duplicate_blocks,
        "duplicate_blocks_by_resolution_risk": risk_summary,
        "duplicate_blocks_by_actionability": actionability_summary,
        "source_data_conflicts": source_data_conflicts,
        "stage_timings_sec": stage_timings,
    }


def revision_payload(
    session: Session,
    revision: EntityGraphRevision | None,
) -> dict[str, Any] | None:
    if revision is None:
        return None
    membership_count = scalar(
        session,
        "SELECT count(*)::bigint FROM entity_graph_revision_memberships WHERE revision_id = :id",
        {"id": revision.id},
    )
    return {
        "id": str(revision.id),
        "revision_number": revision.revision_number,
        "status": revision.status,
        "source_kind": revision.source_kind,
        "source_run_id": str(revision.source_run_id) if revision.source_run_id else None,
        "activated_at": revision.activated_at,
        "membership_mode": (revision.metadata_json or {}).get("membership_mode"),
        **revision_count_payload(
            session,
            revision,
            membership_table_rows=int(membership_count or 0),
        ),
    }


def active_revision_row_payload(session: Session, project: Project) -> dict[str, Any]:
    active_row_count = int(
        scalar(
            session,
            f"""
            SELECT count(*)::bigint
            FROM entity_graph_revisions revision
            WHERE revision.project_id = :project_id
              AND {tenant_predicate_sql("revision")}
              AND revision.status = 'active'
            """,
            {"project_id": project.id, "tenant_id": project.tenant_id},
        )
        or 0
    )
    active_row_samples = rows(
        session,
        f"""
        SELECT id, revision_number, activated_at
        FROM entity_graph_revisions revision
        WHERE revision.project_id = :project_id
          AND {tenant_predicate_sql("revision")}
          AND revision.status = 'active'
        ORDER BY revision.revision_number DESC, revision.updated_at DESC, revision.id ASC
        LIMIT 10
        """,
        project,
    )
    return {
        "active_rows": active_row_count,
        "active_revision_ids": [str(row.id) for row in active_row_samples],
        "active_revision_rows_truncated": active_row_count > len(active_row_samples),
    }


def add_revision_findings(
    findings: list[dict[str, Any]],
    project: Project,
    revision: EntityGraphRevision | None,
) -> None:
    project_revision_pointer = project_active_entity_graph_revision_pointer(project)
    if revision is None:
        findings.append(
            {
                "severity": "error",
                "code": "missing_active_entity_graph_revision",
                "message": "Project has no active entity graph revision.",
                "project_pointer": (
                    str(project_revision_pointer) if project_revision_pointer else None
                ),
            }
        )
        return
    if project_revision_pointer != revision.id:
        findings.append(
            {
                "severity": "error",
                "code": "project_revision_pointer_mismatch",
                "message": "Project active revision pointer does not match active revision row.",
                "project_pointer": (
                    str(project_revision_pointer) if project_revision_pointer else None
                ),
                "active_revision_id": str(revision.id),
            }
        )


def source_data_conflict_payload(
    duplicate_blocks: list[dict[str, Any]],
    *,
    limit: int,
) -> dict[str, Any]:
    cannot_link_blocks = [
        block
        for block in duplicate_blocks
        if str(block.get("resolution_risk") or "") == "cannot_link_conflict_block"
    ]
    return {
        "cannot_link_conflict_blocks": len(cannot_link_blocks),
        "cannot_link_conflict_entities": sum(
            int(block.get("duplicate_entities") or 0) for block in cannot_link_blocks
        ),
        "cannot_link_conflict_pairs": sum(
            int(block.get("cannot_link_pairs") or 0) for block in cannot_link_blocks
        ),
        "claim_review_actions": sum(
            _claim_review_action_count(block) for block in cannot_link_blocks
        ),
        "top": cannot_link_blocks[:limit],
    }


def _actionable_duplicate_identifier_blocks(
    duplicate_blocks: list[dict[str, Any]],
    *,
    limit: int,
) -> dict[str, Any]:
    actionable = [
        block for block in duplicate_blocks if _is_actionable_duplicate_identifier_block(block)
    ]
    return {
        "actionable_blocks": len(actionable),
        "actionable_entities": sum(
            int(block.get("duplicate_entities") or 0) for block in actionable
        ),
        "top": actionable[:limit],
    }


def _is_actionable_duplicate_identifier_block(block: dict[str, Any]) -> bool:
    risk = str(block.get("resolution_risk") or "")
    composite_status = str(block.get("composite_key_status") or "")
    if risk in ACTIONABLE_DUPLICATE_RISKS:
        return True
    return (
        risk == "contextual_or_composite_identifier"
        and composite_status != "covered_by_unique_composite_key"
    )


def _claim_review_action_count(block: dict[str, Any]) -> int:
    return sum(
        len(sample.get("claim_review_actions") or [])
        for sample in block.get("cannot_link_conflict_samples") or []
        if isinstance(sample, dict)
    )


def _invalid_contracts(
    session: Session,
    project: Project,
    *,
    limit: int,
) -> dict[str, Any]:
    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(
            col(EntityResolutionContract.entity_type_name),
            col(EntityResolutionContract.version).desc(),
            col(EntityResolutionContract.id),
        )
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == project.tenant_id)

    details: list[dict[str, Any]] = []
    invalid_count = 0
    for contract in session.exec(stmt):
        try:
            validate_resolution_contract(
                entity_type_name=contract.entity_type_name,
                hard_identifier_namespaces=contract.hard_identifier_namespaces or [],
                weak_identifier_namespaces=contract.weak_identifier_namespaces or [],
                strategy=contract.strategy,
                qa_sample_size=contract.qa_sample_size,
                identifier_role_config=contract.identifier_role_config or {},
                composite_key_config=contract.composite_key_config or {},
                activation_gate_config=contract.activation_gate_config or {},
            )
        except InvalidResolutionContractError as exc:
            invalid_count += 1
            if len(details) < limit:
                details.append(
                    {
                        "contract_id": str(contract.id),
                        "entity_type": contract.entity_type_name,
                        "version": contract.version,
                        "strategy": contract.strategy,
                        "error": str(exc),
                    }
                )
    return {
        "invalid_contracts": invalid_count,
        "detail_limit": limit,
        "details_truncated": max(invalid_count - len(details), 0),
        "details": details,
    }


def _timed(
    stage_timings_sec: dict[str, float],
    stage_name: str,
    callback: Callable[[], Any],
) -> Any:
    started_at = perf_counter()
    try:
        return callback()
    finally:
        stage_timings_sec[stage_name] = round(perf_counter() - started_at, 6)


__all__ = [
    "active_revision",
    "add_resolution_findings",
    "add_revision_findings",
    "resolution_payload",
    "revision_payload",
]
