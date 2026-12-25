"""Admin API for reviewed contract-backed entity-resolution decisions."""

from __future__ import annotations

import time
import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import Field

from backend.api.admin_entity.human_decision_authority import cannot_link_conflict, person_override
from backend.api.admin_entity.resolution_activation import _activate_decision_revision
from backend.api.admin_entity.resolution_cross_project_review import (
    LinkedResolutionReview,
    accept_cross_project_decision,
)
from backend.api.admin_entity.resolution_review_disclosure import (
    AcceptedResolutionReview,
    CommittedResolutionReview,
    RejectedResolutionReview,
    committed_review_receipt,
)
from backend.api.admin_entity.resolution_run_cross_project import (
    readable_decisions,
    readable_target_projects,
    review_entity_snapshots,
)
from backend.api.admin_entity.resolution_serialization import (
    DecisionAcceptBody,
    DecisionAcceptRead,
    DecisionRejectBody,
    EntityMergeHistoryRead,
    EntityResolutionDecisionRead,
    ManualMergeBody,
    ResolutionDecisionStats,
    _candidates_by_decision,
    _decision_to_read,
    _history_to_read,
    _physical_merge_decision_ids,
)
from backend.api.admin_entity.resolution_specialization import router as specialization_router
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    EntityResolutionDecision,
)
from backend.modules.ontology.cross_project_resolution.decision_guard import (
    is_cross_project_decision,
)
from backend.modules.ontology.identity_resolution.decision_result_access import (
    require_candidate_model_reads,
    require_decision_model_reads,
    require_history_model_reads,
    require_project_decision_model_reads,
)
from backend.modules.ontology.resolution import (
    InvalidResolutionDecisionError,
    ResolutionDecisionNotFoundError,
    accept_decision,
    decision_stats,
    get_decision,
    list_decisions,
    list_merge_history,
    reject_decision,
    supersede_stale_open_decisions,
)
from backend.modules.ontology.resolution.cannot_link_guard import ProtectedCannotLinkError
from backend.modules.ontology.resolution.decision_activation import apply_accepted_decisions
from backend.modules.ontology.resolution.decision_queries import active_run_status_by_type
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch

decisions_router = APIRouter(
    prefix="/admin/entity-resolution-decisions",
    tags=["admin", "ontology"],
)


# The stale-decision sweep re-checks entity liveness across every proposed
# row (a multi-second set-based UPDATE on large queues). Hygiene, not
# correctness: decision mutations run their own guards. Throttle it per
# (tenant, project) so queue page loads stay fast between sweeps.
_SWEEP_INTERVAL_SECONDS = 120.0
_last_sweep_at: dict[tuple[uuid.UUID | None, uuid.UUID], float] = {}


def _sweep_due(tenant_id: uuid.UUID | None, project_id: uuid.UUID) -> bool:
    now = time.monotonic()
    key = (tenant_id, project_id)
    last = _last_sweep_at.get(key)
    if last is not None and now - last < _SWEEP_INTERVAL_SECONDS:
        return False
    _last_sweep_at[key] = now
    return True


def _run_stale_decision_sweep(
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
) -> None:
    with get_session() as session:
        superseded = supersede_stale_open_decisions(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            actor_id=actor_id,
        )
        if superseded:
            session.commit()


