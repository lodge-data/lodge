"""Repair legacy document projection runs blocked on manual ER review."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

from backend.models.projects.projects import Project

LEGACY_DOCUMENT_REVIEW_FAILURE = "Entity resolution candidate needs review"


def legacy_document_review_projection_repair_plan(
    session: Session,
    *,
    project: Project,
    limit: int = 20,
) -> dict[str, Any]:
    """Return latest legacy review-blocked document projection runs that are repairable."""

    params = _params(project, limit=limit)
    summary = session.execute(text(_eligible_cte() + _summary_sql()), params).mappings().one()
    samples = session.execute(text(_eligible_cte() + _samples_sql()), params).mappings().all()
    return {
        "summary": dict(summary),
        "samples": [dict(row) for row in samples],
    }


def repair_legacy_document_review_projection_blocks(
    session: Session,
    *,
    project: Project,
    limit: int | None = None,
) -> dict[str, Any]:
    """Mark contract-governed legacy review blocks as completed and supersede stale proposals."""

    params = _params(project, limit=limit)
    before = legacy_document_review_projection_repair_plan(
        session,
        project=project,
        limit=limit or 20,
    )
    decision_result = session.execute(text(_eligible_cte() + _supersede_decisions_sql()), params)
    run_result = session.execute(text(_eligible_cte() + _complete_runs_sql()), params)
    session.flush()
    return {
        "eligible_runs": int(before["summary"].get("eligible_runs") or 0),
        "decisions_superseded": _rowcount(decision_result),
        "projection_runs_completed": _rowcount(run_result),
        "samples": before["samples"],
    }


def _params(project: Project, *, limit: int | None) -> dict[str, Any]:
    return {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "limit": limit,
        "failure_summary": LEGACY_DOCUMENT_REVIEW_FAILURE,
    }


def _rowcount(result: Any) -> int:
    if isinstance(result, CursorResult):
        return int(result.rowcount or 0)
    return 0


def _eligible_cte() -> str:
    return """
    WITH latest AS (
        SELECT DISTINCT ON (
            run.source_asset_kind,
            run.source_asset_id,
            run.projector_id,
            run.write_scope
        )
            run.*
        FROM ontology_projection_runs run
        WHERE run.project_id = :project_id
          AND run.tenant_id IS NOT DISTINCT FROM :tenant_id
        ORDER BY
            run.source_asset_kind,
            run.source_asset_id,
            run.projector_id,
            run.write_scope,
            run.created_at DESC,
            run.id DESC
    ),
    review_blocked AS (
        SELECT
            latest.*,
            latest.metadata_json->'resolution'->>'decision_id' AS decision_id_text,
            latest.metadata_json->'resolution' AS resolution
        FROM latest
        WHERE latest.source_asset_kind = 'document'
          AND latest.status = 'blocked'
          AND latest.failure_summary = :failure_summary
          AND latest.projector_id LIKE 'document_entity_projector:%'
    ),
    eligible AS (
        SELECT
            review_blocked.id,
            decisions.id AS decision_id,
            review_blocked.source_asset_id,
            review_blocked.projector_id,
            review_blocked.write_scope,
            review_blocked.resolution->>'entity_type' AS entity_type,
            decisions.status AS decision_status,
            decisions.source_kind AS decision_source_kind,
            contracts.id AS contract_id,
            contracts.version AS contract_version,
            contracts.strategy AS contract_strategy,
            CASE
                WHEN decisions.status IN ('accepted', 'rejected', 'superseded')
                    THEN 'decision_already_terminal'
                ELSE 'contract_deferred_exact_direct_candidate'
            END AS repair_reason
        FROM review_blocked
        JOIN entity_resolution_contracts contracts
          ON contracts.project_id = review_blocked.project_id
         AND contracts.tenant_id IS NOT DISTINCT FROM review_blocked.tenant_id
         AND contracts.entity_type_name = review_blocked.resolution->>'entity_type'
         AND contracts.enabled IS TRUE
        LEFT JOIN entity_resolution_decisions decisions
          ON decisions.id::text = review_blocked.decision_id_text
         AND decisions.project_id = review_blocked.project_id
         AND decisions.tenant_id IS NOT DISTINCT FROM review_blocked.tenant_id
        WHERE decisions.status IN ('accepted', 'rejected', 'superseded')
           OR (
                decisions.status = 'proposed'
            AND review_blocked.resolution->>'direct_candidate_count' = '1'
            AND review_blocked.resolution->>'semantic_candidate_count' = '0'
            AND jsonb_array_length(coalesce(review_blocked.resolution->'candidates', '[]')) = 1
            AND review_blocked.resolution->'candidates'->0->>'source' = 'direct'
            AND review_blocked.resolution->'candidates'->0->>'match_kind'
                = 'direct_name_or_alias'
            AND review_blocked.resolution->'candidates'->0->>'score' = '1.0'
           )
    )
    """


def _summary_sql() -> str:
    return """
    SELECT
        count(*)::bigint AS eligible_runs,
        count(*) FILTER (
            WHERE repair_reason = 'decision_already_terminal'
        )::bigint AS terminal_decision_runs,
        count(*) FILTER (
            WHERE repair_reason = 'contract_deferred_exact_direct_candidate'
        )::bigint AS exact_direct_candidate_runs,
        count(DISTINCT source_asset_id)::bigint AS source_assets
    FROM eligible
    """


def _samples_sql() -> str:
    return """
    SELECT
        id,
        source_asset_id,
        projector_id,
        write_scope,
        entity_type,
        decision_id,
        decision_status,
        decision_source_kind,
        contract_id,
        contract_version,
        contract_strategy,
        repair_reason
    FROM eligible
    ORDER BY repair_reason ASC, id ASC
    LIMIT coalesce(:limit, 20)
    """


def _supersede_decisions_sql() -> str:
    return """
    UPDATE entity_resolution_decisions decisions
    SET
        status = 'superseded',
        decided_at = now(),
        decision_note = 'Superseded by contract-backed document projection repair.'
    FROM eligible
    WHERE decisions.id = eligible.decision_id
      AND decisions.status = 'proposed'
      AND eligible.repair_reason = 'contract_deferred_exact_direct_candidate'
    """


def _complete_runs_sql() -> str:
    return """
    UPDATE ontology_projection_runs runs
    SET
        status = 'completed',
        failure_summary = NULL,
        completed_at = coalesce(runs.completed_at, now()),
        stage_statuses = jsonb_set(
            jsonb_set(
                runs.stage_statuses,
                '{entity_resolution,status}',
                '"completed"',
                true
            ),
            '{review_decisions,status}',
            '"completed"',
            true
        ),
        metadata_json = jsonb_set(
            runs.metadata_json,
            '{legacy_review_repair}',
            jsonb_build_object(
                'repair_reason', eligible.repair_reason,
                'contract_id', eligible.contract_id,
                'contract_version', eligible.contract_version,
                'contract_strategy', eligible.contract_strategy
            ),
            true
        )
    FROM eligible
    WHERE runs.id = eligible.id
    """


__all__ = [
    "LEGACY_DOCUMENT_REVIEW_FAILURE",
    "legacy_document_review_projection_repair_plan",
    "repair_legacy_document_review_projection_blocks",
]
