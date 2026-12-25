"""Transform approval workflow API.

Pinning a specific :class:`AssetVersion` of a transform as the
project's "production" version. Endpoints:

- ``POST   /api/transforms/{tid}/approval-proposals``
  — author proposes a version. Body: ``{version_id, reason?}``.
  409 if a pending proposal already exists; 422 if ``version_id``
  doesn't reference an :class:`AssetVersion` belonging to this
  transform.

- ``GET    /api/transforms/{tid}/approval-proposals?status_filter=``
  — list proposals (newest first). Filter optional.

- ``GET    /api/transforms/{tid}/approval-proposals/{pid}``
  — read one proposal.

- ``POST   /api/transforms/{tid}/approval-proposals/{pid}/approve``
  — requires ``transform.approve``. Body: ``{note?}``. Stamps the parent transform's
  ``published_version_id`` / ``published_at`` / ``published_by``
  and emits ``transform.approval.approved``.

- ``POST   /api/transforms/{tid}/approval-proposals/{pid}/deny``
  — requires ``transform.approve``. Body: ``{note?}``. Emits
  ``transform.approval.denied``.

Authorization:

- Proposing / reading / listing: any member with
  :func:`verify_project_access`.
- Deciding (approve / deny): gated on ``transform.approve``. **The proposer cannot
  also be the decider** — self-approve subverts the workflow's
  separation-of-duties guarantee. We return 403 with a clear
  message rather than 404 here because the caller has otherwise-
  legitimate access; misleading them with a 404 wastes admin
  time.

Cross-asset URL-swap defense: every endpoint that accepts both
``transform_id`` and ``proposal_id`` re-checks the proposal's
``transform_id`` against the path component. A proposal id from
transform A pasted into transform B's URL returns 404, never
silently surfaces.

The proposed-version cross-asset check (an ``asset_versions``
row whose ``asset_kind != 'transform'`` or ``asset_id !=
transform.id``) returns 422 with a sanitized message — same
posture the transform restore endpoint uses.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_capability,
)
from backend.api.transforms.helpers import verify_transform_access
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.models.assets.versions import AssetVersion
from backend.models.base import utcnow
from backend.models.transforms import Transform
from backend.models.transforms.approvals import (
    TransformApprovalDecisionBody,
    TransformApprovalProposal,
    TransformApprovalProposalCreate,
    TransformApprovalProposalRead,
)
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/transforms", tags=["transforms", "approvals"])


_VALID_STATUSES = ("pending", "approved", "denied")


def _verify_transform_access(
    session,
    transform_id: uuid.UUID,
    user: AuthUser,
) -> Transform:
    transform = session.get(Transform, transform_id)
    if transform is None:
        raise HTTPException(status_code=404, detail="Transform not found")
    verify_transform_access(session, transform, user, "asset.read.metadata")
    return transform


def _load_proposal_or_404(
    session,
    transform_id: uuid.UUID,
    proposal_id: uuid.UUID,
) -> TransformApprovalProposal:
    proposal = session.exec(
        select(TransformApprovalProposal).where(
            TransformApprovalProposal.id == proposal_id,
            exact_branch_scope_clause(TransformApprovalProposal),
        )
    ).one_or_none()
    if proposal is None or proposal.transform_id != transform_id:
        # Cross-transform URL-swap returns 404 (anti-enumeration).
        raise HTTPException(status_code=404, detail="Approval proposal not found")
    return proposal


def _resolve_proposal_version(
    session,
    transform_id: uuid.UUID,
    version_id: uuid.UUID,
) -> AssetVersion:
    """Fetch the AssetVersion + cross-check it belongs to this
    transform. 422 with a sanitized message on any divergence —
    the version must EXIST, be of asset_kind transform, and have
    asset_id == this transform.

    Same cross-asset guard the transform restore endpoint uses.
    """
    version = session.get(AssetVersion, version_id)
    if (
        version is None
        or version.asset_kind != AssetKind.TRANSFORM.value
        or version.asset_id != transform_id
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="version_id does not reference a version of this transform",
        )
    return version


@router.post(
    "/{transform_id}/approval-proposals",
    response_model=TransformApprovalProposalRead,
    status_code=status.HTTP_201_CREATED,
)
def create_approval_proposal(
    transform_id: uuid.UUID,
    body: TransformApprovalProposalCreate,
    user: AuthUser = Depends(get_current_user),
) -> TransformApprovalProposalRead:
    """Propose a transform version for production approval.

    409 if a pending proposal already exists on this transform —
    the partial unique index in 0093 enforces "one pending at a
    time" at the DB level; we surface a clean 409 rather than a
    500 from the constraint violation.
    """
    with get_session() as session:
        transform = _verify_transform_access(session, transform_id, user)
        verify_project_capability(
            session,
            transform.project_id,
            user,
            "transform.write",
            detail="Transform not found",
        )
        version = _resolve_proposal_version(session, transform.id, body.version_id)
        actor_id = parse_actor(user)

        proposal = TransformApprovalProposal(
            transform_id=transform.id,
            project_id=transform.project_id,
            project_branch_id=current_project_branch_id(),
            version_id=version.id,
            version_number=version.version_number,
            status="pending",
            proposed_by=actor_id,
            proposed_at=utcnow(),
            reason=body.reason,
        )
        session.add(proposal)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "A pending approval proposal already exists for this "
                    "transform. Wait for a decision on the prior proposal "
                    "(or ask an admin to deny it) before submitting a new "
                    "one."
                ),
            ) from exc

        publish_and_persist(
            session,
            build_domain_event(
                verb="transform.approval.proposed",
                actor_id=actor_id,
                project_id=transform.project_id,
                asset_kind=AssetKind.TRANSFORM.value,
                asset_id=transform.id,
                payload={
                    "proposal_id": str(proposal.id),
                    "version_id": str(version.id),
                    "version_number": int(version.version_number),
                },
            ),
        )
        session.commit()
        session.refresh(proposal)
        logger.info(
            "Transform approval proposed: id=%s transform=%s version=%s actor=%s",
            proposal.id,
            transform.id,
            version.id,
            actor_id,
        )
        return TransformApprovalProposalRead.model_validate(proposal)


@router.get(
    "/{transform_id}/approval-proposals",
    response_model=list[TransformApprovalProposalRead],
)
def list_approval_proposals(
    transform_id: uuid.UUID,
    status_filter: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[TransformApprovalProposalRead]:
    """List approval proposals on a transform, newest-first.

    Pagination caps at 200 per page. Without a limit, a
    long-lived transform that cycles propose→deny across many
    edits could ship thousands of rows in one shot — the
    workflow is designed for repeat use, so the row count
    grows with project history. The 200 cap keeps any single
    response bounded; clients that need more page through
    ``offset``.
    """
    if status_filter is not None and status_filter not in _VALID_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(f"status_filter must be one of: {', '.join(_VALID_STATUSES)}"),
        )
    with get_session() as session:
        _verify_transform_access(session, transform_id, user)
        stmt = select(TransformApprovalProposal).where(
            TransformApprovalProposal.transform_id == transform_id,
            exact_branch_scope_clause(TransformApprovalProposal),
        )
        if status_filter is not None:
            stmt = stmt.where(TransformApprovalProposal.status == status_filter)
        stmt = (
            stmt.order_by(col(TransformApprovalProposal.created_at).desc())
            .offset(offset)
            .limit(limit)
        )
        rows = list(session.scalars(stmt))
        return [TransformApprovalProposalRead.model_validate(r) for r in rows]


@router.get(
    "/{transform_id}/approval-proposals/{proposal_id}",
    response_model=TransformApprovalProposalRead,
)
def read_approval_proposal(
    transform_id: uuid.UUID,
    proposal_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> TransformApprovalProposalRead:
    with get_session() as session:
        _verify_transform_access(session, transform_id, user)
        proposal = _load_proposal_or_404(session, transform_id, proposal_id)
        return TransformApprovalProposalRead.model_validate(proposal)


def _decide_common(
    session,
    transform_id: uuid.UUID,
    proposal_id: uuid.UUID,
    user: AuthUser,
) -> tuple[Transform, TransformApprovalProposal, uuid.UUID]:
    """Shared capability gate + state-machine guard for approve/deny.

    Access check FIRST, capability check second — a non-member of
    the project must get 404, not 403, so the response can't be
    used as an existence oracle for transforms in other
    projects (the "not authorized" 403 would otherwise confirm
    the transform_id is real).
    """
    transform = _verify_transform_access(session, transform_id, user)
    verify_project_capability(
        session,
        transform.project_id,
        user,
        "transform.approve",
        detail="Approval proposal not found",
    )
    proposal = _load_proposal_or_404(session, transform_id, proposal_id)
    if proposal.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"Proposal is already {proposal.status}; repeat decisions are not allowed."),
        )
    actor_id = parse_actor(user)
    # Self-approve forbidden — separation-of-duties is the
    # whole point of an approval workflow. proposed_by may be
    # NULL if the proposer was deleted (ON DELETE SET NULL on
    # the FK); in that case there's no "self" to compare
    # against and self-approve is impossible anyway.
    if proposal.proposed_by is not None and proposal.proposed_by == actor_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=("You cannot decide your own approval proposal. Ask another admin to review."),
        )
    return transform, proposal, actor_id


@router.post(
    "/{transform_id}/approval-proposals/{proposal_id}/approve",
    response_model=TransformApprovalProposalRead,
)
def approve_approval_proposal(
    transform_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: TransformApprovalDecisionBody,
    user: AuthUser = Depends(get_current_user),
) -> TransformApprovalProposalRead:
    """Approve a pending proposal — pins the proposed version
    as the transform's production version."""
    with get_session() as session:
        transform, proposal, actor_id = _decide_common(session, transform_id, proposal_id, user)
        now = utcnow()

        # Pin the version onto the parent transform. Even if the
        # FK was NULLed by a version delete since the proposal
        # was filed, we still need a real version_id for the
        # transform; if the version is gone, refuse the approval
        # rather than land a NULL pin.
        if proposal.version_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The proposed version no longer exists; cannot approve. "
                    "Deny this proposal and submit a new one against an "
                    "extant version."
                ),
            )

        proposal.status = "approved"
        proposal.decided_by = actor_id
        proposal.decided_at = now
        proposal.decision_note = body.note
        session.add(proposal)

        transform.published_version_id = proposal.version_id
        transform.published_at = now
        transform.published_by = actor_id
        session.add(transform)

        publish_and_persist(
            session,
            build_domain_event(
                verb="transform.approval.approved",
                actor_id=actor_id,
                project_id=transform.project_id,
                asset_kind=AssetKind.TRANSFORM.value,
                asset_id=transform.id,
                payload={
                    "proposal_id": str(proposal.id),
                    "version_id": str(proposal.version_id),
                    "version_number": int(proposal.version_number),
                    "proposer_id": (
                        str(proposal.proposed_by) if proposal.proposed_by is not None else None
                    ),
                },
            ),
        )
        session.commit()
        session.refresh(proposal)
        logger.info(
            "Transform approval approved: id=%s transform=%s version=%s decider=%s",
            proposal.id,
            transform.id,
            proposal.version_id,
            actor_id,
        )
        return TransformApprovalProposalRead.model_validate(proposal)


