"""Document workspace snapshot helpers."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.models.assets.versions import AssetVersion
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.versions.core.service import create_version
from backend.modules.versions.snapshots.locking import locked_snapshot_source


class DocumentWorkspaceSnapshotError(Exception):
    """Raised when a document workspace snapshot cannot be built."""


def build_document_workspace_snapshot(workspace: DocumentWorkspace) -> dict[str, Any]:
    """Build a JSON-serializable point-in-time document workspace snapshot.

    Carries the cutover-era cache + blob fields (``materialized_text``,
    ``blob_key``, ``blob_etag``, ``format``, ``size_bytes``) plus the
    preserved BlockNote-era JSON (``legacy_blocknote_json``). Snapshots
    are immutable; restore copies the blob forward to a new current key
    rather than re-pointing the live row at the historical blob (so the
    next save doesn't overwrite history).

    The ``legacy_blocknote_json`` key is also emitted under the old
    ``materialized_json`` name for one release cycle so consumers that
    haven't redeployed against the renamed field continue to find the
    JSON shape they expect. New code reads ``legacy_blocknote_json``.
    """
    legacy_json = workspace.legacy_blocknote_json
    return {
        "document_workspace_id": str(workspace.id),
        "project_id": str(workspace.project_id),
        "name": workspace.name,
        "description": workspace.description,
        "source_document_id": (
            str(workspace.source_document_id) if workspace.source_document_id else None
        ),
        "source_document_version_id": (
            str(workspace.source_document_version_id)
            if workspace.source_document_version_id
            else None
        ),
        "content_format": workspace.content_format,
        "materialized_text": workspace.materialized_text,
        "legacy_blocknote_json": legacy_json,
        # Parallel emit under the pre-rename key for one release cycle
        # of consumer transition. Keep until every reader is deployed
        # against the renamed field.
        "materialized_json": legacy_json,
        "settings_json": workspace.settings_json,
        "blob_key": workspace.blob_key,
        "blob_etag": workspace.blob_etag,
        "format": workspace.format,
        "size_bytes": workspace.size_bytes,
        "archived_at": workspace.archived_at.isoformat() if workspace.archived_at else None,
        "created_at": workspace.created_at.isoformat(),
        "updated_at": workspace.updated_at.isoformat(),
    }


def snapshot_document_workspace(
    session: Session,
    workspace_id: uuid.UUID,
    *,
    label: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> AssetVersion:
    """Build and persist a snapshot of the workspace. Caller owns the
    outer transaction; this function flushes but does not commit.

    Follows the shared snapshot contract so the publish service
    can dispatch to either through the same _SOURCE_TYPE_RECORDERS
    map without per-kind branching.
    """
    workspace = locked_snapshot_source(
        session, DocumentWorkspace, workspace_id, AssetKind.DOCUMENT_WORKSPACE
    )
    if workspace is None:
        raise DocumentWorkspaceSnapshotError(f"DocumentWorkspace {workspace_id} not found")
    snapshot = build_document_workspace_snapshot(workspace)
    return create_version(
        session,
        AssetKind.DOCUMENT_WORKSPACE,
        workspace_id,
        snapshot,
        label=label,
        actor_id=actor_id,
    )


__all__ = [
    "DocumentWorkspaceSnapshotError",
    "build_document_workspace_snapshot",
    "snapshot_document_workspace",
]
