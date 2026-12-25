"""SCIM Group member resolution and Lodge Group reconciliation."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.models.access.groups import Group, GroupMember
from backend.models.access.users import User

from .types import _MAX_MEMBERS_PER_GROUP, TooManyMembersError


def _resolve_member_user_ids(
    session: Session,
    scim_resource: dict[str, Any],
    *,
    expected_tenant_id: Optional[uuid.UUID] = None,
) -> list[str]:
    """Resolve SCIM member refs into Lodge user UUID strings."""
    raw_members = scim_resource.get("members") or []
    if not isinstance(raw_members, list):
        return []
    if len(raw_members) > _MAX_MEMBERS_PER_GROUP:
        raise TooManyMembersError(
            f"Group push has {len(raw_members)} members; "
            f"cap is {_MAX_MEMBERS_PER_GROUP}. Split the IdP group."
        )
    out: list[str] = []
    for entry in raw_members:
        if not isinstance(entry, dict):
            continue
        ref = entry.get("value") or entry.get("$ref")
        if not ref:
            continue
        try:
            uid = uuid.UUID(str(ref).split("/")[-1])
        except (ValueError, AttributeError):
            continue
        user = session.get(User, uid)
        if user is None:
            continue
        if expected_tenant_id is not None and user.tenant_id != expected_tenant_id:
            continue
        out.append(str(uid))
    return out


def _sync_lodge_group_members(
    session: Session,
    *,
    lodge_group: Group,
    member_user_ids: list[str],
) -> None:
    """Reconcile ``GroupMember`` rows against the SCIM-pushed list."""
    target_ids = set()
    for raw in member_user_ids:
        try:
            target_ids.add(uuid.UUID(raw))
        except (ValueError, TypeError):
            continue

    existing_rows = list(
        session.scalars(select(GroupMember).where(col(GroupMember.group_id) == lodge_group.id))
    )
    existing_ids = {r.user_id for r in existing_rows}

    for to_add in target_ids - existing_ids:
        session.add(
            GroupMember(
                id=uuid.uuid4(),
                group_id=lodge_group.id,
                user_id=to_add,
                tenant_id=lodge_group.tenant_id,
            )
        )
    for row in existing_rows:
        if row.user_id not in target_ids:
            session.delete(row)
    session.flush()
