"""SCIM group-to-role mapping CRUD + drift report.

Operators manage these mappings via /api/admin/scim/group-role-mappings.
The drift report at /api/admin/scim/drift joins the mappings against
the cached IdP-group snapshots (``scim_idp_groups``) and the current
``User.is_admin`` state, so the admin can see at a glance:

1. IdP groups that have been pushed but have no mapping configured.
2. Mappings whose IdP group hasn't appeared in a SCIM push within
   the staleness window (default 7 days).
3. Users currently ``is_admin=True`` who don't appear in any
   ``grants_admin`` mapping (silent-promotion drift) or who appear in
   one but lost the bit (demotion that didn't fire).
4. IdP-group members who haven't been provisioned as Lodge users yet.

The drift report is bounded server-side — large tenants with tens of
thousands of IdP groups would otherwise hang an admin page render.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.access.groups import Group
from backend.models.access.scim_group_role_mappings import (
    ScimGroupRoleMapping,
    ScimGroupRoleMappingCreate,
    ScimGroupRoleMappingUpdate,
)
from backend.models.access.scim_idp_groups import ScimIdpGroup
from backend.models.access.users import User


class MappingNotFoundError(LookupError):
    pass


def list_mappings(session: Session, *, tenant_id: uuid.UUID) -> list[ScimGroupRoleMapping]:
    rows = session.scalars(
        select(ScimGroupRoleMapping)
        .where(col(ScimGroupRoleMapping.tenant_id) == tenant_id)
        .order_by(col(ScimGroupRoleMapping.idp_group_display))
    ).all()
    return list(rows)


def get_mapping(
    session: Session, *, tenant_id: uuid.UUID, mapping_id: uuid.UUID
) -> Optional[ScimGroupRoleMapping]:
    return session.scalar(
        select(ScimGroupRoleMapping).where(
            col(ScimGroupRoleMapping.id) == mapping_id,
            col(ScimGroupRoleMapping.tenant_id) == tenant_id,
        )
    )


def _validate_lodge_group(
    session: Session, *, tenant_id: uuid.UUID, lodge_group_id: Optional[uuid.UUID]
) -> None:
    """If ``lodge_group_id`` is set, the row must exist in the same
    tenant — preventing a mapping in tenant A from binding to a Group
    that lives in tenant B (a cross-tenant authorization side channel).
    """
    if lodge_group_id is None:
        return
    grp = session.get(Group, lodge_group_id)
    if grp is None or grp.tenant_id != tenant_id:
        raise ValueError(f"Lodge group {lodge_group_id} not found in tenant {tenant_id}.")


def create_mapping(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    body: ScimGroupRoleMappingCreate,
    actor_id: Optional[uuid.UUID] = None,
) -> ScimGroupRoleMapping:
    _validate_lodge_group(session, tenant_id=tenant_id, lodge_group_id=body.lodge_group_id)
    row = ScimGroupRoleMapping(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        idp_group_id=body.idp_group_id.strip(),
        idp_group_display=(body.idp_group_display or body.idp_group_id).strip(),
        lodge_group_id=body.lodge_group_id,
        grants_admin=body.grants_admin,
        created_by=actor_id,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def update_mapping(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    mapping_id: uuid.UUID,
    body: ScimGroupRoleMappingUpdate,
) -> ScimGroupRoleMapping:
    row = get_mapping(session, tenant_id=tenant_id, mapping_id=mapping_id)
    if row is None:
        raise MappingNotFoundError(f"Mapping {mapping_id} not found in tenant {tenant_id}.")
    if body.lodge_group_id is not None:
        _validate_lodge_group(session, tenant_id=tenant_id, lodge_group_id=body.lodge_group_id)
    if body.idp_group_display is not None:
        row.idp_group_display = body.idp_group_display.strip()
    if body.lodge_group_id is not None:
        row.lodge_group_id = body.lodge_group_id
    if body.grants_admin is not None:
        row.grants_admin = body.grants_admin
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def delete_mapping(session: Session, *, tenant_id: uuid.UUID, mapping_id: uuid.UUID) -> bool:
    row = get_mapping(session, tenant_id=tenant_id, mapping_id=mapping_id)
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


# ---------------------------------------------------------------------------
# Drift report
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DriftBucketEntry:
    label: str
    detail: str
    idp_group_id: Optional[str] = None
    user_id: Optional[uuid.UUID] = None


@dataclass
class DriftReport:
    unmapped_idp_groups: list[DriftBucketEntry] = field(default_factory=list)
    stale_mappings: list[DriftBucketEntry] = field(default_factory=list)
    role_mismatches: list[DriftBucketEntry] = field(default_factory=list)
    unprovisioned_members: list[DriftBucketEntry] = field(default_factory=list)
    truncated: bool = False


_DRIFT_BUCKET_CAP = 500
_DRIFT_DEFAULT_STALE_DAYS = 7


def build_drift_report(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    stale_days: int = _DRIFT_DEFAULT_STALE_DAYS,
    cap: int = _DRIFT_BUCKET_CAP,
) -> DriftReport:
    """Compute the four drift buckets for ``tenant_id``.

    Each bucket is capped at ``cap`` rows; ``DriftReport.truncated``
    is True when any bucket hit the cap. The cap is mandatory — Azure
    AD tenants commonly publish 10k+ groups, and an unbounded join
    here would lock the admin page.
    """
    report = DriftReport()
    cutoff = datetime.now(timezone.utc) - timedelta(days=stale_days)

    snapshots = list(
        session.scalars(
            select(ScimIdpGroup)
            .where(col(ScimIdpGroup.tenant_id) == tenant_id)
            .order_by(col(ScimIdpGroup.display_name))
        )
    )
    mappings = list_mappings(session, tenant_id=tenant_id)
    mapping_by_group_id = {m.idp_group_id: m for m in mappings}

    # Bucket 1: IdP groups with no mapping.
    for snap in snapshots:
        if snap.idp_group_id in mapping_by_group_id:
            continue
        if len(report.unmapped_idp_groups) >= cap:
            report.truncated = True
            break
        report.unmapped_idp_groups.append(
            DriftBucketEntry(
                label=snap.display_name or snap.idp_group_id,
                detail=(
                    f"{len(snap.member_user_ids)} members, last seen "
                    f"{snap.last_seen_at.isoformat()}"
                ),
                idp_group_id=snap.idp_group_id,
            )
        )

    # Bucket 2: stale mappings (not refreshed within the window).
    snapshot_by_group_id = {s.idp_group_id: s for s in snapshots}
    for mapping in mappings:
        mapping_snap = snapshot_by_group_id.get(mapping.idp_group_id)
        seen = mapping_snap.last_seen_at if mapping_snap is not None else None
        if seen is None or seen < cutoff:
            if len(report.stale_mappings) >= cap:
                report.truncated = True
                break
            detail = "Never pushed by IdP" if seen is None else f"Last seen {seen.isoformat()}"
            report.stale_mappings.append(
                DriftBucketEntry(
                    label=mapping.idp_group_display or mapping.idp_group_id,
                    detail=detail,
                    idp_group_id=mapping.idp_group_id,
                )
            )

    # Bucket 3: role mismatches. Compute the set of users who should
    # be admin per IdP membership of any grants_admin mapping, then
    # diff against current is_admin state.
    expected_admins: set[uuid.UUID] = set()
    for mapping in mappings:
        if not mapping.grants_admin:
            continue
        admin_snap = snapshot_by_group_id.get(mapping.idp_group_id)
        if admin_snap is None:
            continue
        for raw_uid in admin_snap.member_user_ids:
            try:
                expected_admins.add(uuid.UUID(raw_uid))
            except (ValueError, TypeError):
                continue

    current_admin_rows = list(
        session.scalars(
            select(User).where(
                col(User.is_admin) == True,  # noqa: E712
                col(User.tenant_id) == tenant_id,
            )
        )
    )
    current_admin_ids = {u.id for u in current_admin_rows}

    # Promoted but shouldn't be: is_admin=True with no grants_admin
    # group covering them.
    for admin_user in current_admin_rows:
        if admin_user.id in expected_admins:
            continue
        if len(report.role_mismatches) >= cap:
            report.truncated = True
            break
        report.role_mismatches.append(
            DriftBucketEntry(
                label=admin_user.email,
                detail="Currently admin; no grants_admin mapping covers this user",
                user_id=admin_user.id,
            )
        )

    # Bulk-fetch every user referenced by any snapshot so buckets 3
    # and 4 don't `session.get(User, uid)` per row (Azure tenants push
    # 10k+ memberships — a per-row roundtrip locks the page).
    all_member_uids: set[uuid.UUID] = set(expected_admins)
    for snap in snapshots:
        for raw_uid in snap.member_user_ids:
            try:
                all_member_uids.add(uuid.UUID(raw_uid))
            except (ValueError, TypeError):
                continue
    known_users: dict[uuid.UUID, User] = {}
    if all_member_uids:
        for u in session.scalars(select(User).where(col(User.id).in_(all_member_uids))):
            known_users[u.id] = u

    # Should be admin but aren't.
    for uid in expected_admins:
        if uid in current_admin_ids:
            continue
        if len(report.role_mismatches) >= cap:
            report.truncated = True
            break
        missing_user = known_users.get(uid)
        report.role_mismatches.append(
            DriftBucketEntry(
                label=missing_user.email if missing_user is not None else str(uid),
                detail="grants_admin mapping covers this user but is_admin=False",
                user_id=uid,
            )
        )

    # Bucket 4: IdP-group members who don't yet exist as Lodge users.
    for snap in snapshots:
        for raw_uid in snap.member_user_ids:
            try:
                uid = uuid.UUID(raw_uid)
            except (ValueError, TypeError):
                continue
            if uid in known_users:
                continue
            if len(report.unprovisioned_members) >= cap:
                report.truncated = True
                break
            report.unprovisioned_members.append(
                DriftBucketEntry(
                    label=str(uid),
                    detail=f"Member of {snap.display_name or snap.idp_group_id}",
                    idp_group_id=snap.idp_group_id,
                    user_id=uid,
                )
            )
        if report.truncated:
            break

    return report


__all__ = [
    "DriftBucketEntry",
    "DriftReport",
    "MappingNotFoundError",
    "build_drift_report",
    "create_mapping",
    "delete_mapping",
    "get_mapping",
    "list_mappings",
    "update_mapping",
]
