"""SCIM 2.0 ↔ Lodge User translation.

Maps the SCIM Core User resource (RFC 7643 §4.1) to and from our
``User`` model. The mapping is intentionally narrow — we read only the
fields the lifecycle path actually uses (userName, emails, name,
active) and ignore SCIM extensions an IdP might send."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.billing.plan_features import check_plan_includes
from backend.modules.tenants.limits import ensure_tenant_user_capacity


def _extract_email(scim_resource: dict[str, Any]) -> Optional[str]:
    emails = scim_resource.get("emails") or []
    if isinstance(emails, list):
        primary = next(
            (e for e in emails if isinstance(e, dict) and e.get("primary")),
            None,
        )
        candidate = primary or (emails[0] if emails else None)
        if isinstance(candidate, dict) and candidate.get("value"):
            return str(candidate["value"]).strip().lower()
    user_name = scim_resource.get("userName")
    if user_name:
        candidate = str(user_name).strip()
        if "@" in candidate:
            return candidate.lower()
    return None


def _extract_display_name(scim_resource: dict[str, Any]) -> str:
    direct = scim_resource.get("displayName")
    if direct:
        return str(direct).strip()
    name = scim_resource.get("name") or {}
    if isinstance(name, dict):
        given = (name.get("givenName") or "").strip()
        family = (name.get("familyName") or "").strip()
        if given or family:
            return f"{given} {family}".strip()
    email = _extract_email(scim_resource) or ""
    return email.split("@")[0] if email else ""


def user_to_scim_resource(user: User, base_url: str) -> dict[str, Any]:
    """Render a User row as a SCIM 2.0 Core User resource."""
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
        "id": str(user.id),
        "userName": user.email,
        "displayName": user.display_name,
        "name": {"formatted": user.display_name},
        "emails": [{"value": user.email, "primary": True, "type": "work"}],
        "active": user.is_active,
        "meta": {
            "resourceType": "User",
            "created": user.created_at.isoformat() if user.created_at else None,
            "lastModified": user.updated_at.isoformat() if user.updated_at else None,
            "location": f"{base_url.rstrip('/')}/Users/{user.id}",
        },
    }


def _resolve_scim_tenant_id(session: Session) -> Optional[uuid.UUID]:
    """Resolve tenant scope for SCIM user provisioning.

    SCIM bearer auth is deployment-level today. If a request already
    carries a tenant context, honor it; otherwise a single-customer
    managed deployment with exactly one active tenant can safely bind
    SCIM-created users to that tenant. Multi-tenant deployments must
    set tenant context explicitly before user provisioning.
    """
    from backend.core.middleware.tenant_context import get_tenant_id

    tenant_id = get_tenant_id()
    if tenant_id is not None:
        return tenant_id
    rows = list(session.scalars(select(Tenant.id).where(col(Tenant.deleted_at).is_(None)).limit(2)))
    return rows[0] if len(rows) == 1 else None


def create_user_from_scim(session: Session, scim_resource: dict[str, Any]) -> tuple[User, bool]:
    """Provision from a SCIM POST. Returns (user, created) — created is
    False on idempotent re-create against an existing email so an IdP
    that retries POST after a transient timeout gets the existing row
    instead of a 409."""
    email = _extract_email(scim_resource)
    if not email:
        raise ValueError("SCIM payload is missing a usable email/userName")
    display_name = _extract_display_name(scim_resource)
    active = bool(scim_resource.get("active", True))

    existing_stmt = select(User).where(func.lower(User.email) == email)
    existing = session.exec(existing_stmt).first()
    if existing is not None:
        if existing.display_name != display_name and display_name:
            existing.display_name = display_name
        if existing.is_active != active:
            if active:
                check_plan_includes(session, existing.tenant_id, "scim")
                ensure_tenant_user_capacity(session, existing.tenant_id)
            existing.is_active = active
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing, False

    tenant_id = _resolve_scim_tenant_id(session)
    if active:
        # Offboarding always works; adding or reactivating users needs SCIM in the plan.
        check_plan_includes(session, tenant_id, "scim")
        ensure_tenant_user_capacity(session, tenant_id)
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=display_name or email.split("@")[0],
        # SCIM-provisioned users are managed externally; mark as oidc so
        # the manual is_admin toggle in /admin/users falls under the
        # group-sync guard if it's active.
        auth_provider="oidc",
        is_active=active,
        is_admin=False,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    # If a Group push for this user has already landed, apply
    # the relevant mappings now so the new user immediately gets the
    # admin / Lodge-Group bindings the IdP would otherwise have to
    # re-push to trigger.
    _apply_existing_mappings_to_user(session, user)
    return user, True


def _apply_existing_mappings_to_user(session: Session, user: User) -> None:
    """Walk every cached IdP-group snapshot and apply the matching
    mapping's grants when the new user appears in its members list.
    No-op when no snapshot covers this user.
    """
    from sqlmodel import col

    from backend.enterprise.scim.groups import _apply_mapping_grants, _sync_lodge_group_members
    from backend.models.access.groups import Group
    from backend.models.access.scim_group_role_mappings import ScimGroupRoleMapping
    from backend.models.access.scim_idp_groups import ScimIdpGroup

    if user.tenant_id is None:
        # No tenant context to bind against; SCIM-provisioned users
        # without a tenant_id (legacy single-tenant installs) won't
        # have any tenant-scoped snapshots to apply.
        return
    user_id_str = str(user.id)
    snapshots = list(
        session.scalars(select(ScimIdpGroup).where(col(ScimIdpGroup.tenant_id) == user.tenant_id))
    )
    if not snapshots:
        return
    for snap in snapshots:
        if user_id_str not in snap.member_user_ids:
            continue
        mapping = session.scalar(
            select(ScimGroupRoleMapping).where(
                col(ScimGroupRoleMapping.tenant_id) == user.tenant_id,
                col(ScimGroupRoleMapping.idp_group_id) == snap.idp_group_id,
            )
        )
        if mapping is None:
            continue
        if mapping.lodge_group_id is not None:
            lodge_group = session.get(Group, mapping.lodge_group_id)
            if lodge_group is not None:
                _sync_lodge_group_members(
                    session,
                    lodge_group=lodge_group,
                    member_user_ids=list(snap.member_user_ids),
                )
        _apply_mapping_grants(
            session,
            member_user_ids=[user_id_str],
            mapping=mapping,
        )
    session.commit()


def patch_user_from_scim(
    session: Session, user_id: uuid.UUID, scim_patch: dict[str, Any]
) -> Optional[User]:
    """Apply a SCIM PATCH (RFC 7644 §3.5.2). Honors the subset
    enterprise IdPs actually send for offboarding: replace active,
    replace displayName, and no-path replace with a partial resource.
    Unsupported operations fail closed with ``ValueError`` so an IdP
    mismatch does not look like a successful lifecycle update."""
    user = session.get(User, user_id)
    if user is None:
        return None
    operations = scim_patch.get("Operations") or scim_patch.get("operations") or []
    if not isinstance(operations, list):
        raise ValueError("SCIM PATCH Operations must be a list")
    changed = False
    will_activate = False
    for op in operations:
        if not isinstance(op, dict):
            raise ValueError("SCIM PATCH operations must be objects")
        verb = str(op.get("op", "")).lower()
        if verb not in {"replace", "add"}:
            raise ValueError(f"Unsupported SCIM PATCH op: {op.get('op')}")
        path = op.get("path")
        value = op.get("value")
        if path == "active":
            next_active = bool(value)
            will_activate = will_activate or (next_active and not user.is_active)
            user.is_active = next_active
            changed = True
        elif path in {"displayName", "name.formatted"}:
            user.display_name = str(value).strip() or user.display_name
            changed = True
        elif path is None and isinstance(value, dict):
            if "active" in value:
                next_active = bool(value["active"])
                will_activate = will_activate or (next_active and not user.is_active)
                user.is_active = next_active
                changed = True
            if value.get("displayName"):
                user.display_name = str(value["displayName"]).strip()
                changed = True
        else:
            raise ValueError(f"Unsupported SCIM PATCH path: {path}")
    if changed:
        if will_activate:
            check_plan_includes(session, user.tenant_id, "scim")
            ensure_tenant_user_capacity(session, user.tenant_id)
        session.add(user)
        session.commit()
        session.refresh(user)
    return user


def soft_delete_user_for_scim(session: Session, user_id: uuid.UUID) -> Optional[User]:
    """SCIM DELETE = soft-delete via is_active=false. Preserves the row
    for audit + foreign-key integrity; existing JWTs die at the next
    validate because is_active is checked server-side."""
    user = session.get(User, user_id)
    if user is None:
        return None
    if user.is_active:
        user.is_active = False
        session.add(user)
        session.commit()
        session.refresh(user)
    return user


def list_users_for_scim(
    session: Session,
    *,
    start_index: int = 1,
    count: int = 100,
    filter_email: Optional[str] = None,
) -> tuple[list[User], int]:
    """SCIM GET /Users with optional ``filter`` translated to email
    equality. SCIM uses 1-indexed startIndex; we accept that and
    translate to a 0-indexed offset for SQL."""
    base = select(User)
    count_stmt = select(func.count()).select_from(User)
    if filter_email:
        base = base.where(func.lower(User.email) == filter_email.lower())
        count_stmt = count_stmt.where(func.lower(User.email) == filter_email.lower())
    total = int(session.execute(count_stmt).scalar() or 0)
    offset = max(start_index - 1, 0)
    rows = session.exec(base.order_by(User.email).offset(offset).limit(count)).all()
    return list(rows), total
