"""Project-scoped run and connection status for the existing tasks control."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import has_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.models.run_attention_dismissals import SOURCE_KEY_MAX_LENGTH
from backend.modules.activity.attention import AttentionItem, AttentionState
from backend.modules.activity.attention_dismissals import dismiss_attention, restore_attention
from backend.modules.activity.connection_health import connection_health
from backend.modules.activity.pipeline_health import pipeline_health
from backend.modules.activity.run_health import (
    RUN_KINDS,
    RunCursor,
    list_run_health,
)
from backend.modules.activity.viewer_attention import viewer_attention_items

router = APIRouter()


class RunHealthEntry(BaseModel):
    id: uuid.UUID
    kind: str
    label: str
    status: str
    created_at: datetime
    updated_at: datetime
    resource_id: Optional[uuid.UUID] = None
    parent_run_id: Optional[uuid.UUID] = None
    failed_items: int = 0


class RunHealthPage(BaseModel):
    items: list[RunHealthEntry]
    next_cursor: Optional[str] = None


class ConnectionHealthEntry(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    last_sync_at: Optional[datetime] = None
    last_success_at: Optional[datetime] = None
    last_error_at: Optional[datetime] = None
    consecutive_failures: int
    latest_sync_status: Optional[str] = None
    latest_sync_failed_items: int = 0


class ConnectionHealthPage(BaseModel):
    available: bool
    items: list[ConnectionHealthEntry]


class PipelineHealthEntry(BaseModel):
    id: uuid.UUID
    name: str
    triggers_enabled: bool
    latest_status: Optional[str] = None
    latest_run_at: Optional[datetime] = None
    last_success_at: Optional[datetime] = None
    next_run_at: Optional[datetime] = None


class PipelineHealthPage(BaseModel):
    available: bool
    items: list[PipelineHealthEntry]


class AttentionEntry(BaseModel):
    kind: str
    label: Optional[str] = None
    status: str
    reason: Optional[str] = None
    #: The stored error ``reason`` was worded from, for the details toggle.
    detail: Optional[str] = None
    occurred_at: Optional[datetime] = None
    source_id: Optional[uuid.UUID] = None
    run_id: Optional[uuid.UUID] = None
    failed_items: int = 0
    error_kind: Optional[str] = None
    needs_reconnect: bool = False
    finished_with_failures: bool = False
    #: The account to sign in as again when a switch of account lost the items.
    sign_in_as: Optional[str] = None
    source_key: str
    state: AttentionState = "active"


class AttentionPage(BaseModel):
    items: list[AttentionEntry]
    #: Whether this viewer may dismiss and restore entries.
    can_dismiss: bool = False
    #: Entries whose source has not run for this long are listed as older.
    stale_after_days: int


#: The most entries one dismiss or restore names; a project's whole list fits.
MAX_ATTENTION_KEYS = 2000

SourceKey = Annotated[str, StringConstraints(min_length=1, max_length=SOURCE_KEY_MAX_LENGTH)]


class AttentionKeys(BaseModel):
    source_keys: list[SourceKey] = Field(min_length=1, max_length=MAX_ATTENTION_KEYS)


class AttentionChange(BaseModel):
    changed: int


@router.get("/run-health/runs", response_model=RunHealthPage)
def project_run_health(
    project_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: Optional[str] = Query(default=None, max_length=512),
    kind: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> RunHealthPage:
    if kind is not None and kind not in RUN_KINDS:
        raise HTTPException(400, "Invalid run type")
    if status is not None and status not in {"active", "attention", "complete", "cancelled"}:
        raise HTTPException(400, "Invalid run status")
    parsed_cursor = RunCursor.decode(cursor)
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="project.read")
        authz = verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        items, next_cursor = list_run_health(
            session,
            project,
            user,
            authz,
            cursor=parsed_cursor,
            limit=limit,
            kind_filter=kind,
            status_filter=status,
            can_view_managed=has_tenant_capability(
                user, "tenant.pipeline.manage", tenant_id=project.tenant_id
            ),
        )
        return RunHealthPage(
            items=[RunHealthEntry.model_validate(item, from_attributes=True) for item in items],
            next_cursor=next_cursor,
        )


@router.get("/run-health/connections", response_model=ConnectionHealthPage)
def project_connection_health(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ConnectionHealthPage:
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="project.read")
        authz = verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        if not authz.can("connector.read"):
            return ConnectionHealthPage(available=False, items=[])
        items = connection_health(session, project, user)
        return ConnectionHealthPage(
            available=True,
            items=[
                ConnectionHealthEntry.model_validate(item, from_attributes=True) for item in items
            ],
        )


@router.get("/run-health/pipelines", response_model=PipelineHealthPage)
def project_pipeline_health(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> PipelineHealthPage:
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="project.read")
        authz = verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        if not authz.can("pipeline.read") or not has_tenant_capability(
            user, "tenant.pipeline.manage", tenant_id=project.tenant_id
        ):
            return PipelineHealthPage(available=False, items=[])
        return PipelineHealthPage(
            available=True,
            items=[
                PipelineHealthEntry.model_validate(item, from_attributes=True)
                for item in pipeline_health(session, project)
            ],
        )


def _can_dismiss(authz: ProjectAuthz) -> bool:
    """Whether the list should offer Dismiss; the read itself needs only project.read."""
    return authz.can("project.alert.dismiss")


def _attention_entry(item: AttentionItem) -> AttentionEntry:
    return AttentionEntry.model_validate({**item.__dict__, "source_key": item.source_key})


@router.get("/run-health/attention", response_model=AttentionPage)
def project_run_attention(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AttentionPage:
    """Every connection, pipeline, mapping or run source whose latest run failed."""
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="project.read")
        authz = verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        items = viewer_attention_items(session, project, user, authz)
        return AttentionPage(
            items=[_attention_entry(item) for item in items],
            can_dismiss=_can_dismiss(authz),
            stale_after_days=settings.run_attention_stale_after_days,
        )


@router.post("/run-health/attention/dismiss", response_model=AttentionChange)
def dismiss_run_attention(
    project_id: uuid.UUID,
    body: AttentionKeys,
    user: AuthUser = Depends(get_current_user),
) -> AttentionChange:
    """Acknowledge the current failure of each named task until it fails again."""
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="project.read")
        authz = verify_project_capability(session, project_id, user, "project.alert.dismiss")
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        items = viewer_attention_items(session, project, user, authz)
        # A service account has no users row to name; its dismissal is anonymous.
        dismissed_by = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
        changed = dismiss_attention(
            session, project, items, set(body.source_keys), user_id=dismissed_by
        )
        session.commit()
        return AttentionChange(changed=changed)


@router.post("/run-health/attention/restore", response_model=AttentionChange)
def restore_run_attention(
    project_id: uuid.UUID,
    body: AttentionKeys,
    user: AuthUser = Depends(get_current_user),
) -> AttentionChange:
    """Count dismissed tasks toward the badge again."""
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="project.read")
        authz = verify_project_capability(session, project_id, user, "project.alert.dismiss")
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        items = viewer_attention_items(session, project, user, authz)
        changed = restore_attention(session, project, items, set(body.source_keys))
        session.commit()
        return AttentionChange(changed=changed)
