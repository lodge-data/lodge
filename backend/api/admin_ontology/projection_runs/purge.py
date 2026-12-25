"""Purge preview and destructive cleanup routes for projection runs.

Three routes: per-run output purge preview, per-run output purge, and the
project-scoped ``purge-history`` retention purge over the run rows
themselves (same newest-run-per-asset guard as the scheduled
``ontology_history_purge_daily`` task). Pure query helpers for the
output-purge scope live in ``purge_queries.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session

from backend.api.admin_ontology.projection_runs.common import (
    as_utc,
    projection_run_or_404,
    resolve_purge_scope,
)
from backend.api.admin_ontology.projection_runs.contracts import (
    ProjectionRunPurgeCountsRead,
    ProjectionRunPurgeHistoryRead,
    ProjectionRunPurgeHistoryRequest,
    ProjectionRunPurgePreviewRead,
    ProjectionRunPurgeRequest,
    ProjectionRunPurgeResultRead,
    ProjectionRunPurgeScopeRequest,
)
from backend.api.admin_ontology.projection_runs.purge_queries import (
    direct_purgeable_relationships,
    property_provenance_count,
    property_provenance_rows,
    proposal_count,
    proposal_rows_for_scope,
    purgeable_relationship_count,
    relationship_contribution_count,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.core.ops.tasks.retention.ontology_history import (
    PROJECTION_RUN_PURGEABLE_STATUSES,
    purge_projection_run_history,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.ontology.projection.contract import REVIEW_STATUS_SUPERSEDED
from backend.modules.ontology.projection.stamping import stamp_projection_run_counts
from backend.modules.ontology.relationship_contributions.service import (
    delete_stale_relationship_contributions,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    tabular_mapping_id_from_entity_projector,
)


def register_projection_run_purge_routes(router: APIRouter) -> None:
    router.add_api_route(
        "/{run_id}/purge-preview",
        preview_projection_run_purge,
        methods=["POST"],
        response_model=ProjectionRunPurgePreviewRead,
    )
    router.add_api_route(
        "/{run_id}/purge",
        purge_projection_run_outputs,
        methods=["POST"],
        response_model=ProjectionRunPurgeResultRead,
    )
    router.add_api_route(
        "/purge-history",
        purge_projection_run_history_endpoint,
        methods=["POST"],
        response_model=ProjectionRunPurgeHistoryRead,
    )


def preview_projection_run_purge(
    run_id: uuid.UUID,
    body: ProjectionRunPurgeScopeRequest | None = None,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ProjectionRunPurgePreviewRead:
    """Preview destructive cleanup for one projected output scope."""

    tenant_id = get_tenant_id()
    with get_session() as session:
        run = projection_run_or_404(session, run_id=run_id, tenant_id=tenant_id, user=user)
        projector_id, write_scope = resolve_purge_scope(run, body)
        reject_mapping_owned_projection_purge(projector_id)
        return purge_preview(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
        )


def purge_projection_run_outputs(
    run_id: uuid.UUID,
    body: ProjectionRunPurgeRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ProjectionRunPurgeResultRead:
    """Purge relationship/proposal outputs created by one projection scope."""

    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        run = projection_run_or_404(session, run_id=run_id, tenant_id=tenant_id, user=user)
        projector_id, write_scope = resolve_purge_scope(run, body)
        reject_mapping_owned_projection_purge(projector_id)
        if body.confirm_write_scope != write_scope:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="confirm_write_scope must exactly match the selected write scope",
            )
        result = purge_projection_scope(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
            actor_id=actor_id,
        )
        # Re-stamp the run's denormalized counts so the lean list never
        # advertises outputs this purge just removed.
        stamp_projection_run_counts(session, run)
        record_event(
            session=session,
            event_type="admin.ontology_projection_run.purge_outputs",
            actor=user,
            outcome="success",
            target_type="ontology_projection_run",
            target_id=str(run.id),
            details={
                "project_id": str(run.project_id),
                "projector_id": projector_id,
                "write_scope": write_scope,
                "counts": result.counts.model_dump(),
            },
        )
        session.commit()
        return result


def reject_mapping_owned_projection_purge(projector_id: str) -> None:
    """Keep tabular entity cleanup on its complete mapping-owned boundary."""

    if tabular_mapping_id_from_entity_projector(projector_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Tabular entity outputs are mapping-owned. Use the mapping purge preview "
                "so entities, relationships, and provenance are counted together."
            ),
        )


def purge_projection_run_history_endpoint(
    body: ProjectionRunPurgeHistoryRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ProjectionRunPurgeHistoryRead:
    """Purge a project's aged projection-run rows (retention, not outputs).

    Applies the same newest-run-per-asset guard as the scheduled purge:
    the most recent run per (source asset, projector) always survives so
    completeness keeps its latest-run-per-asset read. ``dry_run``
    returns the would-delete count without deleting anything.
    """

    cutoff = resolve_purge_history_cutoff(body)
    statuses = validate_purge_history_statuses(body.statuses)
    tenant_id = get_tenant_id()
    with get_session() as session:
        project = verify_project_access(
            session, body.project_id, user, capability="ontology.build.read"
        )
        if tenant_id is not None and project.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="Project not found")
        deleted = purge_projection_run_history(
            session,
            cutoff=cutoff,
            statuses=statuses,
            project_id=project.id,
            tenant_id=project.tenant_id,
            dry_run=body.dry_run,
        )
        if not body.dry_run:
            record_event(
                session=session,
                event_type="admin.ontology_projection_run.purge_history",
                actor=user,
                outcome="success",
                target_type="project",
                target_id=str(project.id),
                details={
                    "project_id": str(project.id),
                    "cutoff": cutoff.isoformat(),
                    "statuses": statuses,
                    "deleted": deleted,
                },
            )
            session.commit()
        return ProjectionRunPurgeHistoryRead(deleted=deleted, cutoff=cutoff)


def resolve_purge_history_cutoff(body: ProjectionRunPurgeHistoryRequest) -> datetime:
    """Resolve the cutoff from exactly one of older_than_days/before."""
    if (body.older_than_days is None) == (body.before is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="provide exactly one of older_than_days or before",
        )
    if body.before is not None:
        return as_utc(body.before)
    assert body.older_than_days is not None  # guaranteed by the check above
    return datetime.now(timezone.utc) - timedelta(days=body.older_than_days)


def validate_purge_history_statuses(statuses: list[str] | None) -> list[str] | None:
    if statuses is None:
        return None
    cleaned = [value.strip() for value in statuses if value.strip()]
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="statuses must be non-empty when provided",
        )
    unknown = sorted(set(cleaned) - PROJECTION_RUN_PURGEABLE_STATUSES)
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"unknown statuses {unknown}; expected a subset of "
                f"{sorted(PROJECTION_RUN_PURGEABLE_STATUSES)}"
            ),
        )
    return cleaned


def purge_preview(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
) -> ProjectionRunPurgePreviewRead:
    counts = ProjectionRunPurgeCountsRead(
        relationship_contributions=relationship_contribution_count(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
        ),
        canonical_relationships=purgeable_relationship_count(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
        ),
        property_provenance=property_provenance_count(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
        ),
        graph_fact_proposals_superseded=proposal_count(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
            protected=False,
        ),
        graph_fact_proposals_protected=proposal_count(
            session,
            run=run,
            projector_id=projector_id,
            write_scope=write_scope,
            protected=True,
        ),
    )
    warnings: list[str] = []
    if counts.graph_fact_proposals_protected:
        warnings.append(
            "Manual graph fact assertions in this scope are protected and will not be purged."
        )
    if counts.canonical_relationships < counts.relationship_contributions:
        warnings.append(
            "Some relationship contributions support relationships that also have other active "
            "evidence; only the scoped contributions will be removed."
        )
    return ProjectionRunPurgePreviewRead(
        run_id=run.id,
        project_id=run.project_id,
        projector_id=projector_id,
        write_scope=write_scope,
        counts=counts,
        warnings=warnings,
    )


def purge_projection_scope(
    session: Session,
    *,
    run: OntologyProjectionRun,
    projector_id: str,
    write_scope: str,
    actor_id: uuid.UUID | None,
) -> ProjectionRunPurgeResultRead:
    preview = purge_preview(
        session,
        run=run,
        projector_id=projector_id,
        write_scope=write_scope,
    )
    _deleted_contributions, deleted_relationships = delete_stale_relationship_contributions(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        projector_id=projector_id,
        write_scope=write_scope,
        active_contribution_keys=(),
    )
    direct_relationships = direct_purgeable_relationships(
        session,
        run=run,
        projector_id=projector_id,
        write_scope=write_scope,
    )
    for relationship in direct_relationships:
        session.delete(relationship)
    if direct_relationships:
        session.flush()
    property_rows = property_provenance_rows(
        session,
        run=run,
        projector_id=projector_id,
        write_scope=write_scope,
    )
    for row in property_rows:
        session.delete(row)
    proposal_rows = proposal_rows_for_scope(
        session,
        run=run,
        projector_id=projector_id,
        write_scope=write_scope,
        protected=False,
    )
    for proposal in proposal_rows:
        proposal.status = REVIEW_STATUS_SUPERSEDED
        proposal.protected = False
        proposal.decided_by = actor_id
        proposal.decided_at = datetime.now(timezone.utc)
        proposal.decision_note = "Purged projected outputs for this ontology projection scope."
        proposal.relationship_id = None
        proposal.relationship_contribution_id = None
        session.add(proposal)
    if property_rows or proposal_rows:
        session.flush()
    counts = ProjectionRunPurgeCountsRead(
        # The compatibility release may dual-write one logical assertion to
        # both physical ledgers. Report the same logical count as preview.
        relationship_contributions=preview.counts.relationship_contributions,
        canonical_relationships=deleted_relationships + len(direct_relationships),
        property_provenance=len(property_rows),
        graph_fact_proposals_superseded=len(proposal_rows),
        graph_fact_proposals_protected=preview.counts.graph_fact_proposals_protected,
    )
    return ProjectionRunPurgeResultRead(
        run_id=run.id,
        project_id=run.project_id,
        projector_id=projector_id,
        write_scope=write_scope,
        counts=counts,
        warnings=preview.warnings,
    )
