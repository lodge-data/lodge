"""Asset presence endpoints.

Three thin routes per asset — heartbeat (PUT), leave (DELETE), list (GET).
PUT and GET require the ``asset.read.metadata`` capability on the asset's
owning project. DELETE deliberately does not: it removes only the caller's own
entry, scoped to their user_id field, so there is nothing to re-authorize.

Redis TTL design:
    PUT (heartbeat) → hset field with last_seen_at + expire key at 45 s
    DELETE (leave)  → hdel field (idempotent, no re-auth on asset)
    GET (list)      → heartbeat + hgetall, filter stale fields, cap at 50

The frontend calls PUT every 15 s while a view is open, and DELETE on
unmount.  Per-field ``last_seen_at`` filtering handles the multi-viewer
case where the key TTL stays alive via any active viewer's heartbeats.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.clients.redis import get_redis
from backend.modules.assets import AssetKind, model_for
from backend.modules.presence import PresenceEntry, heartbeat, leave, list_viewers

router = APIRouter(
    prefix="/assets/{kind}/{asset_id}/presence",
    tags=["presence"],
)


class PresenceEntryOut(BaseModel):
    user_id: uuid.UUID
    display_name: str
    avatar_url: str | None
    last_seen_at: str  # ISO-8601 UTC


class PresenceListOut(BaseModel):
    viewers: list[PresenceEntryOut]


def _to_out(entry: PresenceEntry) -> PresenceEntryOut:
    return PresenceEntryOut(
        user_id=entry.user_id,
        display_name=entry.display_name,
        avatar_url=entry.avatar_url,
        last_seen_at=entry.last_seen_at.isoformat(),
    )


def _do_heartbeat(user: AuthUser, kind: AssetKind, asset_id: uuid.UUID) -> None:
    """Verify asset access then record a heartbeat. Shared by PUT and GET."""
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.read.metadata",
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

    heartbeat(
        get_redis(),
        kind=kind.value,
        asset_id=asset_id,
        user_id=parse_actor(user),
        display_name=user.display_name or user.email or "Unknown",
        avatar_url=getattr(user, "avatar_url", None),
    )


@router.put("", status_code=status.HTTP_204_NO_CONTENT)
def put_presence(
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Record or refresh the caller's presence on this asset.

    Call every 15 s while the view is open.  The viewer list is
    updated immediately; if this is the first heartbeat, the user
    appears to all other viewers on their next poll.
    """
    _do_heartbeat(user, kind, asset_id)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_presence(
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Remove the caller from the active-viewer list.

    Call on component unmount.  Best-effort — the TTL handles the
    case where the browser closes without sending this request.
    No re-auth on the asset: the viewer is removing their own entry
    only; write access is scoped to their own user_id field.
    """
    leave(
        get_redis(),
        kind=kind.value,
        asset_id=asset_id,
        user_id=parse_actor(user),
    )


@router.get("", response_model=PresenceListOut)
def get_presence(
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> PresenceListOut:
    """Return active viewers for this asset.

    Refreshes the caller's own heartbeat as a convenience so the
    frontend only needs one request per 15 s tick rather than two.
    Up to 50 viewers are returned; beyond that the list is capped.
    """
    _do_heartbeat(user, kind, asset_id)
    viewers = list_viewers(get_redis(), kind=kind.value, asset_id=asset_id)
    return PresenceListOut(viewers=[_to_out(v) for v in viewers])
