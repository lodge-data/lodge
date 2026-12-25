"""Shared checks and error translation for access administration routes."""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col, select

from backend.api.auth.dependencies import get_current_user
from backend.api.auth.tenant_capabilities import has_tenant_capability, is_administrator
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.authority import Actor, AuthorityRequired
from backend.modules.permissions.data_access.dimension_names import vocabulary_partners
from backend.modules.permissions.data_access.rule_store import (
    RuleConflict,
    RuleError,
    RuleNotFound,
)
from backend.modules.permissions.data_access.tenant_read import enter_tenant_capability_read
from backend.modules.permissions.data_access.vocabulary import (
    VocabularyError,
    VocabularyInUse,
    VocabularyNotFound,
)
from backend.modules.permissions.tenant_clause import tenant_clause
from backend.modules.permissions.view_as.check_attention import REVIEW_CAPABILITIES


def can_review_changes(user: AuthUser, tenant_id: uuid.UUID | None = None) -> bool:
    """Whether the caller may read persona checks and accept their changes, as those routes require.

    ``tenant_id`` only after another gate confined it to the caller (see ``has_tenant_capability``).
    """
    return all(
        has_tenant_capability(user, capability, tenant_id=tenant_id)
        for capability in REVIEW_CAPABILITIES
    )


def require_project(
    session: Session, tenant_id: uuid.UUID | None, project_id: uuid.UUID, user: AuthUser
) -> Project:
    row = session.scalars(
        select(Project).where(
            col(Project.id) == project_id, tenant_clause(Project.tenant_id, tenant_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    from backend.modules.permissions.data_access.admin_writes import authorize_admin_read

    actor = uuid.UUID(str(user.user_id))
    authorize_admin_read(session, project_id, actor)
    # Projects that share a dimension own rows this project's pages read, and the
    # database shows a row only to a reader holding a receipt for its project.
    for partner in vocabulary_partners(session, project_id):
        authorize_admin_read(session, partner, actor)
    return row


def accountable_actor(user: AuthUser) -> Actor:
    """The person changing access. A key or service account cannot be accountable."""
    if getattr(user, "principal_kind", "user") != "user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access changes must be made by a person, not a service account.",
        )
    if getattr(user, "granted_scopes", None) is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access changes must be made in an interactive session, not with an API key.",
        )
    try:
        return Actor(uuid.UUID(str(user.user_id)), administrator=is_administrator(user))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="This principal is not a person."
        ) from None


def translate(exc: Exception) -> HTTPException:
    if isinstance(exc, DBAPIError):
        code = getattr(exc.orig, "pgcode", None)
        if code == "42501":
            return HTTPException(status_code=403, detail="This action is not permitted.")
        if code in {"23514", "23505"}:
            return HTTPException(
                status_code=409, detail="The source or policy changed. Refresh and review it again."
            )
    if isinstance(exc, (RuleNotFound, VocabularyNotFound)):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, AuthorityRequired):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="This action is not permitted."
        )
    if isinstance(exc, (RuleConflict, VocabularyInUse)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, (RuleError, VocabularyError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    raise exc


def audit(
    session: Session,
    user: AuthUser,
    event: str,
    target_type: str,
    target_id: uuid.UUID,
    details: dict[str, object],
) -> None:
    record_event(
        session=session,
        event_type=event,
        actor=user,
        target_type=target_type,
        target_id=str(target_id),
        details=details,
        required=True,
    )


async def require_access_observer(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    """Admit a holder of an access-administration capability, and read the tenant's projects.

    The pickers and lists behind it name records of any project the observer administers,
    so the person reads them through a receipt of the capability they hold.
    """

    def held() -> str | None:
        for capability in ("access.rules.read", "access.check"):
            if has_tenant_capability(user, capability):
                return capability
        return None

    capability = await run_in_threadpool(held)
    if capability is None:
        raise HTTPException(status_code=403, detail="Access administration permission is required")
    enter_tenant_capability_read(uuid.UUID(str(user.user_id)), capability)
    return user


def require_access_operator(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not any(
        has_tenant_capability(user, capability)
        for capability in ("access.rules.write", "access.check")
    ):
        raise HTTPException(status_code=403, detail="Access administration permission is required")
    return user
