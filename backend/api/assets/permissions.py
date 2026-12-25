"""Asset-level permission management endpoints (share dialog backend).

Routes under ``/api/assets/{kind}/{asset_id}/permissions``:

- GET  — list the overrides on this asset (hydrated with user info)
- POST — upsert an override for ``{user_id, role}``
- DELETE ``/{user_id}`` — remove an override

All routes require the caller to be able to *manage* the asset,
which means project-admin (or better) on the asset's project. An
asset override itself does NOT grant the ability to reshare: a user
with an asset-level admin override can act on the asset but can't
hand out permissions to others — management lives at the project
boundary so an admin compromise on one asset can't cascade.

The POST response uses ``201 Created`` for a new row and ``200 OK``
for an in-place role update. Clients don't have to branch — the
body shape is identical.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_or_404,
    get_session,
    hydrate_users_by_id,
    parse_actor,
    verify_asset_capability,
)
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.assets.permissions import AssetPermission
from backend.models.projects.members import PROJECT_ROLES
from backend.modules.assets import AssetKind, model_for
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.permissions import (
    UnknownProjectRoleError,
    get_asset_override,
    list_asset_overrides,
    remove_asset_override,
    set_asset_override,
)
from backend.modules.permissions.role_lookup import key_for_role_id, role_keys_for_ids

router = APIRouter(
    prefix="/assets/{kind}/{asset_id}/permissions",
    tags=["asset-permissions"],
)


class AssetPermissionOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: Optional[str]
    display_name: Optional[str]
    role: str
    added_by: Optional[uuid.UUID]
    added_at: datetime


class AssetPermissionListResponse(BaseModel):
    permissions: list[AssetPermissionOut]
    # Echo the canonical role list so the frontend dropdown stays in
    # sync with backend truth.
    roles: list[str]


class AssetPermissionUpsert(BaseModel):
    user_id: uuid.UUID
    role: str


def _row_to_out(
    row: AssetPermission, user: Optional[User], role_key: Optional[str] = None
) -> AssetPermissionOut:
    return AssetPermissionOut(
        id=row.id,
        user_id=row.user_id,
        email=user.email if user else None,
        display_name=(user.display_name or user.email) if user else None,
        role=role_key or "",
        added_by=row.added_by,
        added_at=row.created_at,
    )


@router.get("", response_model=AssetPermissionListResponse)
def list_permissions(
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetPermissionListResponse:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.share.override",
        )
        rows = list_asset_overrides(
            session, asset_kind=kind, asset_id=asset_id, tenant_id=asset.tenant_id
        )
        users = hydrate_users_by_id(session, [r.user_id for r in rows])
        role_keys = role_keys_for_ids(session, [r.role_id for r in rows])
        return AssetPermissionListResponse(
            permissions=[
                _row_to_out(r, users.get(r.user_id), role_keys.get(r.role_id)) for r in rows
            ],
            roles=list(PROJECT_ROLES),
        )


@router.post("", response_model=AssetPermissionOut)
def upsert_permission(
    kind: AssetKind,
    asset_id: uuid.UUID,
    body: AssetPermissionUpsert,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> AssetPermissionOut:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.share.override",
        )
        target = session.get(User, body.user_id)
        if target is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        added_by = parse_actor(user)
        # Detect create vs update to set the response status accurately.
        # Every call names the asset's organization: the saved row carries it.
        old_role = get_asset_override(
            session,
            tenant_id=asset.tenant_id,
            asset_kind=kind,
            asset_id=asset_id,
            user_id=body.user_id,
        )
        existed = old_role is not None
        try:
            row = set_asset_override(
                session,
                tenant_id=asset.tenant_id,
                asset_kind=kind,
                asset_id=asset_id,
                user_id=body.user_id,
                role=body.role,
                added_by=added_by,
            )
        except UnknownProjectRoleError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        new_role = key_for_role_id(session, row.role_id)
        if old_role != new_role:
            # Skip the same-role no-op upsert — no state changed.
            payload: dict[str, object] = {
                "user_id": str(body.user_id),
                "role": new_role,
            }
            if existed:
                verb = "asset.share.role_changed"
                payload["old_role"] = old_role
            else:
                verb = "asset.share.granted"
            publish_and_persist(
                session,
                build_domain_event(
                    verb=verb,
                    actor_id=added_by,
                    asset_kind=kind.value,
                    asset_id=asset_id,
                    project_id=asset.project_id,
                    payload=payload,
                ),
            )
        session.commit()
        session.refresh(row)
        response.status_code = status.HTTP_200_OK if existed else status.HTTP_201_CREATED
        return _row_to_out(row, target, key_for_role_id(session, row.role_id))


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_permission(
    kind: AssetKind,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.share.override",
        )
        # Capture old role BEFORE the delete so the audit event records
        # what was revoked.
        old_role = get_asset_override(
            session,
            tenant_id=asset.tenant_id,
            asset_kind=kind,
            asset_id=asset_id,
            user_id=user_id,
        )
        removed = remove_asset_override(
            session,
            tenant_id=asset.tenant_id,
            asset_kind=kind,
            asset_id=asset_id,
            user_id=user_id,
        )
        if not removed:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Permission override not found",
            )
        actor_id = parse_actor(user)
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.share.revoked",
                actor_id=actor_id,
                asset_kind=kind.value,
                asset_id=asset_id,
                project_id=asset.project_id,
                payload={
                    "user_id": str(user_id),
                    "role": old_role,
                },
            ),
        )
        session.commit()
