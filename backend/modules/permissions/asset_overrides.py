"""Per-asset permission-override helpers + the effective-role resolver.

See :mod:`backend.models.assets.permissions` for the "overrides elevate
only" contract. Role ordering is shared with project membership:
``viewer < editor < admin``.

``effective_asset_role`` is the function external callers should
reach for. It combines the project-level resolution from
:func:`backend.api.deps.effective_role` with the asset-specific
override (if any) and returns the higher of the two — or ``None``
when neither path grants anything.

The per-asset check is intentionally cheap: a single point-lookup
keyed by the composite unique index. No hot-path should ever pay
more than one query on top of the project-role resolution it
already does.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import strongest_builtin_role_of
from backend.core.authz.memo import invalidate_project_authz
from backend.models.assets.permissions import AssetPermission
from backend.models.projects.members import PROJECT_ROLES
from backend.modules.assets import AssetKind
from backend.modules.permissions.members import UnknownProjectRoleError
from backend.modules.permissions.role_lookup import key_for_role_id, role_row_for_key


def _coerce_kind(asset_kind: AssetKind | str) -> str:
    return asset_kind.value if isinstance(asset_kind, AssetKind) else asset_kind


def _scoped(
    session: Session,
    asset_kind: str,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> Optional[AssetPermission]:
    stmt = select(AssetPermission).where(
        AssetPermission.asset_kind == asset_kind,
        AssetPermission.asset_id == asset_id,
        AssetPermission.user_id == user_id,
        col(AssetPermission.tenant_id).is_(None)
        if tenant_id is None
        else AssetPermission.tenant_id == tenant_id,
    )
    return session.scalars(stmt).first()


def set_asset_override(
    session: Session,
    *,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    added_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> AssetPermission:
    """Upsert an override. Creates the row when absent, updates the
    role when present, returns unchanged when the role already
    matches (no updated_at bump on no-op).

    Unknown roles raise :class:`UnknownProjectRoleError` — overrides
    share the project-role set.
    """
    if role not in PROJECT_ROLES:
        raise UnknownProjectRoleError(f"Unknown role {role!r}. Valid: {', '.join(PROJECT_ROLES)}")
    kind = _coerce_kind(asset_kind)
    role_row = role_row_for_key(session, key=role, tenant_id=tenant_id)
    existing = _scoped(session, kind, asset_id, user_id, tenant_id)
    if existing is not None:
        if existing.role_id == role_row.id:
            return existing
        existing.role_id = role_row.id
        session.add(existing)
        session.flush()
        invalidate_project_authz()
        return existing
    row = AssetPermission(
        asset_kind=kind,
        asset_id=asset_id,
        user_id=user_id,
        role_id=role_row.id,
        added_by=added_by,
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    invalidate_project_authz()
    return row


def remove_asset_override(
    session: Session,
    *,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> bool:
    """Remove the override. Returns True when a row went away,
    False when nothing matched."""
    kind = _coerce_kind(asset_kind)
    row = _scoped(session, kind, asset_id, user_id, tenant_id)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    invalidate_project_authz()
    return True


def get_asset_override(
    session: Session,
    *,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[str]:
    """Return the override role for (asset, user) or ``None``."""
    kind = _coerce_kind(asset_kind)
    row = _scoped(session, kind, asset_id, user_id, tenant_id)
    return key_for_role_id(session, row.role_id) if row is not None else None


def list_asset_overrides(
    session: Session,
    *,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[AssetPermission]:
    """Every override row on a single asset, stable-ordered."""
    kind = _coerce_kind(asset_kind)
    stmt = (
        select(AssetPermission)
        .where(
            AssetPermission.asset_kind == kind,
            AssetPermission.asset_id == asset_id,
            col(AssetPermission.tenant_id).is_(None)
            if tenant_id is None
            else AssetPermission.tenant_id == tenant_id,
        )
        .order_by(AssetPermission.created_at, AssetPermission.id)
    )
    return list(session.scalars(stmt))


def overrides_for_user(
    session: Session,
    user_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[AssetPermission]:
    """Every override granted to one user, stable-ordered."""
    stmt = (
        select(AssetPermission)
        .where(
            AssetPermission.user_id == user_id,
            col(AssetPermission.tenant_id).is_(None)
            if tenant_id is None
            else AssetPermission.tenant_id == tenant_id,
        )
        .order_by(AssetPermission.asset_kind, AssetPermission.asset_id)
    )
    return list(session.scalars(stmt))


def effective_asset_role(
    session: Session,
    *,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    project_role: Optional[str],
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[str]:
    """Resolve the user's role on one asset.

    ``project_role`` is the caller's project-level resolution result
    (the output of :func:`backend.api.deps.effective_role` for the
    asset's owning project, or ``None``). The asset override can only
    ELEVATE; the returned role is whichever of the two holds more.

    Returns ``None`` when both inputs are ``None``. An unrecognized
    ``project_role`` string raises :class:`UnknownProjectRoleError`
    rather than failing opaquely later — upstream bugs should fail loudly.
    """
    if project_role is not None and project_role not in PROJECT_ROLES:
        raise UnknownProjectRoleError(
            f"Unknown project_role {project_role!r}. Valid: {', '.join(PROJECT_ROLES)}"
        )
    override = get_asset_override(
        session,
        asset_kind=asset_kind,
        asset_id=asset_id,
        user_id=user_id,
        tenant_id=tenant_id,
    )
    if project_role is None:
        return override
    if override is None:
        return project_role
    # Elevate-only, expressed as a union rather than a rank comparison: the
    # effective role is whichever of the two holds more, and for built-ins that
    # is exactly what ">= by rank" meant.
    #
    # `or project_role` rather than an assert: an assert is stripped under
    # `python -O`, and this function would then return None for a case every
    # caller treats as a role name -- turning a should-be-impossible state into a
    # silent de-authorization.
    #
    # The fallback is REACHABLE now that the override resolves through
    # `role_definitions` instead of a CHECK-constrained role column: a
    # tenant-authored custom role has no built-in containing it, so the union
    # narrows to None. Falling back to the caller's existing project role is the
    # safe direction -- it never elevates, and elevate-only is this table's whole
    # contract. A caller wanting a custom role's authority must read its
    # capability set, not this role name.
    return strongest_builtin_role_of((project_role, override)) or project_role
