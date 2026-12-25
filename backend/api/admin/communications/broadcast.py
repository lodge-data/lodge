"""Admin CRUD for sitewide broadcast messages.

A separate public endpoint (`backend/api/broadcast/__init__.py`) returns the
subset of messages that are currently active for any given audience,
with no auth required so anonymous users see anonymous-targeted banners
(e.g. login-page maintenance notices).
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select as sa_select
from sqlmodel import col

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    assert_project_tenant_visible,
    get_session,
    get_tenant_visible_or_404,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.communications.broadcast_messages import (
    VALID_AUDIENCES,
    VALID_SEVERITIES,
    BroadcastMessage,
    BroadcastMessageCreate,
    BroadcastMessageRead,
    BroadcastMessageUpdate,
)
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/broadcast", tags=["admin", "broadcast"])


def _to_read(
    msg: BroadcastMessage,
    *,
    project_name: str | None = None,
) -> BroadcastMessageRead:
    return BroadcastMessageRead(
        id=msg.id,
        created_at=msg.created_at,
        message=msg.message,
        severity=msg.severity,
        starts_at=msg.starts_at,
        ends_at=msg.ends_at,
        dismissible=msg.dismissible,
        target_audience=msg.target_audience,
        project_id=msg.project_id,
        project_name=project_name,
        created_by=msg.created_by,
    )


def _validate_severity(severity: str) -> None:
    if severity not in VALID_SEVERITIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"severity must be one of {sorted(VALID_SEVERITIES)}",
        )


def _validate_audience(audience: str) -> None:
    if audience not in VALID_AUDIENCES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"target_audience must be one of {sorted(VALID_AUDIENCES)}",
        )


def _resolve_project(session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is None:
        return None
    assert_project_tenant_visible(session, project_id)
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return project


def _broadcast_tenant(project: Project | None) -> uuid.UUID | None:
    """Tenant a broadcast is stamped with: the caller's own tenant, or for a
    system admin (no ambient tenant) the target project's tenant, else NULL
    (a deployment-wide broadcast)."""
    caller_tenant = get_tenant_id()
    if caller_tenant is not None:
        return caller_tenant
    return project.tenant_id if project is not None else None


@router.get("", response_model=list[BroadcastMessageRead])
def list_broadcasts(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> list[BroadcastMessageRead]:
    """List the caller's broadcast messages, newest first (every tenant's for
    a system admin)."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        stmt = sa_select(BroadcastMessage).order_by(col(BroadcastMessage.created_at).desc())
        if tenant_id is not None:
            stmt = stmt.where(col(BroadcastMessage.tenant_id) == tenant_id)
        rows = session.execute(stmt).scalars().all()
        project_ids = {m.project_id for m in rows if m.project_id is not None}
        projects: dict[uuid.UUID, Project] = {}
        if project_ids:
            projects = {
                p.id: p
                for p in session.scalars(
                    sa_select(Project).where(col(Project.id).in_(project_ids))
                ).all()
            }
        return [
            _to_read(
                m,
                project_name=projects[m.project_id].name if m.project_id in projects else None,
            )
            for m in rows
        ]


@router.post(
    "",
    response_model=BroadcastMessageRead,
    status_code=status.HTTP_201_CREATED,
)
def create_broadcast(
    body: BroadcastMessageCreate,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> BroadcastMessageRead:
    """Create a new broadcast message."""
    _validate_severity(body.severity)
    _validate_audience(body.target_audience)
    if not body.message.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="message cannot be empty",
        )
    if body.starts_at and body.ends_at and body.ends_at <= body.starts_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ends_at must be after starts_at",
        )

    with get_session() as session:
        project = _resolve_project(session, body.project_id)
        try:
            created_by = uuid.UUID(_admin.user_id)
        except (ValueError, AttributeError):
            created_by = None

        msg = BroadcastMessage(
            message=body.message,
            severity=body.severity,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            dismissible=body.dismissible,
            target_audience=body.target_audience,
            project_id=body.project_id,
            tenant_id=_broadcast_tenant(project),
            created_by=created_by,
        )
        session.add(msg)
        session.commit()
        session.refresh(msg)
        record_event(
            session=session,
            event_type="broadcast.create",
            actor=_admin,
            target_type="broadcast",
            target_id=str(msg.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "severity": msg.severity,
                "target_audience": msg.target_audience,
                "project_id": str(msg.project_id) if msg.project_id else None,
            },
        )
        return _to_read(msg, project_name=project.name if project is not None else None)


@router.patch("/{broadcast_id}", response_model=BroadcastMessageRead)
def update_broadcast(
    broadcast_id: uuid.UUID,
    body: BroadcastMessageUpdate,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> BroadcastMessageRead:
    """Update a broadcast message's fields. Omitted fields are left alone."""
    with get_session() as session:
        msg = get_tenant_visible_or_404(
            session, BroadcastMessage, broadcast_id, "Broadcast not found"
        )

        fields_set: set[str] = getattr(body, "model_fields_set", set())
        changed_fields: list[str] = []
        if "message" in fields_set:
            message = body.message or ""
            if not message.strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="message cannot be empty",
                )
            msg.message = message
            changed_fields.append("message")
        if "severity" in fields_set and body.severity is not None:
            _validate_severity(body.severity)
            msg.severity = body.severity
            changed_fields.append("severity")
        if "starts_at" in fields_set:
            msg.starts_at = body.starts_at
            changed_fields.append("starts_at")
        if "ends_at" in fields_set:
            msg.ends_at = body.ends_at
            changed_fields.append("ends_at")
        if "dismissible" in fields_set and body.dismissible is not None:
            msg.dismissible = body.dismissible
            changed_fields.append("dismissible")
        if "target_audience" in fields_set and body.target_audience is not None:
            _validate_audience(body.target_audience)
            msg.target_audience = body.target_audience
            changed_fields.append("target_audience")
        project = None
        if "project_id" in fields_set:
            project = _resolve_project(session, body.project_id)
            msg.project_id = body.project_id
            msg.tenant_id = _broadcast_tenant(project)
            changed_fields.append("project_id")
        elif msg.project_id is not None:
            project = session.get(Project, msg.project_id)

        if msg.starts_at and msg.ends_at and msg.ends_at <= msg.starts_at:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ends_at must be after starts_at",
            )

        session.add(msg)
        session.commit()
        session.refresh(msg)
        record_event(
            session=session,
            event_type="broadcast.update",
            actor=_admin,
            target_type="broadcast",
            target_id=str(msg.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "changed_fields": sorted(changed_fields),
                "project_id": str(msg.project_id) if msg.project_id else None,
            },
        )
        return _to_read(msg, project_name=project.name if project is not None else None)


@router.delete("/{broadcast_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_broadcast(
    broadcast_id: uuid.UUID,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> None:
    """Delete a broadcast message. Destructive — no soft delete."""
    with get_session() as session:
        msg = get_tenant_visible_or_404(
            session, BroadcastMessage, broadcast_id, "Broadcast not found"
        )
        session.delete(msg)
        session.commit()
        record_event(
            session=session,
            event_type="broadcast.delete",
            actor=_admin,
            target_type="broadcast",
            target_id=str(broadcast_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
