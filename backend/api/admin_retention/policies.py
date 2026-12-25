"""Admin CRUD for per-asset-kind retention policies.

Distinct from ``/admin/retention`` (which triggers the older
hard-delete-soft-deleted-documents purge). Policies here cover
every asset kind, apply on a schedule, and only do the
reversible archive step.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import assert_row_tenant_visible, get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.modules.assets.types import AssetKind
from backend.modules.retention import (
    PolicyAlreadyExistsError,
    PolicyNotFoundError,
    apply_policy,
    create_policy,
    delete_policy,
    get_policy,
    list_policies,
    update_policy,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/retention-policies", tags=["admin", "retention"])


class RetentionPolicyCreate(BaseModel):
    asset_kind: str = Field(max_length=64)
    archive_after_days: int = Field(ge=1, le=3650)
    description: Optional[str] = Field(default=None, max_length=512)
    enabled: bool = True


class RetentionPolicyUpdate(BaseModel):
    """Partial update. ``None`` means "don't touch"; empty
    string on description explicitly clears it."""

    archive_after_days: Optional[int] = Field(default=None, ge=1, le=3650)
    description: Optional[str] = Field(default=None, max_length=512)
    enabled: Optional[bool] = None


class RetentionPolicyRead(BaseModel):
    id: uuid.UUID
    asset_kind: str
    archive_after_days: int
    enabled: bool
    description: Optional[str] = None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    last_applied_at: Optional[datetime] = None
    last_archived_count: int


class RetentionApplyResponse(BaseModel):
    policy_id: uuid.UUID
    asset_kind: str
    cutoff: datetime
    archived_count: int
    capped: bool


def _to_read(row) -> RetentionPolicyRead:
    return RetentionPolicyRead(
        id=row.id,
        asset_kind=row.asset_kind,
        archive_after_days=row.archive_after_days,
        enabled=row.enabled,
        description=row.description,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_applied_at=row.last_applied_at,
        last_archived_count=row.last_archived_count,
    )


@router.get("", response_model=list[RetentionPolicyRead])
def list_(
    _user: AuthUser = Depends(require_tenant_capability("tenant.retention.manage")),
) -> list[RetentionPolicyRead]:
    with get_session() as session:
        # Tenant-scoped admins see only their tenant's policies; a system
        # admin (no ambient tenant) sees every tenant's.
        caller_tenant = get_tenant_id()
        rows = [
            r
            for r in list_policies(session)
            if caller_tenant is None or r.tenant_id == caller_tenant
        ]
        return [_to_read(r) for r in rows]


@router.post(
    "",
    response_model=RetentionPolicyRead,
    status_code=status.HTTP_201_CREATED,
)
def create(
    body: RetentionPolicyCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.retention.manage")),
) -> RetentionPolicyRead:
    # Validate the asset kind up front so the error surfaces as
    # 422 rather than a 409 (PolicyAlreadyExistsError) or a
    # confusing 500.
    try:
        AssetKind(body.asset_kind)
    except ValueError as e:
        raise HTTPException(
            status_code=422,
            detail=f"unknown asset_kind: {body.asset_kind!r}",
        ) from e
    actor = parse_actor(user)
    with get_session() as session:
        try:
            row = create_policy(
                session,
                asset_kind=body.asset_kind,
                archive_after_days=body.archive_after_days,
                description=body.description,
                enabled=body.enabled,
                created_by=actor,
            )
        except PolicyAlreadyExistsError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        session.commit()
        return _to_read(row)


@router.patch("/{policy_id}", response_model=RetentionPolicyRead)
def patch(
    policy_id: uuid.UUID,
    body: RetentionPolicyUpdate,
    _user: AuthUser = Depends(require_tenant_capability("tenant.retention.manage")),
) -> RetentionPolicyRead:
    with get_session() as session:
        existing = get_policy(session, policy_id=policy_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="policy not found")
        assert_row_tenant_visible(existing.tenant_id, detail="policy not found")
        try:
            row = update_policy(
                session,
                policy_id=policy_id,
                archive_after_days=body.archive_after_days,
                description=body.description,
                enabled=body.enabled,
            )
        except PolicyNotFoundError as e:
            raise HTTPException(status_code=404, detail="policy not found") from e
        session.commit()
        return _to_read(row)


@router.delete("/{policy_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(
    policy_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("tenant.retention.manage")),
) -> None:
    with get_session() as session:
        existing = get_policy(session, policy_id=policy_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="policy not found")
        assert_row_tenant_visible(existing.tenant_id, detail="policy not found")
        try:
            delete_policy(session, policy_id=policy_id)
        except PolicyNotFoundError as e:
            raise HTTPException(status_code=404, detail="policy not found") from e
        session.commit()


@router.post(
    "/{policy_id}/apply",
    response_model=RetentionApplyResponse,
)
def apply_now(
    policy_id: uuid.UUID,
    user: AuthUser = Depends(
        require_tenant_capability("tenant.retention.manage", read_tenant_records=True)
    ),
) -> RetentionApplyResponse:
    """Force-run a policy outside the normal schedule. Useful
    for inspecting whether the cutoff behaves as expected
    before enabling the scheduled task. Disabled policies
    refuse to apply — toggle enabled=true first.

    Emits ``retention.apply.manual`` so operator-triggered runs
    leave the same audit trail as scheduled runs — without it a
    privileged user could archive thousands of rows with no
    evidence in the audit log.
    """
    actor = parse_actor(user)
    with get_session() as session:
        policy = get_policy(session, policy_id=policy_id)
        if policy is None:
            raise HTTPException(status_code=404, detail="policy not found")
        assert_row_tenant_visible(policy.tenant_id, detail="policy not found")
        if not policy.enabled:
            raise HTTPException(
                status_code=400,
                detail=(
                    "policy is disabled; enable it first (apply refuses "
                    "to mutate data on disabled policies as a safety rail)"
                ),
            )
        result = apply_policy(session, policy)
        session.commit()
        record_event(
            session=session,
            event_type="retention.apply.manual",
            actor=user,
            target_type="retention_policy",
            target_id=str(policy.id),
            details={
                "actor_id": str(actor),
                "asset_kind": result.asset_kind,
                "archived_count": result.archived_count,
                "capped": result.capped,
                "cutoff": result.cutoff.isoformat(),
            },
        )
    return RetentionApplyResponse(
        policy_id=result.policy_id,
        asset_kind=result.asset_kind,
        cutoff=result.cutoff,
        archived_count=result.archived_count,
        capped=result.capped,
    )
