"""Admin user creation route."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlmodel import select

from backend.api.admin_users.common import (
    actor_user_id,
    deliver_setup_link_email,
    validate_explicit_tenant_assignment,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    get_tenant_visible_or_404,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.groups.admin import require_membership_within_ceiling
from backend.core.auth.base import AuthUser
from backend.core.auth.local import hash_password
from backend.core.auth.password_setup import (
    PasswordPolicyError,
    build_password_setup_path,
    issue_password_setup_token,
    validate_new_password,
)
from backend.core.auth.system_admin import is_system_admin_request
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.access.groups import Group
from backend.models.access.users import User, UserCreate, UserRead
from backend.models.projects.projects import Project
from backend.modules.analytics import events as analytics_events
from backend.modules.billing.plan_limits import limit_refusal
from backend.modules.events.bus import build_domain_event, deferred_dispatch, publish_and_persist
from backend.modules.permissions import add_member_with_role_id, public_project_role
from backend.modules.permissions.groups import add_group_member
from backend.modules.permissions.role_definitions import (
    RoleNotAssignableError,
    require_assignable_role,
    resolved_capabilities,
)
from backend.modules.tenants.limits import (
    TenantLimitExceededError,
    ensure_tenant_user_capacity,
    infer_single_active_tenant_id,
)

router = APIRouter()


class ProjectGrant(BaseModel):
    project_id: uuid.UUID
    role_id: uuid.UUID


class InviteUserCreate(UserCreate):
    projects: list[ProjectGrant] = Field(default_factory=list)
    # Groups the person joins with the account. Membership confers each
    # group's project and tenant grants, so the same ceiling as adding a
    # member to the group applies.
    group_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)


class UserCreateResponse(UserRead):
    # Present ONLY when the link was not emailed (copy-the-link flow).
    # An emailed token stamps email_verified_at on consumption, so its
    # link is never echoed back for out-of-band relaying.
    password_setup_path: Optional[str] = None
    password_setup_expires_at: Optional[datetime] = None
    # Whether the setup link was emailed to the user. False + error set
    # means a sender is configured but the send failed; False + no error
    # means the deployment has no email delivery (copy-the-link flow).
    setup_email_sent: bool = False
    setup_email_error: Optional[str] = None


@router.post("/users", response_model=UserCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: InviteUserCreate,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> UserCreateResponse:
    should_issue_setup_link = body.issue_setup_link or body.password is None
    if body.password is not None:
        try:
            validate_new_password(body.password)
        except PasswordPolicyError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    with get_session() as session:
        # Binding precedence: explicit request (system admin only) >
        # ambient scope (tenant-bound admin / X-Tenant-Id) > the single
        # active tenant on a managed single-customer install. Without
        # the inference, every user a fresh box's bootstrap system
        # admin invites landed with no tenant at all.
        tenant_id: Optional[uuid.UUID]
        if body.tenant_id is not None:
            validate_explicit_tenant_assignment(session, _admin, body.tenant_id)
            tenant_id = body.tenant_id
        else:
            tenant_id = get_tenant_id() or infer_single_active_tenant_id(session)
        from backend.models.access.users import TenantMembership

        existing = session.exec(
            select(User).where(User.email == body.email).with_for_update()
        ).first()
        if existing is not None:
            if (
                not is_system_admin_request(_admin)
                or tenant_id is None
                or existing.tenant_id is None
                or not existing.is_active
                or existing.force_password_change
                or body.password is not None
                or session.exec(
                    select(TenantMembership).where(
                        TenantMembership.user_id == existing.id,
                        TenantMembership.tenant_id == tenant_id,
                    )
                ).first()
                is not None
            ):
                raise HTTPException(409, "This account cannot be added to the organization.")
            should_issue_setup_link = False
        try:
            ensure_tenant_user_capacity(session, tenant_id)
        except TenantLimitExceededError as exc:
            raise limit_refusal(session, tenant_id, exc) from exc
        grants = []
        seen_projects: set[uuid.UUID] = set()
        for grant in body.projects:
            if grant.project_id in seen_projects:
                raise HTTPException(status_code=400, detail="Duplicate project")
            seen_projects.add(grant.project_id)
            authz = verify_project_capability(
                session, grant.project_id, _admin, "project.member.manage"
            )
            verify_project_irb_active(
                session, grant.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
            )
            verify_project_export_controls(
                session,
                grant.project_id,
                user=_admin,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            project = session.get(Project, grant.project_id)
            if project is None or project.tenant_id != tenant_id:
                raise HTTPException(
                    status_code=400, detail="Project must belong to the user's tenant"
                )
            try:
                role = require_assignable_role(
                    session,
                    grant.role_id,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    scope="project",
                )
            except RoleNotAssignableError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if resolved_capabilities(role) - authz.capabilities:
                raise HTTPException(
                    status_code=403,
                    detail="A member cannot be granted capabilities you do not hold.",
                )
            grants.append((project, role))
        groups: list[Group] = []
        if len(set(body.group_ids)) != len(body.group_ids):
            raise HTTPException(status_code=400, detail="Duplicate group")
        for group_id in body.group_ids:
            group = get_tenant_visible_or_404(session, Group, group_id, "Group not found")
            if group.tenant_id != tenant_id:
                raise HTTPException(
                    status_code=400, detail="Group must belong to the user's tenant"
                )
            require_membership_within_ceiling(session, group, _admin)
            groups.append(group)
        user = existing or User(
            email=body.email,
            display_name=body.display_name,
            hashed_password=hash_password(body.password) if body.password is not None else None,
            force_password_change=True,
            tenant_id=tenant_id,
        )
        try:
            if existing is not None:
                session.add(TenantMembership(user_id=user.id, tenant_id=tenant_id))
            else:
                session.add(user)
            session.flush()
            setup_path: str | None = None
            setup_expires_at: datetime | None = None
            setup_token = None
            if should_issue_setup_link:
                plaintext, setup_token = issue_password_setup_token(
                    session,
                    user=user,
                    created_by_user_id=actor_user_id(_admin),
                )
                setup_path = build_password_setup_path(plaintext)
                setup_expires_at = setup_token.expires_at
            with deferred_dispatch():
                for project, role in grants:
                    added_by = parse_actor(_admin)
                    add_member_with_role_id(
                        session,
                        project_id=project.id,
                        user_id=user.id,
                        role_id=role.id,
                        added_by=added_by,
                    )
                    publish_and_persist(
                        session,
                        build_domain_event(
                            verb="project.member.added",
                            actor_id=added_by,
                            project_id=project.id,
                            tenant_id=project.tenant_id,
                            payload={
                                "user_id": str(user.id),
                                "role": public_project_role(role.key),
                                "role_id": str(role.id),
                                "role_name": role.name,
                            },
                        ),
                    )
                for group in groups:
                    add_group_member(
                        session,
                        group_id=group.id,
                        user_id=user.id,
                        added_by=parse_actor(_admin),
                        tenant_id=group.tenant_id,
                    )
                analytics_events.teammate_invited(
                    tenant_id=tenant_id,
                    user_id=actor_user_id(_admin),
                    project_count=len(grants),
                    session=session,
                )
                session.commit()
        except Exception:
            session.rollback()
            raise
        session.refresh(user)
        # Email AFTER the commit so a provider failure can never roll
        # back the user; the response reports the outcome and the admin
        # UI falls back to the copy-the-link flow.
        email_sent = False
        email_error: str | None = None
        if setup_token is not None and setup_path is not None:
            email_sent, email_error = await deliver_setup_link_email(
                session,
                user=user,
                setup_token=setup_token,
                setup_path=setup_path,
            )
        record_event(
            session=session,
            event_type="admin.user.create",
            actor=_admin,
            target_type="user",
            target_id=str(user.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "email": user.email,
                "display_name": user.display_name,
                "force_password_change": user.force_password_change,
                "existing_account": existing is not None,
                "tenant_id": str(tenant_id),
                "setup_link_issued": should_issue_setup_link,
                "setup_email_sent": email_sent,
                "group_ids": [str(group.id) for group in groups],
            },
        )
        data = UserRead.model_validate(user).model_dump()
        if existing is not None:
            data.update(tenant_id=tenant_id, is_admin=False)
        return UserCreateResponse(
            **data,
            password_setup_path=None if email_sent else setup_path,
            password_setup_expires_at=setup_expires_at,
            setup_email_sent=email_sent,
            setup_email_error=email_error,
        )
