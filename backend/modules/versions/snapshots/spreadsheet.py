"""SpreadsheetWorkspace snapshot recorder.

Registers the per-workspace AssetVersion snapshot path so the
registry-driven version-control loop (VersionHistorySection in the
inspector pane, restore endpoints, publish-checkpoint flow) gets
the spreadsheet kind for free — no per-asset wiring required.

Thin wrapper over
:mod:`backend.modules.versions.snapshots.workspace` since the
spreadsheet's snapshot shape is the standard one. The full Univer
``state_json`` plus identity / lineage metadata land via the
generic; restore is a separate path through the
``workspace_snapshots`` API.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session

from backend.models.assets.versions import AssetVersion
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.versions.core.service import AssetVersionError
from backend.modules.versions.snapshots.workspace import (
    build_workspace_snapshot,
    snapshot_workspace,
)


class SpreadsheetSnapshotError(AssetVersionError):
    """Raised when a spreadsheet snapshot cannot be captured."""


def build_spreadsheet_snapshot(workspace: SpreadsheetWorkspace) -> dict:
    return build_workspace_snapshot(workspace)


def snapshot_spreadsheet_workspace(
    session: Session,
    workspace_id: uuid.UUID,
    *,
    label: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> AssetVersion:
    return snapshot_workspace(
        session,
        model_cls=SpreadsheetWorkspace,
        asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
        workspace_id=workspace_id,
        error_cls=SpreadsheetSnapshotError,
        label=label,
        actor_id=actor_id,
    )


__all__ = [
    "SpreadsheetSnapshotError",
    "build_spreadsheet_snapshot",
    "snapshot_spreadsheet_workspace",
]
