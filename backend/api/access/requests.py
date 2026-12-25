"""Access request endpoints.

Routes:

- ``POST   /projects/{pid}/access-requests`` — authenticated
  requester creates a pending request for a role on a project. One
  pending request per (project, user); re-submit returns the existing
  pending row. If the user is already a member or owns/admins the
  project, the endpoint returns ``400`` rather than silently creating
  a useless request.

- ``GET    /projects/{pid}/access-requests`` — project admin lists
  requests (optionally filtered by ``?status=pending``).

- ``GET    /projects/{pid}/access-requests/mine`` — requester lists
  their own requests across the project.

- ``POST   /projects/{pid}/access-requests/{request_id}/approve`` —
  admin approval. Auto-grants the requested role via
  :func:`add_member`, stamps ``status=approved`` + ``decided_*``,
  emits ``project.access_request.approved`` + the standard
  ``project.member.added`` event from the grant.

- ``POST   /projects/{pid}/access-requests/{request_id}/deny`` —
  admin denial. Stamps ``status=denied`` + ``decided_*``, emits
  ``project.access_request.denied``.

Already-decided requests reject repeat decisions with 409 so the
admin UI can surface "this was already handled by X at time Y".
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.requests import AccessRequest
from backend.models.base import utcnow
from backend.models.projects.members import PROJECT_ROLES
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.permissions import (
    MemberRoleMismatchError,
    add_member_with_role_id,
)
from backend.modules.permissions.role_lookup import (
    key_for_role_id,
    role_keys_for_ids,
    role_row_for_key,
)

router = APIRouter(
    prefix="/projects/{project_id}/access-requests",
    tags=["access-requests"],
)


class AccessRequestOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    requested_by: uuid.UUID
    requested_role: str
    status: str
    reason: Optional[str]
    decided_by: Optional[uuid.UUID]
    decided_at: Optional[datetime]
    decision_note: Optional[str]
    created_at: datetime
    updated_at: datetime


def _out_many(session: Session, rows: Sequence[AccessRequest]) -> list["AccessRequestOut"]:
    """Serialize rows, resolving the wire's role NAME from the stored role id.

    ``requested_role`` is a frozen part of this endpoint's wire contract, but the
    row now stores ``role_id``. Resolving it here keeps the response byte-identical
    while the grant points at a role row, which is what lets a tenant-authored
    custom role be requested at all.

    Batched because the list routes render a whole roster: one query for every
    distinct role, not one per request row. A row's role cannot be missing -- the
    FK is ``ON DELETE RESTRICT`` -- so a lookup miss is a real inconsistency and
    raises rather than rendering a request whose role silently reads as blank.
    """
    keys = role_keys_for_ids(session, [row.role_id for row in rows])
    out: list[AccessRequestOut] = []
    for row in rows:
        key = keys.get(row.role_id)
        if key is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Access request references a role that no longer exists",
            )
        out.append(
            AccessRequestOut(
                id=row.id,
                project_id=row.project_id,
                requested_by=row.requested_by,
                requested_role=key,
                status=row.status,
                reason=row.reason,
                decided_by=row.decided_by,
                decided_at=row.decided_at,
                decision_note=row.decision_note,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
        )
    return out


def _out(session: Session, row: AccessRequest) -> "AccessRequestOut":
    """Single-row spelling of :func:`_out_many`."""
    return _out_many(session, [row])[0]


class AccessRequestCreate(BaseModel):
    requested_role: str
    reason: Optional[str] = None


class AccessRequestDecisionBody(BaseModel):
    note: Optional[str] = None


def _require_valid_role(role: str) -> None:
    if role not in PROJECT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(f"Unknown requested_role {role!r}. Valid: {', '.join(PROJECT_ROLES)}"),
        )


def _require_project(session, project_id: uuid.UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


@router.post("", response_model=AccessRequestOut, status_code=status.HTTP_201_CREATED)
def create_access_request(
    project_id: uuid.UUID,
    body: AccessRequestCreate,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> AccessRequestOut:
    _require_valid_role(body.requested_role)
    with get_session() as session:
        project = _require_project(session, project_id)
        requester_id = parse_actor(user)
        # Skip redundant requests: if the caller already has access at
        # or above the requested role, return 400 so the UI can tell
        # them "you already have this".
        # Subset, not rank: "already at or above the requested role" is exactly
        # "already holds everything that role holds". The two pick out the same
        # pairs for built-in roles because their capability sets form a chain,
        # which test_policy_engine_speaks_capabilities_contract pins -- and unlike
        # the rank comparison this keeps answering correctly once a custom role
        # can be granted, where no integer expresses the relationship.
        authz = resolve_project_authz(session, project.id, user)
        held = authz.capabilities if authz is not None else frozenset()
        if authz is not None and BUILTIN_ROLE_CAPABILITIES[body.requested_role] <= held:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You already have access at that level or higher.",
            )
        # One pending request per (project, requester). Re-submit returns
        # the existing pending row so a noisy UI can't flood the queue.
        existing = session.scalars(
            select(AccessRequest).where(
                AccessRequest.project_id == project.id,
                AccessRequest.requested_by == requester_id,
                AccessRequest.status == "pending",
            )
        ).first()
        if existing is not None:
            # Resubmit returns the EXISTING row — not a new resource, so
            # override the route-level 201 and respond 200 OK instead.
            response.status_code = status.HTTP_200_OK
            return _out(session, existing)
        # The request names a role; the row points at one. Resolved here so an
        # approval later grants exactly the role that was asked for and reviewed,
        # rather than re-interpreting a string whose definition may have changed
        # between request and decision.
        requested_role_row = role_row_for_key(
            session,
            key=body.requested_role,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        row = AccessRequest(
            project_id=project.id,
            requested_by=requester_id,
            role_id=requested_role_row.id,
            status="pending",
            reason=body.reason,
        )
        session.add(row)
        publish_and_persist(
            session,
            build_domain_event(
                verb="project.access_request.created",
                actor_id=requester_id,
                project_id=project.id,
                payload={
                    "request_id": str(row.id),
                    "requested_role": body.requested_role,
                },
            ),
        )
        session.commit()
        session.refresh(row)
        return _out(session, row)


class AccessRequestListResponse(BaseModel):
    requests: list[AccessRequestOut]
    statuses: list[str]


@router.get("", response_model=AccessRequestListResponse)
def list_access_requests(
    project_id: uuid.UUID,
    status_filter: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
) -> AccessRequestListResponse:
    """Admin-scoped roster view. Pass ``?status_filter=pending`` to
    narrow. Non-admins get 404.
    """
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.member.read")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        stmt = select(AccessRequest).where(AccessRequest.project_id == project_id)
        if status_filter is not None:
            if status_filter not in ("pending", "approved", "denied"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="status_filter must be pending / approved / denied",
                )
            stmt = stmt.where(AccessRequest.status == status_filter)
        stmt = stmt.order_by(col(AccessRequest.created_at).desc())
        rows = list(session.scalars(stmt))
        return AccessRequestListResponse(
            requests=_out_many(session, rows),
            statuses=["pending", "approved", "denied"],
        )


@router.get("/mine", response_model=AccessRequestListResponse)
def list_my_access_requests(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AccessRequestListResponse:
    """Requester-scoped view — any authenticated caller can see their
    own requests on a project even if they can't list the full
    roster."""
    with get_session() as session:
        _require_project(session, project_id)
        requester_id = parse_actor(user)
        rows = list(
            session.scalars(
                select(AccessRequest)
                .where(
                    AccessRequest.project_id == project_id,
                    AccessRequest.requested_by == requester_id,
                )
                .order_by(col(AccessRequest.created_at).desc())
            )
        )
        return AccessRequestListResponse(
            requests=_out_many(session, rows),
            statuses=["pending", "approved", "denied"],
        )


def _decide_common(
    session,
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    user: AuthUser,
) -> tuple[AccessRequest, uuid.UUID]:
    verify_project_capability(session, project_id, user, "project.member.manage")
    verify_project_irb_active(
        session,
        project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    verify_project_export_controls(
        session,
        project_id,
        user=user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    row = session.get(AccessRequest, request_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Access request not found",
        )
    if row.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"Request is already {row.status}; repeat decisions are not allowed."),
        )
    actor = parse_actor(user)
    return row, actor


@router.post("/{request_id}/approve", response_model=AccessRequestOut)
def approve_access_request(
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    body: AccessRequestDecisionBody,
    user: AuthUser = Depends(get_current_user),
) -> AccessRequestOut:
    with get_session() as session:
        row, actor = _decide_common(session, project_id, request_id, user)
        # add_member is idempotent on same role and raises
        # MemberRoleMismatchError on different role — for an access-
        # request approval the request's role is the intent, so pass
        # it through as-is. If the user already has a different
        # role, admin should edit the existing membership manually
        # rather than approving a conflicting request.
        try:
            # The exact row that was requested and approved, not whatever its
            # NAME resolves to now. Re-resolving would silently grant a
            # different role wherever a project-scoped role shadows the
            # tenant-wide one of the same key.
            add_member_with_role_id(
                session,
                project_id=project_id,
                user_id=row.requested_by,
                role_id=row.role_id,
                added_by=actor,
            )
        except MemberRoleMismatchError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(f"User already has a different role on this project: {exc}"),
            ) from exc
        row.status = "approved"
        row.decided_by = actor
        row.decided_at = utcnow()
        row.decision_note = body.note
        session.add(row)
        publish_and_persist(
            session,
            build_domain_event(
                verb="project.access_request.approved",
                actor_id=actor,
                project_id=project_id,
                payload={
                    "request_id": str(row.id),
                    "requested_role": key_for_role_id(session, row.role_id),
                    "requester_id": str(row.requested_by),
                },
            ),
        )
        # The approval also triggers the standard project.member.added
        # event from add_member via its own API path — but since we
        # called the helper directly (not the endpoint), emit here too
        # so consumers that key on "role granted" see this path.
        publish_and_persist(
            session,
            build_domain_event(
                verb="project.member.added",
                actor_id=actor,
                project_id=project_id,
                payload={
                    "user_id": str(row.requested_by),
                    "role": key_for_role_id(session, row.role_id),
                    "via": "access_request",
                },
            ),
        )
        session.commit()
        session.refresh(row)
        return _out(session, row)


@router.post("/{request_id}/deny", response_model=AccessRequestOut)
def deny_access_request(
    project_id: uuid.UUID,
    request_id: uuid.UUID,
    body: AccessRequestDecisionBody,
    user: AuthUser = Depends(get_current_user),
) -> AccessRequestOut:
    with get_session() as session:
        row, actor = _decide_common(session, project_id, request_id, user)
        row.status = "denied"
        row.decided_by = actor
        row.decided_at = utcnow()
        row.decision_note = body.note
        session.add(row)
        publish_and_persist(
            session,
            build_domain_event(
                verb="project.access_request.denied",
                actor_id=actor,
                project_id=project_id,
                payload={
                    "request_id": str(row.id),
                    "requested_role": key_for_role_id(session, row.role_id),
                    "requester_id": str(row.requested_by),
                },
            ),
        )
        session.commit()
        session.refresh(row)
        return _out(session, row)
