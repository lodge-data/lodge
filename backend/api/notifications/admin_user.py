"""Admin CRUD for another user's notification subscriptions.

Mirrors ``backend/api/notifications/subscriptions.py`` (the self-serve
surface) but keyed on a path parameter ``user_id`` instead of the
caller. Gated on ``tenant.communication.manage``; a tenant-scoped caller manages
only users in their own tenant, a system admin manages any user's
subscriptions. The service layer
(``backend/modules/notifications/subscriptions.py``) is shared with
the self-serve surface; only the permission check differs.

Scope: admin creates subscriptions on behalf of the subject user
without needing that user's consent flow. Appropriate for onboarding
(new hire joins, set up their defaults) and for compliance (force a
specific admin to watch a sensitive project). The subject doesn't see
who created the row today — audit-trail attribution lands with the
audit log when admin mutations are recorded.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, get_tenant_visible_or_404
from backend.api.notifications.subscriptions import (
    SubscriptionCreate,
    SubscriptionRead,
    SubscriptionUpdate,
    _domain_error,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.models.communications.notification_subscriptions import NotificationSubscription
from backend.models.projects.projects import Project
from backend.modules.notifications.subscriptions import (
    DuplicateSubscriptionError,
    UnknownDeliveryError,
    create_subscription,
    delete_subscription,
    get_subscription,
    list_user_subscriptions,
    pause_subscription,
    resume_subscription,
    update_subscription,
)

router = APIRouter(prefix="/admin/users", tags=["admin", "notifications"])


def _sub_or_404(
    session, subscription_id: uuid.UUID, user_id: uuid.UUID
) -> NotificationSubscription:
    """Fetch a subscription scoped to the given user_id, otherwise 404.

    Admin routes key on the path's user_id so editing another user's
    subscription accidentally (by guessing an id under the wrong
    parent) is structurally impossible.
    """
    row = get_subscription(session, subscription_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return row


@router.get(
    "/{user_id}/subscriptions",
    response_model=list[SubscriptionRead],
)
def admin_list(
    user_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> list[SubscriptionRead]:
    with get_session() as session:
        get_tenant_visible_or_404(session, User, user_id, "User not found")
        rows = list_user_subscriptions(session, user_id)
        return [SubscriptionRead.model_validate(r) for r in rows]


@router.post(
    "/{user_id}/subscriptions",
    response_model=SubscriptionRead,
    status_code=201,
)
def admin_create(
    user_id: uuid.UUID,
    body: SubscriptionCreate,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> SubscriptionRead:
    with get_session() as session:
        get_tenant_visible_or_404(session, User, user_id, "User not found")
        # Validate project existence up-front — an unknown project_id
        # would otherwise surface as a raw 500 from the FK constraint.
        # A tenant-scoped admin cannot subscribe a user to another tenant's
        # project; it reads as an unknown project, same as a missing id.
        project = session.get(Project, body.project_id)
        caller_tenant = get_tenant_id()
        if project is None or (caller_tenant is not None and project.tenant_id != caller_tenant):
            raise HTTPException(status_code=400, detail="Unknown project_id")
        try:
            row = create_subscription(
                session,
                user_id=user_id,
                project_id=body.project_id,
                delivery=body.delivery,
                asset_kind=body.asset_kind,
                asset_id=body.asset_id,
                verb_patterns=body.verb_patterns,
            )
            session.commit()
            session.refresh(row)
        except (UnknownDeliveryError, DuplicateSubscriptionError, ValueError) as exc:
            raise _domain_error(exc) from exc
    return SubscriptionRead.model_validate(row)


@router.patch(
    "/{user_id}/subscriptions/{subscription_id}",
    response_model=SubscriptionRead,
)
def admin_patch(
    user_id: uuid.UUID,
    subscription_id: uuid.UUID,
    body: SubscriptionUpdate,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> SubscriptionRead:
    with get_session() as session:
        get_tenant_visible_or_404(session, User, user_id, "User not found")
        _sub_or_404(session, subscription_id, user_id)
        try:
            row = update_subscription(
                session,
                subscription_id,
                delivery=body.delivery,
                verb_patterns=body.verb_patterns,
            )
            session.commit()
            session.refresh(row)
        except (UnknownDeliveryError, DuplicateSubscriptionError, ValueError) as exc:
            raise _domain_error(exc) from exc
    return SubscriptionRead.model_validate(row)


@router.post(
    "/{user_id}/subscriptions/{subscription_id}/pause",
    response_model=SubscriptionRead,
)
def admin_pause(
    user_id: uuid.UUID,
    subscription_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> SubscriptionRead:
    with get_session() as session:
        get_tenant_visible_or_404(session, User, user_id, "User not found")
        _sub_or_404(session, subscription_id, user_id)
        row = pause_subscription(session, subscription_id)
        session.commit()
        session.refresh(row)
    return SubscriptionRead.model_validate(row)


@router.post(
    "/{user_id}/subscriptions/{subscription_id}/resume",
    response_model=SubscriptionRead,
)
def admin_resume(
    user_id: uuid.UUID,
    subscription_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> SubscriptionRead:
    with get_session() as session:
        get_tenant_visible_or_404(session, User, user_id, "User not found")
        _sub_or_404(session, subscription_id, user_id)
        row = resume_subscription(session, subscription_id)
        session.commit()
        session.refresh(row)
    return SubscriptionRead.model_validate(row)


@router.delete(
    "/{user_id}/subscriptions/{subscription_id}",
    status_code=204,
)
def admin_delete(
    user_id: uuid.UUID,
    subscription_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> None:
    with get_session() as session:
        get_tenant_visible_or_404(session, User, user_id, "User not found")
        _sub_or_404(session, subscription_id, user_id)
        delete_subscription(session, subscription_id)
        session.commit()
