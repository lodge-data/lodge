"""Admin user update and delete routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlmodel import select

from backend.api.admin_users.common import (
    require_admin_authority_over,
    validate_explicit_tenant_assignment,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import apply_patch, assert_row_tenant_visible, get_or_404, get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import apply_tenant_filter
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User, UserRead, UserUpdate
from backend.modules.billing.plan_limits import limit_refusal
from backend.modules.permissions.tenant_roles import sync_tenant_admin_grant
from backend.modules.tenants.limits import (
    TenantLimitExceededError,
    ensure_tenant_user_capacity,
    serialize_user_capacity_checks,
)

logger = logging.getLogger(__name__)
router = APIRouter()


@router.patch("/users/{user_id}", response_model=UserRead)
def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> UserRead:
    with get_session() as session:
        user = get_or_404(session, User, user_id, detail="User not found")
        assert_row_tenant_visible(user.tenant_id, detail="User not found")
        data = body.model_dump(exclude_unset=True)
        require_admin_authority_over(
            session,
            _admin,
            user,
            changes_admin_status="is_admin" in data and data["is_admin"] != user.is_admin,
        )

        # Tenant reassignment is handled apart from apply_patch: it is
        # system-admin-only and carries its own guards. tenant_id stays
        # in ``data`` so changed_fields/audit pick it up like any other
        # field; apply_patch's allowlist ignores it.
        if "tenant_id" in data and data["tenant_id"] != user.tenant_id:
            new_tenant_id: uuid.UUID | None = data["tenant_id"]
            if str(user_id) == _admin.user_id:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot change your own tenant binding",
                )
            validate_explicit_tenant_assignment(session, _admin, new_tenant_id)
            if new_tenant_id is not None and user.is_active:
                try:
                    ensure_tenant_user_capacity(session, new_tenant_id)
                except TenantLimitExceededError as exc:
                    raise limit_refusal(session, new_tenant_id, exc) from exc
            # Binding a system admin to a tenant demotes them from
            # system scope; never demote the last one. Defense-in-depth:
            # a DB-backed system-admin actor always counts here too (so
            # the count is >= 2), but non-user principals (service
            # tokens, principal_kind != "user") are admins without a
            # users row and could otherwise demote the only one.
            if user.is_admin and user.tenant_id is None and new_tenant_id is not None:
                from sqlalchemy import func

                # Count-then-write: serialize with the same advisory
                # lock the capacity checks use, so two concurrent
                # demotions cannot both see count=2 and leave zero
                # system admins (the capacity check above only takes
                # the lock for active targets).
                serialize_user_capacity_checks(session)
                system_admin_count = session.exec(
                    select(func.count())
                    .select_from(User)
                    .where(User.is_admin == True, User.tenant_id == None)  # noqa: E711,E712
                ).one()
                if system_admin_count <= 1:
                    raise HTTPException(
                        status_code=400,
                        detail="Cannot demote the last system admin to a tenant",
                    )
            logger.warning(
                "Admin %s changed tenant for user %s: %s -> %s",
                _admin.user_id,
                user_id,
                user.tenant_id,
                new_tenant_id,
            )
            user.tenant_id = new_tenant_id

        if data.get("is_active") is True and not user.is_active:
            try:
                ensure_tenant_user_capacity(session, user.tenant_id)
            except TenantLimitExceededError as exc:
                raise limit_refusal(session, user.tenant_id, exc) from exc

        if str(user_id) == _admin.user_id:
            if "is_admin" in data and data["is_admin"] != user.is_admin:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot change your own admin privileges",
                )
            if "is_active" in data and data["is_active"] != user.is_active:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot change your own active status",
                )

        if (
            "is_admin" in data
            and data["is_admin"] != user.is_admin
            and settings.oidc_admin_groups
            and user.auth_provider == "oidc"
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "is_admin for OIDC users is managed by LODGE_OIDC_ADMIN_GROUPS. "
                    "Update the user's group membership in your IdP instead - "
                    "manual toggles here would be reverted on the user's next sign-in."
                ),
            )

        if data.get("is_admin") is False and user.is_admin:
            from sqlalchemy import func

            admin_count = session.exec(
                apply_tenant_filter(
                    select(func.count()).select_from(User).where(User.is_admin == True),  # noqa: E712
                    User,
                )
            ).one()
            if admin_count <= 1:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot remove the last admin",
                )

        if "is_admin" in data and data["is_admin"] != user.is_admin:
            logger.warning(
                "Admin %s changed is_admin for user %s to %s",
                _admin.user_id,
                user_id,
                data["is_admin"],
            )
        if "is_active" in data and data["is_active"] != user.is_active:
            logger.warning(
                "Admin %s changed is_active for user %s to %s",
                _admin.user_id,
                user_id,
                data["is_active"],
            )
        user_allowed_fields = {"display_name", "is_active", "is_admin"}
        apply_patch(user, data, allowed_fields=user_allowed_fields)
        session.add(user)
        # BEFORE the commit, so the boolean and the grant move together or not at
        # all. is_active matters here as much as is_admin: deactivating an admin
        # must drop the grant too, or reactivating them silently restores tenant
        # administration.
        sync_tenant_admin_grant(session, user)
        session.commit()
        session.refresh(user)
        record_event(
            session=session,
            event_type="admin.user.update",
            actor=_admin,
            target_type="user",
            target_id=str(user.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"email": user.email, "changed_fields": sorted(data.keys())},
        )
        return UserRead.model_validate(user)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: uuid.UUID,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> None:
    if str(user_id) == _admin.user_id:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete your own account",
        )
    with get_session() as session:
        user = get_or_404(session, User, user_id, detail="User not found")
        assert_row_tenant_visible(user.tenant_id, detail="User not found")
        require_admin_authority_over(session, _admin, user)
        if user.is_admin:
            from sqlalchemy import func

            admin_count = session.exec(
                apply_tenant_filter(
                    select(func.count()).select_from(User).where(User.is_admin == True),  # noqa: E712
                    User,
                )
            ).one()
            if admin_count <= 1:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot delete the last admin",
                )
        deleted_email = user.email
        deleted_was_admin = user.is_admin
        session.delete(user)
        session.commit()
        record_event(
            session=session,
            event_type="admin.user.delete",
            actor=_admin,
            target_type="user",
            target_id=str(user_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"email": deleted_email, "was_admin": deleted_was_admin},
        )
