"""Retire review proposals a newer completed resolution run no longer produces."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.api.response_docs import OpenResponse
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.decision_result_access import (
    require_decision_model_reads,
)
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
)
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.unrefreshed_proposals import (
    preview_unrefreshed_proposals,
    supersede_unrefreshed_proposals,
)
from backend.modules.project_branches.scope_refusals import (
    cross_scope_write_detail,
    main_row_hidden_from_branch,
)

router = APIRouter(
    prefix="/admin/entity-resolution-decisions",
    tags=["admin", "ontology"],
)


class SupersedeUnrefreshedBody(BaseModel):
    run_id: uuid.UUID = Field(
        description="A completed root resolution run. Open proposals of its type it did not "
        "refresh are retired."
    )
    dry_run: bool = Field(
        default=True,
        description="Report what would be retired without changing anything.",
    )


class UnrefreshedProposalSample(BaseModel):
    id: uuid.UUID
    source_name: str | None
    candidate_name: str | None
    predicted_outcome: str | None


class SupersedeUnrefreshedRead(OpenResponse):
    dry_run: bool
    count: int = Field(description="Proposals retired, or that would be on a dry run.")
    sample: list[UnrefreshedProposalSample]


def _sample(row: EntityResolutionDecision) -> UnrefreshedProposalSample:
    return UnrefreshedProposalSample(
        id=row.id,
        source_name=(row.source_entity_snapshot or {}).get("canonical_name"),
        candidate_name=(row.candidate_entity_snapshot or {}).get("canonical_name"),
        predicted_outcome=row.predicted_outcome,
    )


@router.post("/supersede-unrefreshed", response_model=SupersedeUnrefreshedRead)
def supersede_unrefreshed_resolution_proposals(
    body: SupersedeUnrefreshedBody,
    user: AuthUser = Depends(get_current_user),
) -> SupersedeUnrefreshedRead:
    """Retire open review proposals that a newer completed run did not refresh.

    Superseding records no verdict: the pair is not rejected and a later run
    that reaches it proposes it again. Protected decisions are never touched.
    """

    tenant_id = get_tenant_id()
    with get_session() as session:
        run = session.get(EntityResolutionRun, body.run_id) or main_row_hidden_from_branch(
            session, EntityResolutionRun, body.run_id
        )
        if run is None:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        verify_project_capability(
            session, run.project_id, user, "ontology.identity_resolution.configure"
        )
        project = verify_project_access(session, run.project_id, user)
        if run.tenant_id != (project.tenant_id or tenant_id):
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        refusal = cross_scope_write_detail(
            run, noun="entity resolution run", action="retire its stale proposals"
        )
        if refusal is not None:
            raise HTTPException(status_code=409, detail=refusal)
        require_resolution_run_model_reads(session, [run], user=user)
        try:
            preview = preview_unrefreshed_proposals(session, run=run)
            require_decision_model_reads(session, preview.sample, user=user)
            if body.dry_run:
                count = preview.count
            else:
                count = supersede_unrefreshed_proposals(
                    session, run=run, actor_id=parse_actor(user)
                )
                session.commit()
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        require_decision_model_reads(session, preview.sample, user=user)
        response = SupersedeUnrefreshedRead(
            dry_run=body.dry_run,
            count=count,
            sample=[_sample(row) for row in preview.sample],
        )
        require_decision_model_reads(session, preview.sample, user=user)
        require_resolution_run_model_reads(session, [run], user=user)
        return response
