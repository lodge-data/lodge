"""Canonical project and asset capability gates shared by APIs and workers."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, status
from sqlmodel import Session

if TYPE_CHECKING:
    from collections.abc import Sequence

    from backend.core.authz.resolver import ProjectAuthz
    from backend.modules.assets import AssetKind


# Shown when someone who can open an item is outside the editors its sharing
# names. Callers have already loaded the item through the governed reader, so
# a 403 discloses nothing a 404 would hide.
EDITORS_ONLY = (
    "Only this item's editors can change it. Ask one of them, or make a copy and change your copy."
)


def verify_project_capability(
    session: Session,
    project_id: uuid.UUID,
    user_or_id: Any,
    required_capability: str,
    detail: str = "Project not found",
    *,
    is_admin: bool = False,
) -> "ProjectAuthz":
    """Assert the caller holds ``required_capability`` on the project.

    This is the project surface's only capability front door. It replaced
    ``verify_project_role``, which ranked roles and was deleted once the last of
    its 150 call sites migrated: the question is now set membership, so a route
    names the one thing it needs instead of a role that happens to include it.

    Raises 404 on denial rather than 403, to avoid leaking project existence to a
    caller who cannot reach it. That is the same anti-enumeration contract
    ``verify_project_access`` keeps, and the access surface contract asserts it.

    An unknown capability name raises ``UnknownCapabilityError`` (a ``ValueError``).
    That is a programming error, not a client error: it means a route is gated on
    something the catalog does not define, which would otherwise fail closed and
    look like a permissions bug.
    """
    from backend.core.authz.capabilities import (
        KNOWN_CAPABILITIES,
        UnknownCapabilityError,
    )
    from backend.core.authz.resolver import resolve_project_authz

    if required_capability not in KNOWN_CAPABILITIES:
        raise UnknownCapabilityError(
            f"Unknown required_capability {required_capability!r}; "
            "add it to backend/core/authz/capabilities.py together with its gate."
        )
    authz = resolve_project_authz(session, project_id, user_or_id, is_admin=is_admin)
    if authz is None or not authz.can(required_capability):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    from backend.core.db.session_pins import get_pinned
    from backend.core.middleware.principal_context import in_http_request
    from backend.core.middleware.tenant_context import get_tenant_id, set_current_tenant_id
    from backend.models.projects.projects import Project

    if in_http_request() and get_tenant_id() is None:
        project = get_pinned(session, Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
        set_current_tenant_id(project.tenant_id)
    return authz


def verify_asset_capability(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_kind: Any,
    asset_id: uuid.UUID,
    user: Any,
    required_capability: str,
    detail: str = "Asset not found",
) -> "ProjectAuthz":
    """Require project authority and this asset's own access requirements.

    The asset is read on the governed request session, so row-level security
    hides an asset the caller may not read: that refusal is a 404 so direct
    URLs cannot disclose restricted asset existence. A capability that changes
    the asset also requires its ``write`` operation; the caller can already
    read the asset, so that refusal is a 403 that says why.
    """

    from backend.core.authz.capabilities import capability_mutates
    from backend.modules.assets import AssetKind, model_for
    from backend.modules.permissions.data_access.operation_requirements import (
        denied_operations,
    )

    try:
        resolved_kind = asset_kind if isinstance(asset_kind, AssetKind) else AssetKind(asset_kind)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=detail,
        ) from exc
    asset = session.get(model_for(resolved_kind), asset_id)
    if asset is None or getattr(asset, "project_id", None) != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)

    authz = verify_project_capability(
        session,
        project_id,
        user,
        required_capability,
        detail=detail,
    )
    if capability_mutates(required_capability):
        denied = denied_operations(session, project_id, resolved_kind, [asset_id], "write")
        if "" in denied.get(asset_id, frozenset()):
            # The caller just read this asset, so its existence is no secret:
            # say why the change is refused.
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=EDITORS_ONLY)
    return authz


def require_assets_write(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_kind: "AssetKind",
    asset_ids: "Sequence[uuid.UUID]",
) -> None:
    """Refuse a change to items whose editor restriction excludes the caller.

    For routes and tools whose authority is not a project capability (pipeline
    routes use ``tenant.pipeline.manage``) or that already checked one. An id
    the caller cannot read is a 404, so the refusal never discloses a hidden
    item; for readable items it is a 403 that says why.
    """
    from backend.modules.permissions.data_access.record_admission import visible_ids

    if not set(asset_ids) <= visible_ids(session, project_id, asset_kind, asset_ids):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
    if assets_write_denied(session, project_id, asset_kind, asset_ids):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=EDITORS_ONLY)


def assets_write_denied(
    session: Session,
    project_id: uuid.UUID,
    asset_kind: "AssetKind",
    asset_ids: "Sequence[uuid.UUID]",
) -> bool:
    """Whether any of the items' editor restrictions exclude the caller."""
    from backend.modules.permissions.data_access.operation_requirements import (
        denied_operations,
    )

    denied = denied_operations(session, project_id, asset_kind, list(asset_ids), "write")
    return any("" in names for names in denied.values())
