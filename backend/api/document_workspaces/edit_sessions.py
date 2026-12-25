"""Edit-session mint endpoint for the LibreOffice document workspace.

The frontend CollaboraEditor calls this once per
mount to get the URL + token it needs to bootstrap the Collabora
iframe. Collabora then echoes the token on every WOPI callback to
:mod:`backend.api.document_workspaces.wopi`.

The session payload tells the frontend:

* ``cool_url`` — the public ``cool.html`` URL the iframe should load.
  Today this is hardcoded to ``/collabora/browser/<hash>/cool.html``.
  Fetching it from Collabora's ``/hosting/discovery`` would keep
  Collabora upgrades from drifting the hash: expose the discovery
  URL itself and let the frontend parse the XML, which keeps the
  host endpoint stable.
* ``wopi_src`` — the absolute URL Collabora will WOPI-call back to.
* ``access_token`` — the JWT (HS256, 8h TTL) Collabora carries on
  every WOPI request.
* ``access_token_ttl`` — milliseconds-since-epoch of the token's
  expiry, used by the frontend to schedule a refresh at exp − 10 min.

A separate ``/refresh`` endpoint rechecks access before minting a replacement
token.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.wopi import (
    collabora_public_origin,
    mint_session_token,
    wopi_callback_origin,
)
from backend.core.wopi.tokens import WopiMode
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind

router = APIRouter(prefix="/document-workspaces", tags=["document-workspaces"])

# 8 hours, matching backend/core/wopi/tokens.py. Kept here too because
# the response payload echoes the absolute deadline so the frontend's
# refresh-timer math doesn't have to import the constant.
_SESSION_TTL = timedelta(hours=8)


class EditSessionRead(BaseModel):
    """Response payload for ``POST /document-workspaces/{id}/edit-session``.

    The frontend feeds these fields into Collabora's iframe URL and
    keeps the access_token + access_token_ttl around for the refresh
    timer it arms after Document_Loaded fires.
    """

    cool_url: str
    wopi_src: str
    access_token: str
    access_token_ttl: int  # milliseconds since epoch (Collabora's convention)
    view_only: bool


def _collabora_cool_url(origin: str) -> str:
    """Reverse-proxied Collabora cool.html entry point.

    ``/collabora/*`` is mounted in nginx; the iframe loads from
    ``/collabora/browser/<hash>/cool.html``. Until the discovery-XML
    parser lands, we expose the hashless ``/cool.html`` path
    that Collabora redirects from — the CODE container handles the
    redirect to the version-hashed bundle internally.
    """
    return f"{origin}/collabora/browser/dist/cool.html"


def _wopi_src(origin: str, workspace_id: uuid.UUID) -> str:
    """Absolute URL Collabora WOPI-calls back to. The host router is
    mounted under ``/api`` like every other Lodge route; Collabora
    follows the URL it gets handed in ``WOPISrc`` regardless of shape."""
    return f"{origin}/api/wopi/files/{workspace_id}"


def _ttl_millis(ttl: timedelta) -> int:
    return int((datetime.now(timezone.utc) + ttl).timestamp() * 1000)


def _ensure_workspace_is_docx_backed(workspace: DocumentWorkspace) -> None:
    """An edit-session for a workspace with no docx blob would just
    surface "file not found" to the user after the iframe loads. Fail
    fast at mint time with a clearer error so the frontend can show
    "this workspace hasn't been migrated yet" instead of a Collabora
    error page."""
    if not workspace.blob_key:
        raise HTTPException(
            status_code=409,
            detail=(
                "workspace has no docx blob; it must be migrated from "
                "BlockNote before it can be opened in Collabora"
            ),
        )


def _load_workspace_for_edit(
    session, workspace_id: uuid.UUID, user: AuthUser, mode: WopiMode
) -> DocumentWorkspace:
    """Verify the caller holds the capability the requested mode needs on the
    workspace's project. Returns the workspace row."""
    workspace = session.get(DocumentWorkspace, workspace_id)
    if workspace is None or workspace.archived_at is not None:
        raise HTTPException(status_code=404, detail="document workspace not found")
    required_capability = "asset.write.content" if mode == "write" else "asset.read.content"
    verify_asset_capability(
        session,
        project_id=workspace.project_id,
        asset_kind=AssetKind.DOCUMENT_WORKSPACE,
        asset_id=workspace.id,
        user=user,
        required_capability=required_capability,
        detail="document workspace not found",
    )
    verify_project_export_controls(
        session,
        workspace.project_id,
        user,
        operation=(
            ProjectPolicyOperation.ASSET_WRITE_CONTENT
            if mode == "write"
            else ProjectPolicyOperation.ASSET_READ_CONTENT
        ),
    )
    return workspace


@router.post("/{workspace_id}/edit-session", response_model=EditSessionRead)
def create_edit_session(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
    view_only: bool = False,
) -> EditSessionRead:
    """Mint a Collabora iframe session for ``workspace_id``."""
    mode: Literal["read", "write"] = "read" if view_only else "write"
    with get_session() as session:
        workspace = _load_workspace_for_edit(session, workspace_id, user, mode)
        _ensure_workspace_is_docx_backed(workspace)
        cool_origin = collabora_public_origin()
        callback_origin = wopi_callback_origin()
        token = mint_session_token(
            user_id=parse_actor(user),
            project_id=workspace.project_id,
            workspace_id=workspace.id,
            mode=mode,
            user_friendly_name=_user_friendly_name(user),
            ttl=_SESSION_TTL,
        )
        return EditSessionRead(
            cool_url=_collabora_cool_url(cool_origin),
            wopi_src=_wopi_src(callback_origin, workspace.id),
            access_token=token,
            access_token_ttl=_ttl_millis(_SESSION_TTL),
            view_only=view_only,
        )


@router.post("/{workspace_id}/edit-session/refresh", response_model=EditSessionRead)
def refresh_edit_session(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
    view_only: bool = False,
) -> EditSessionRead:
    """Mint a fresh access_token for an in-flight editing session.

    The frontend calls this at ``exp - 10m`` and feeds the new token
    back into Collabora via the ``Reset_Access_Token`` postMessage.
    The endpoint shape is identical to create — the only difference
    is operational intent (the frontend distinguishes the two for
    metrics + error UX). Project-access is re-verified, so a user
    whose access was revoked mid-session gets a 403 on refresh.
    """
    return create_edit_session(workspace_id, user, view_only)


def _user_friendly_name(user: AuthUser) -> str:
    """Human-readable string Collabora's cursor label shows above the
    user's caret. Falls back to email then "Lodge user" so the label
    is never empty (Collabora's UI hides the cursor entirely on empty
    strings, which is more confusing than a generic name)."""
    for attr in ("display_name", "email"):
        value: Optional[str] = getattr(user, attr, None)
        if value:
            return value[:128]
    return "Lodge user"
