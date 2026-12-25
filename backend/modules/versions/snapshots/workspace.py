"""Generic workspace snapshot recorder.

Spreadsheet and any future workspace kind whose snapshot
is "all the metadata + the entire ``state_json`` blob" share this
shape. Extracted so a new workspace kind's version-control wiring
is a 5-line file: bring your typed-error class, point at your
model, register at the WorkspaceModule. The generic does the rest.

Notes for future kinds whose snapshot needs more than ``state_json``:
- Network workspace publishes via the publication adapter, not via
  the snapshot path; same.
- Use this generic ONLY when the workspace's full state lives in
  ``state_json`` + the standard metadata bag (name, description,
  data_source_*, archived_at).
"""

from __future__ import annotations

import uuid
from typing import Any, Optional, Type

from sqlmodel import Session, SQLModel

from backend.models.assets.versions import AssetVersion
from backend.modules.assets import AssetKind
from backend.modules.versions.core.service import AssetVersionError, create_version
from backend.modules.versions.snapshots.locking import locked_snapshot_source


def build_workspace_snapshot(workspace: Any) -> dict[str, Any]:
    """Capture the workspace's full ``state_json`` + identity /
    lineage metadata. Identity-by-value so the snapshot stays
    valid even if the live row is renamed or rebound to a
    different DataTable later."""
    return {
        "workspace_id": str(workspace.id),
        "project_id": str(workspace.project_id),
        "name": workspace.name,
        "description": workspace.description,
        "data_source_kind": workspace.data_source_kind,
        "data_source_id": (
            str(workspace.data_source_id) if workspace.data_source_id is not None else None
        ),
        "state_json": workspace.state_json or {},
        "archived_at": (workspace.archived_at.isoformat() if workspace.archived_at else None),
    }


def snapshot_workspace(
    session: Session,
    *,
    model_cls: Type[SQLModel],
    asset_kind: AssetKind,
    workspace_id: uuid.UUID,
    error_cls: Type[AssetVersionError] = AssetVersionError,
    label: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> AssetVersion:
    """Build and persist a snapshot of a workspace whose state
    fits the generic shape. Each kind passes its own typed-error
    class so callers see ``SpreadsheetSnapshotError`` /
    ``AnalysisSnapshotError`` rather than a base class — keeps
    error handling per-kind.

    Authorization contract: this is an internal service function.
    The CALLER is responsible for verifying the user has access to
    the project that owns ``workspace_id`` before invoking this.
    No project-scoped check happens here — a stray call site that
    skips ``verify_project_access`` will silently snapshot any
    workspace by id."""
    workspace: Any = locked_snapshot_source(session, model_cls, workspace_id, asset_kind)
    if workspace is None:
        raise error_cls(f"{model_cls.__name__} {workspace_id} not found")
    snapshot = build_workspace_snapshot(workspace)
    return create_version(
        session,
        asset_kind,
        workspace.id,
        snapshot,
        label=label,
        actor_id=actor_id,
        tenant_id=workspace.tenant_id,
    )