@router.post(
    "/{transform_id}/approval-proposals/{proposal_id}/deny",
    response_model=TransformApprovalProposalRead,
)
def deny_approval_proposal(
    transform_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: TransformApprovalDecisionBody,
    user: AuthUser = Depends(get_current_user),
) -> TransformApprovalProposalRead:
    """Deny a pending proposal."""
    with get_session() as session:
        transform, proposal, actor_id = _decide_common(session, transform_id, proposal_id, user)
        proposal.status = "denied"
        proposal.decided_by = actor_id
        proposal.decided_at = utcnow()
        proposal.decision_note = body.note
        session.add(proposal)
        publish_and_persist(
            session,
            build_domain_event(
                verb="transform.approval.denied",
                actor_id=actor_id,
                project_id=transform.project_id,
                asset_kind=AssetKind.TRANSFORM.value,
                asset_id=transform.id,
                payload={
                    "proposal_id": str(proposal.id),
                    "version_id": (
                        str(proposal.version_id) if proposal.version_id is not None else None
                    ),
                    "version_number": int(proposal.version_number),
                    "proposer_id": (
                        str(proposal.proposed_by) if proposal.proposed_by is not None else None
                    ),
                },
            ),
        )
        session.commit()
        session.refresh(proposal)
        logger.info(
            "Transform approval denied: id=%s transform=%s decider=%s",
            proposal.id,
            transform.id,
            actor_id,
        )
        return TransformApprovalProposalRead.model_validate(proposal)


__all__ = ["router"]
