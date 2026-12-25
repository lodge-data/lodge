"""Access change sets: agents read the setup and draft changes, a person decides.

Reading, checking and drafting are open to API keys and MCP, because a draft
changes nothing. Approving, rejecting and reverting are human-only: they run
``accountable_actor``, which refuses keys and service accounts, and they are
excluded from the public API manifest, so the key boundary refuses them too.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.admin_access.change_set_schemas import (
    AccessChange,
    AccessChangeList,
    AccessChangeValidation,
)
from backend.api.admin_access.common import accountable_actor, require_project
from backend.api.admin_access.setup_schemas import AccessSetup
from backend.api.auth.tenant_capabilities import (
    caller_tenant_capabilities,
    is_administrator,
    require_project_confined_tenant_capability,
    require_tenant_capability,
)
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.change_sets import AccessChangeSet
from backend.models.projects.projects import Project
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes import reads, service
from backend.modules.permissions.access_changes.apply import Approver, ChangeSetError
from backend.modules.permissions.access_changes.setup_document import setup_document
from backend.workers.access_governance import kick_access_governance

router = APIRouter()

MEMBER_OPERATIONS = (ops.SetMemberRole, ops.RemoveMember)


class Decision(BaseModel):
    model_config = {"extra": "forbid"}

    note: str | None = Field(default=None, max_length=2000)


def load_project(session: Session, project_id: uuid.UUID, user: AuthUser) -> Project:
    """The project, confined to a project-scoped key's own projects."""
    if getattr(user, "granted_project_ids", None) is not None:
        # Confinement only: the route's own gate is the tenant capability its
        # caller checks. A confined key must at least be able to open the project.
        verify_project_access(session, project_id, user, capability="project.read")
    return require_project(session, get_tenant_id(), project_id, user)


def load_change(session: Session, project_id: uuid.UUID, change_id: uuid.UUID) -> AccessChangeSet:
    row = service.get_change_set(session, project_id, change_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Change not found")
    return row


def _http(exc: ChangeSetError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


def _drafter(user: AuthUser) -> uuid.UUID:
    """The person a draft is drafted for. Service accounts have no person behind them."""
    if getattr(user, "principal_kind", "user") != "user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Access changes are drafted on behalf of a person, who answers for them. "
                "Use a person's API key, MCP, or the in-app agent."
            ),
        )
    return uuid.UUID(str(user.user_id))


def _via(request: Request, user: AuthUser) -> str:
    if getattr(request.state, "lodge_channel", None) == "mcp":
        return "mcp"
    return "api_key" if user.api_key_id is not None else "session"


def _approver(session: Session, project: Project, user: AuthUser) -> Approver:
    actor = accountable_actor(user)
    administrator = is_administrator(user)
    authz = resolve_project_authz(session, project.id, user, is_admin=administrator)
    tenant = (
        KNOWN_CAPABILITIES
        if administrator
        else caller_tenant_capabilities(user, tenant_id=project.tenant_id)
    )
    return Approver(
        user=user,
        actor=actor,
        tenant_capabilities=frozenset(tenant),
        project_capabilities=authz.capabilities if authz is not None else frozenset(),
    )


def _check_member_policies(
    session: Session, project: Project, user: AuthUser, row: AccessChangeSet
) -> None:
    """Membership changes obey the same project policies as the members screen."""
    if not any(isinstance(operation, MEMBER_OPERATIONS) for operation in ops.load(row.operations)):
        return
    verify_project_irb_active(
        session, project.id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, project.id, user=user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )


