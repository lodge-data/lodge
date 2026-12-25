"""SCIM role-grant evaluation for mapped IdP groups."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.models.access.scim_group_role_mappings import ScimGroupRoleMapping
from backend.models.access.users import User
from backend.modules.permissions.tenant_roles import sync_tenant_admin_grant

logger = logging.getLogger(__name__)


def _apply_mapping_grants(
    session: Session,
    *,
    member_user_ids: list[str],
    mapping: ScimGroupRoleMapping,
) -> list[uuid.UUID]:
    """Apply a mapping's grants to every resolved member."""
    if not mapping.grants_admin:
        return []

    changed: list[uuid.UUID] = []
    for raw in member_user_ids:
        try:
            uid = uuid.UUID(raw)
        except (ValueError, TypeError):
            continue
        user = session.get(User, uid)
        if user is None or user.is_admin:
            continue
        user.is_admin = True
        user.updated_at = datetime.now(timezone.utc)
        session.add(user)
        # Same transaction as the boolean: the grant is the record a converted
        # admin route actually reads, so a promotion that only set is_admin would
        # leave the new admin unable to reach the surfaces they were promoted for.
        sync_tenant_admin_grant(session, user)
        changed.append(uid)
    return changed


def _is_last_admin(session: Session, *, tenant_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Return True when ``user_id`` is the only active admin in the tenant."""
    admins = session.scalars(
        select(User.id)
        .where(
            col(User.tenant_id) == tenant_id,
            col(User.is_admin) == True,  # noqa: E712
            col(User.is_active) == True,  # noqa: E712
        )
        .with_for_update()
    ).all()
    return set(admins) == {user_id}


def revoke_admin_if_safe(session: Session, *, user_id: uuid.UUID) -> bool:
    """Demote a SCIM-provisioned admin unless doing so would remove the last admin."""
    user = session.get(User, user_id)
    if user is None or not user.is_admin:
        return False
    tenant_id = getattr(user, "tenant_id", None)
    if tenant_id is not None and _is_last_admin(session, tenant_id=tenant_id, user_id=user_id):
        logger.warning(
            "SCIM mapping evaluator declined to demote %s (last admin in tenant %s)",
            user_id,
            tenant_id,
        )
        return False
    user.is_admin = False
    user.updated_at = datetime.now(timezone.utc)
    session.add(user)
    # The permissive direction, and the one that matters: without this the
    # demoted user keeps the grant and keeps administering the tenant.
    sync_tenant_admin_grant(session, user)
    return True
