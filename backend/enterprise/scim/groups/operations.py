"""SCIM Group persistence operations."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.access.groups import Group
from backend.models.access.scim_group_role_mappings import ScimGroupRoleMapping
from backend.models.access.scim_idp_groups import ScimIdpGroup
from backend.models.access.users import User

from .grants import _apply_mapping_grants
from .members import _resolve_member_user_ids, _sync_lodge_group_members


def _tenant_id_for_user(session: Session, user_id: uuid.UUID) -> Optional[uuid.UUID]:
    """Best-effort tenant lookup for a user."""
    user = session.get(User, user_id)
    if user is None:
        return None
    return getattr(user, "tenant_id", None)


def _resolve_tenant_for_group_push(session: Session, member_ids: list[str]) -> Optional[uuid.UUID]:
    """Pick the tenant a Group push lands under from the first resolved member."""
    for raw_uid in member_ids:
        try:
            uid = uuid.UUID(raw_uid)
        except (ValueError, TypeError):
            continue
        tenant_id = _tenant_id_for_user(session, uid)
        if tenant_id is not None:
            return tenant_id
    return None


def upsert_group_from_scim(
    session: Session,
    scim_resource: dict[str, Any],
    *,
    snapshot_id: Optional[uuid.UUID] = None,
) -> tuple[ScimIdpGroup, list[uuid.UUID]]:
    """Cache the SCIM Group push and apply any matching role mapping."""
    idp_group_id = (
        scim_resource.get("externalId")
        or scim_resource.get("id")
        or scim_resource.get("displayName")
    )
    if not idp_group_id:
        raise ValueError("SCIM Group payload is missing externalId/id/displayName")
    idp_group_id = str(idp_group_id).strip()
    display_name = scim_resource.get("displayName") or idp_group_id

    initial_members = _resolve_member_user_ids(session, scim_resource)

    now = datetime.now(timezone.utc)
    snapshot: Optional[ScimIdpGroup]
    if snapshot_id is not None:
        snapshot = session.get(ScimIdpGroup, snapshot_id)
    else:
        snapshot = None

    if snapshot is not None:
        tenant_id = snapshot.tenant_id
    else:
        tenant_id = _resolve_tenant_for_group_push(session, initial_members)
        if tenant_id is None:
            from backend.core.middleware.tenant_context import get_tenant_id

            tenant_id = get_tenant_id()
        if tenant_id is None:
            raise ValueError(
                "SCIM Group push could not resolve a tenant. Make sure at "
                "least one member User has been pushed first."
            )
        snapshot = session.scalar(
            select(ScimIdpGroup).where(
                col(ScimIdpGroup.tenant_id) == tenant_id,
                col(ScimIdpGroup.idp_group_id) == idp_group_id,
            )
        )

    member_ids = _resolve_member_user_ids(session, scim_resource, expected_tenant_id=tenant_id)
    if snapshot is None:
        snapshot = ScimIdpGroup(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            idp_group_id=idp_group_id,
            display_name=display_name,
            member_user_ids=member_ids,
            last_seen_at=now,
        )
        session.add(snapshot)
    else:
        snapshot.tenant_id = tenant_id
        snapshot.idp_group_id = idp_group_id
        snapshot.display_name = display_name
        snapshot.member_user_ids = member_ids
        snapshot.last_seen_at = now
        snapshot.updated_at = now
        session.add(snapshot)
    session.flush()

    mapping = session.scalar(
        select(ScimGroupRoleMapping).where(
            col(ScimGroupRoleMapping.tenant_id) == tenant_id,
            col(ScimGroupRoleMapping.idp_group_id) == idp_group_id,
        )
    )
    promoted: list[uuid.UUID] = []
    if mapping is not None:
        if mapping.lodge_group_id is not None:
            lodge_group = session.get(Group, mapping.lodge_group_id)
            if lodge_group is not None:
                if lodge_group.external_id != idp_group_id:
                    lodge_group.external_id = idp_group_id
                    session.add(lodge_group)
                _sync_lodge_group_members(
                    session,
                    lodge_group=lodge_group,
                    member_user_ids=member_ids,
                )
        promoted = _apply_mapping_grants(
            session,
            member_user_ids=member_ids,
            mapping=mapping,
        )

    session.commit()
    session.refresh(snapshot)
    return snapshot, promoted


def list_groups_for_scim(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    start_index: int = 1,
    count: int = 100,
    filter_display: Optional[str] = None,
) -> tuple[list[ScimIdpGroup], int]:
    """SCIM list-groups against the cached snapshot."""
    base = select(ScimIdpGroup)
    count_stmt = select(func.count()).select_from(ScimIdpGroup)
    if tenant_id is not None:
        base = base.where(col(ScimIdpGroup.tenant_id) == tenant_id)
        count_stmt = count_stmt.where(col(ScimIdpGroup.tenant_id) == tenant_id)
    if filter_display:
        base = base.where(col(ScimIdpGroup.display_name) == filter_display)
        count_stmt = count_stmt.where(col(ScimIdpGroup.display_name) == filter_display)
    total = int(session.execute(count_stmt).scalar() or 0)
    offset = max(start_index - 1, 0)
    rows = session.scalars(
        base.order_by(col(ScimIdpGroup.display_name)).offset(offset).limit(count)
    ).all()
    return list(rows), total


def delete_group_from_scim(session: Session, snapshot_id: uuid.UUID) -> Optional[ScimIdpGroup]:
    """Remove the cached snapshot while preserving operator-owned mappings."""
    snapshot = session.get(ScimIdpGroup, snapshot_id)
    if snapshot is None:
        return None
    session.delete(snapshot)
    session.commit()
    return snapshot