@router.get(
    "/projects/{project_id}/setup", response_model=AccessSetup, status_code=status.HTTP_200_OK
)
def get_access_setup(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """The whole access setup: dimensions, keys, rules in English, roles, members, links."""
    with get_session() as session:
        project = load_project(session, project_id, user)
        return setup_document(session, project)


def check_draft(project_id: uuid.UUID, body: ops.ChangeSetDraft, user: AuthUser) -> dict:
    """Validate a draft as the person it is drafted for. Shared by the route and the agent."""
    drafter = _drafter(user)
    with get_session() as session:
        project = load_project(session, project_id, user)
        try:
            service.validate(session, project, ops.with_identifiers(list(body.operations)), drafter)
        except ChangeSetError as exc:
            return {
                "valid": False,
                "error": str(exc),
                "operation": exc.index + 1 if exc.index is not None else None,
            }
        finally:
            session.rollback()
        return {"valid": True, "error": None, "operation": None}


def save_draft(
    project_id: uuid.UUID, body: ops.ChangeSetDraft, user: AuthUser, via: str
) -> tuple[dict, bool]:
    """Save a checked draft and its approval card. Returns (change, created)."""
    drafter = _drafter(user)
    audits: list[str] = []
    with get_session() as session:
        project = load_project(session, project_id, user)
        try:
            row, created = service.draft_change_set(
                session,
                project,
                body,
                drafter=drafter,
                api_key_id=user.api_key_id,
                via=via,
                actor=user,
                audits=audits,
            )
        except ChangeSetError as exc:
            session.rollback()
            raise _http(exc) from exc
        session.commit()
        service.deliver_audits(session, audits)
        read = reads.change_set_read(session, row)
    kick_access_governance()
    return read, created


@router.post(
    "/projects/{project_id}/change-sets/validate",
    response_model=AccessChangeValidation,
    status_code=status.HTTP_200_OK,
)
def validate_access_change(
    project_id: uuid.UUID,
    body: ops.ChangeSetDraft,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Check a draft against the same rules approval enforces, without saving anything."""
    return check_draft(project_id, body, user)


@router.post(
    "/projects/{project_id}/change-sets",
    response_model=AccessChange,
    status_code=status.HTTP_201_CREATED,
)
def draft_access_change(
    project_id: uuid.UUID,
    body: ops.ChangeSetDraft,
    request: Request,
    response: Response,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Save a checked draft and ask a person to approve it. Retrying with the same
    idempotency key returns the first draft."""
    read, created = save_draft(project_id, body, user, _via(request, user))
    if not created:
        response.status_code = status.HTTP_200_OK
    return read


@router.get(
    "/projects/{project_id}/change-sets",
    response_model=AccessChangeList,
    status_code=status.HTTP_200_OK,
)
def list_access_changes(
    project_id: uuid.UUID,
    status_filter: Literal["pending", "applied", "rejected", "reverted"] | None = Query(
        default=None, alias="status"
    ),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """Drafted changes, newest first. A page shorter than ``limit`` is the last one."""
    with get_session() as session:
        load_project(session, project_id, user)
        rows = service.list_change_sets(
            session, project_id, status=status_filter, limit=limit, offset=offset
        )
        return {"change_sets": reads.change_set_reads(session, rows)}


@router.get(
    "/projects/{project_id}/change-sets/{change_id}",
    response_model=AccessChange,
    status_code=status.HTTP_200_OK,
)
def get_access_change(
    project_id: uuid.UUID,
    change_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """One change with its plain-English preview: who gains, who loses, and warnings."""
    with get_session() as session:
        load_project(session, project_id, user)
        return reads.change_set_read(session, load_change(session, project_id, change_id))


def _decide(project_id: uuid.UUID, change_id: uuid.UUID, user: AuthUser, action) -> dict:
    audits: list[str] = []
    with get_session() as session:
        project = load_project(session, project_id, user)
        row = load_change(session, project_id, change_id)
        try:
            action(session, project, row, audits)
        except ChangeSetError as exc:
            session.rollback()
            raise _http(exc) from exc
        session.commit()
        service.deliver_audits(session, audits)
        read = reads.change_set_read(session, row)
    kick_access_governance()
    return read


@router.post(
    "/projects/{project_id}/change-sets/{change_id}/approve", status_code=status.HTTP_200_OK
)
def approve_access_change(
    project_id: uuid.UUID,
    change_id: uuid.UUID,
    body: Decision,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Apply the whole change as the signed-in person, in one transaction."""
    accountable_actor(user)

    def approve(session: Session, project: Project, row: AccessChangeSet, audits: list) -> None:
        _check_member_policies(session, project, user, row)
        approver = _approver(session, project, user)
        service.approve(session, project, row, approver, body.note, audits)

    return _decide(project_id, change_id, user, approve)


@router.post(
    "/projects/{project_id}/change-sets/{change_id}/reject", status_code=status.HTTP_200_OK
)
def reject_access_change(
    project_id: uuid.UUID,
    change_id: uuid.UUID,
    body: Decision,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Close the change without applying any of it."""
    accountable_actor(user)

    def reject(session: Session, project: Project, row: AccessChangeSet, audits: list) -> None:
        service.reject(session, project, row, user, body.note, audits)

    return _decide(project_id, change_id, user, reject)


@router.post(
    "/projects/{project_id}/change-sets/{change_id}/revert", status_code=status.HTTP_200_OK
)
def revert_access_change(
    project_id: uuid.UUID,
    change_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Undo an applied change as one unit, as the signed-in person."""
    accountable_actor(user)

    def revert(session: Session, project: Project, row: AccessChangeSet, audits: list) -> None:
        _check_member_policies(session, project, user, row)
        service.revert(session, project, row, _approver(session, project, user), audits)

    return _decide(project_id, change_id, user, revert)
