"""Access checks and snapshot helpers for realtime collaboration."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status

from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    parse_actor,
    verify_asset_capability,
    verify_document_consent_active,
    verify_project_export_controls,
)
from backend.api.documents import verify_document_access
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import (
    KNOWN_CAPABILITIES,
    UnknownCapabilityError,
    capability_mutates,
)
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.documents.collab_documents import CollabDocument, RealtimeSessionCreate
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind, model_for
from backend.modules.versions import (
    build_document_workspace_snapshot,
    build_spreadsheet_snapshot,
    build_transform_snapshot,
)


def _hocuspocus_name(
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    doc_key: str,
    project_branch_id: uuid.UUID | None = None,
) -> str:
    scope = str(project_branch_id) if project_branch_id else "main"
    return f"{project_id}:{scope}:{asset_kind.value}:{asset_id}:{doc_key}"


def _get_project_id(asset: Any) -> uuid.UUID:
    project_id = getattr(asset, "project_id", None)
    if project_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
    return project_id


def _verify_asset_access(
    session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser,
    required_capability: str,
) -> tuple[uuid.UUID, Any]:
    # Validated once, up front. The DOCUMENT and fallback branches reach
    # verify_project_capability, which rejects an unknown name, but the
    # CONVERSATION branch does not and still reads the grade below -- so
    # without this an unrecognised capability would surface as a KeyError
    # from a dict lookup rather than as the programming error it is.
    if required_capability not in KNOWN_CAPABILITIES:
        raise UnknownCapabilityError(required_capability)
    model = model_for(asset_kind)
    asset = visible_scoped_row_or_none(session, model, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if asset_kind is AssetKind.DOCUMENT:
        verify_document_access(asset, user, session, required_capability=required_capability)
        verify_document_consent_active(session, asset.id)
        project_id = _get_project_id(asset)
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=(
                ProjectPolicyOperation.REALTIME_WRITE
                if capability_mutates(required_capability)
                else ProjectPolicyOperation.REALTIME_READ
            ),
        )
        return project_id, asset
    if asset_kind is AssetKind.CONVERSATION:
        # Conversations are per-user, so no project capability is checked
        # here at all. The owner of the conversation is the only
        # one allowed to read or write its realtime state. We mirror
        # the rest of the conversation surface's 404-on-other-user
        # posture (research.py's GET / PATCH cross-filter endpoints)
        # so an attacker can't probe for conversation existence.
        if getattr(asset, "user_id", None) != parse_actor(user):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Asset not found",
            )
        project_id = _get_project_id(asset)
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=(
                ProjectPolicyOperation.REALTIME_WRITE
                if capability_mutates(required_capability)
                else ProjectPolicyOperation.REALTIME_READ
            ),
        )
        return project_id, asset

    project_id = _get_project_id(asset)
    verify_asset_capability(
        session,
        project_id=project_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        user=user,
        required_capability=required_capability,
        detail="Asset not found",
    )
    verify_project_export_controls(
        session,
        project_id,
        user,
        operation=(
            ProjectPolicyOperation.REALTIME_WRITE
            if capability_mutates(required_capability)
            else ProjectPolicyOperation.REALTIME_READ
        ),
    )
    return project_id, asset


def _reject_source_body_write(body: RealtimeSessionCreate) -> None:
    if body.asset_kind is AssetKind.DOCUMENT and body.doc_key == "body" and body.mode == "write":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Create a document workspace before collaboratively editing a source document body"
            ),
        )


def _realtime_snapshot(collab: CollabDocument) -> dict[str, Any]:
    return {
        "collab_document_id": str(collab.id),
        "doc_key": collab.doc_key,
        "hocuspocus_name": collab.hocuspocus_name,
        "schema_version": collab.schema_version,
        "content_format": collab.content_format,
        "ydoc_state_hex": collab.ydoc_state.hex() if collab.ydoc_state else None,
        "materialized_text": collab.materialized_text,
        "materialized_json": collab.materialized_json,
        "last_persisted_at": (
            collab.last_persisted_at.isoformat() if collab.last_persisted_at else None
        ),
    }


def _checkpoint_snapshot(session, collab: CollabDocument) -> dict[str, Any]:
    asset_kind = AssetKind(collab.asset_kind)
    realtime = _realtime_snapshot(collab)
    if asset_kind is AssetKind.DOCUMENT_WORKSPACE:
        workspace = get_or_404(
            session,
            DocumentWorkspace,
            collab.asset_id,
            detail="Asset not found",
        )
        snapshot = build_document_workspace_snapshot(workspace)
    elif asset_kind is AssetKind.TRANSFORM:
        transform = get_or_404(
            session,
            Transform,
            collab.asset_id,
            detail="Asset not found",
        )
        snapshot = build_transform_snapshot(transform)
    elif asset_kind is AssetKind.SPREADSHEET_WORKSPACE:
        workspace = get_or_404(
            session,
            SpreadsheetWorkspace,
            collab.asset_id,
            detail="Asset not found",
        )
        snapshot = build_spreadsheet_snapshot(workspace)
    else:
        snapshot = {
            "asset_kind": asset_kind.value,
            "asset_id": str(collab.asset_id),
            "project_id": str(collab.project_id),
        }
    snapshot["realtime_collab"] = realtime
    return snapshot