@decisions_router.get("", response_model=list[EntityResolutionDecisionRead])
def list_resolution_decisions(
    background_tasks: BackgroundTasks,
    project_id: uuid.UUID = Query(),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    entity_type: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: Annotated[int, Query(ge=0)] = 0,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> list[EntityResolutionDecisionRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        project = verify_project_access(
            session, project_id, user, capability="ontology.identity_resolution.read"
        )
        scoped_tenant_id = project.tenant_id or tenant_id
        if status_filter == "proposed" and _sweep_due(scoped_tenant_id, project_id):
            # Hygiene sweep runs after the response; the list itself already
            # excludes dead-endpoint pairs via the live-entity join.
            background_tasks.add_task(
                _run_stale_decision_sweep,
                scoped_tenant_id,
                project_id,
                parse_actor(user),
            )
        rows = readable_decisions(
            session,
            list_decisions(
                session,
                tenant_id=scoped_tenant_id,
                project_id=project_id,
                status=status_filter,
                entity_type_name=entity_type,
                limit=limit,
                offset=offset,
                readable_target_projects=readable_target_projects(
                    session, project_id=project_id, user=user
                ),
            ),
            user=user,
        )
        require_decision_model_reads(session, rows, user=user)
        candidates = _candidates_by_decision(session, rows)
        require_candidate_model_reads(session, list(candidates.values()), user=user)
        physical_merge_ids = _physical_merge_decision_ids(session, rows)
        live_snapshots = review_entity_snapshots(session, rows)
        response = [
            _decision_to_read(
                row,
                candidates.get(row.id),
                live_snapshots=live_snapshots,
                reversible=(
                    row.status == "accepted"
                    and row.id not in physical_merge_ids
                    and row.resolution_run_id is not None
                    and row.source_entity_id is not None
                    and row.candidate_entity_id is not None
                ),
            )
            for row in rows
        ]
        require_decision_model_reads(session, rows, user=user)
        require_candidate_model_reads(session, list(candidates.values()), user=user)
        return response


@decisions_router.get("/stats", response_model=ResolutionDecisionStats)
def resolution_decision_stats(
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, dict[str, int] | dict[str, str]]:
    """Queue visibility: decision counts by status, proposed pairs and run state by type."""

    tenant_id = get_tenant_id()
    with get_session() as session:
        project = verify_project_access(
            session, project_id, user, capability="ontology.identity_resolution.read"
        )
        scoped_tenant_id = project.tenant_id or tenant_id
        require_project_decision_model_reads(
            session, project_id=project_id, tenant_id=scoped_tenant_id, user=user
        )
        response: dict[str, dict[str, int] | dict[str, str]] = {
            **decision_stats(session, tenant_id=scoped_tenant_id, project_id=project_id),
            "active_runs_by_type": active_run_status_by_type(
                session, tenant_id=scoped_tenant_id, project_id=project_id
            ),
        }
        require_project_decision_model_reads(
            session, project_id=project_id, tenant_id=scoped_tenant_id, user=user
        )
        return response


@decisions_router.get(
    "/{decision_id}/history",
    response_model=list[EntityMergeHistoryRead],
)
def get_decision_history(
    decision_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> list[EntityMergeHistoryRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        decision = session.get(EntityResolutionDecision, decision_id)
        if decision is None or decision.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="resolution decision not found")
        verify_project_access(
            session, decision.project_id, user, capability="ontology.identity_resolution.read"
        )
        require_decision_model_reads(session, [decision], user=user)
        rows = list_merge_history(
            session,
            tenant_id=tenant_id,
            project_id=decision.project_id,
            decision_id=decision_id,
        )
        require_history_model_reads(session, rows, user=user)
        response = [_history_to_read(row) for row in rows]
        require_history_model_reads(session, rows, user=user)
        require_decision_model_reads(session, [decision], user=user)
        return response


@decisions_router.post("/manual-merge", response_model=DecisionAcceptRead)
def manual_merge_entities(
    body: ManualMergeBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> DecisionAcceptRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(
            session, body.project_id, user, capability="ontology.identity_resolution.read"
        )
        scoped_tenant_id = project.tenant_id or tenant_id
        keeper = session.get(Entity, body.keeper_entity_id)
        duplicate = session.get(Entity, body.duplicate_entity_id)
        for entity in (keeper, duplicate):
            if (
                entity is None
                or entity.project_id != project.id
                or entity.tenant_id != scoped_tenant_id
            ):
                raise HTTPException(status_code=404, detail="entity not found")
        if keeper is None or duplicate is None:
            raise HTTPException(status_code=404, detail="entity not found")
        override = person_override(
            user,
            actor_id=actor_id,
            decision_ids=body.override_cannot_link_decision_ids,
            note=body.note,
        )
        try:
            batch = merge_entity_batch(
                session,
                project_id=project.id,
                tenant_id=scoped_tenant_id,
                keeper_entity_id=keeper.id,
                duplicate_entity_ids=[duplicate.id],
                actor_id=actor_id,
                canonical_name=None,
                note=body.note,
                override=override,
            )
            result = batch.merges[0]
        except ProtectedCannotLinkError as exc:
            raise cannot_link_conflict(exc) from exc
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(result.decision)
        session.refresh(result.merge_history)
        session.refresh(result.keeper)
        require_decision_model_reads(session, [result.decision], user=user)
        response = DecisionAcceptRead(
            decision=_decision_to_read(result.decision),
            merge_history=_history_to_read(result.merge_history),
            keeper_entity_id=result.keeper.id,
            retired_entity_id=result.retired_entity_id,
        )
        require_decision_model_reads(session, [result.decision], user=user)
        return response


def decided_via_key_name(user: AuthUser) -> str | None:
    """Name the API key an agent used to decide for ``user``, if one did.

    The MCP connector authenticates with a key issued to the person and named
    after the client ("MCP: Claude"), so the key's name is the agent. A browser
    session carries no key: the person decided themselves.
    """

    return user.api_key_name[:160] if user.api_key_name else None


@decisions_router.post(
    "/{decision_id}/reject",
    response_model=Annotated[
        RejectedResolutionReview | CommittedResolutionReview, Field(discriminator="type")
    ],
)
def reject_resolution_decision(
    decision_id: uuid.UUID,
    body: DecisionRejectBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> RejectedResolutionReview | CommittedResolutionReview:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            include_all_tenants = tenant_id is None
            existing = get_decision(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                include_all_tenants=include_all_tenants,
            )
            effective_tenant_id = existing.tenant_id if include_all_tenants else tenant_id
            verify_project_access(
                session, existing.project_id, user, capability="ontology.identity_resolution.read"
            )
            require_decision_model_reads(session, [existing], user=user)
            if not readable_decisions(session, [existing], user=user):
                raise ResolutionDecisionNotFoundError("resolution decision not found")
            row = reject_decision(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=body.note,
                include_all_tenants=include_all_tenants,
                decided_via=decided_via_key_name(user),
            )
            # A cross-project pair is never in this project's identity graph.
            if not is_cross_project_decision(row):
                _activate_decision_revision(
                    session,
                    tenant_id=effective_tenant_id,
                    project_id=row.project_id,
                    decision_id=row.id,
                    actor_id=actor_id,
                    label=f"Rejected resolution decision {row.id}",
                )
        except ResolutionDecisionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        receipt = committed_review_receipt(session, row, user=user, action="reject")
        if receipt is not None:
            return receipt
        response = RejectedResolutionReview(
            **_decision_to_read(
                row, live_snapshots=review_entity_snapshots(session, [row])
            ).model_dump(),
            type="review_result",
        )
        receipt = committed_review_receipt(session, row, user=user, action="reject")
        if receipt is not None:
            return receipt
        return response


@decisions_router.post(
    "/{decision_id}/accept",
    response_model=Annotated[
        AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview,
        Field(discriminator="type"),
    ],
)
def accept_resolution_decision(
    decision_id: uuid.UUID,
    body: DecisionAcceptBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview:
    """Accept a proposed decision: merge the pair, or link it when it spans two projects."""
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            include_all_tenants = tenant_id is None
            existing = get_decision(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                include_all_tenants=include_all_tenants,
            )
            effective_tenant_id = existing.tenant_id if include_all_tenants else tenant_id
            verify_project_access(
                session, existing.project_id, user, capability="ontology.identity_resolution.read"
            )
            require_decision_model_reads(session, [existing], user=user)
            if is_cross_project_decision(existing):
                return accept_cross_project_decision(
                    session,
                    decision=existing,
                    body=body,
                    user=user,
                    actor_id=actor_id,
                    decided_via=decided_via_key_name(user),
                )
            result = accept_decision(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                keeper_entity_id=body.keeper_entity_id,
                actor_id=actor_id,
                note=body.note,
                canonical_name=body.canonical_name,
                include_all_tenants=include_all_tenants,
                decided_via=decided_via_key_name(user),
            )
            apply_accepted_decisions(
                session,
                tenant_id=effective_tenant_id,
                project_id=result.decision.project_id,
                decision_ids=[result.decision.id],
                actor_id=actor_id,
                label=f"Accepted resolution decision {result.decision.id}",
            )
        except ResolutionDecisionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ProtectedCannotLinkError as exc:
            raise cannot_link_conflict(exc) from exc
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(result.decision)
        session.refresh(result.merge_history)
        session.refresh(result.keeper)
        receipt = committed_review_receipt(session, result.decision, user=user, action="accept")
        if receipt is not None:
            return receipt
        response = AcceptedResolutionReview(
            type="review_result",
            decision=_decision_to_read(result.decision),
            merge_history=_history_to_read(result.merge_history),
            keeper_entity_id=result.keeper.id,
            retired_entity_id=result.retired_entity_id,
        )
        receipt = committed_review_receipt(session, result.decision, user=user, action="accept")
        if receipt is not None:
            return receipt
        return response


decisions_router.include_router(specialization_router)
