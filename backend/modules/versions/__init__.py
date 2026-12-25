"""Asset version snapshots.

Generic storage + query layer for point-in-time snapshots of any
asset. Per-kind recorders call into :func:`create_version`. Restore helpers
(:mod:`backend.modules.versions.restore`) apply a snapshot's
metadata back onto the live asset — admin-gated at the endpoint
layer.
"""

from backend.modules.versions.core.diff import (
    SnapshotDiff,
    diff_snapshots,
    diff_to_dict,
)
from backend.modules.versions.core.endpoint_helpers import build_version_diff_response
from backend.modules.versions.core.service import (
    AssetVersionError,
    AssetVersionNotFoundError,
    count_versions,
    create_version,
    get_version,
    get_version_by_number,
    latest_version,
    list_versions,
)
from backend.modules.versions.restore import (
    RestoreError,
    restore_datatable_metadata,
    restore_document_metadata,
    restore_document_workspace_content,
    restore_transform_content,
)
from backend.modules.versions.snapshots.datatable import (
    DatatableSnapshotError,
    build_datatable_snapshot,
    snapshot_datatable,
)
from backend.modules.versions.snapshots.document import (
    DocumentSnapshotError,
    build_document_snapshot,
    snapshot_document,
)
from backend.modules.versions.snapshots.document_workspace import (
    DocumentWorkspaceSnapshotError,
    build_document_workspace_snapshot,
    snapshot_document_workspace,
)
from backend.modules.versions.snapshots.spreadsheet import (
    SpreadsheetSnapshotError,
    build_spreadsheet_snapshot,
    snapshot_spreadsheet_workspace,
)
from backend.modules.versions.snapshots.transform import (
    TransformSnapshotError,
    build_transform_snapshot,
    snapshot_transform,
)

__all__ = [
    "AssetVersionError",
    "AssetVersionNotFoundError",
    "DatatableSnapshotError",
    "DocumentSnapshotError",
    "DocumentWorkspaceSnapshotError",
    "RestoreError",
    "SpreadsheetSnapshotError",
    "TransformSnapshotError",
    "SnapshotDiff",
    "build_datatable_snapshot",
    "build_document_snapshot",
    "build_document_workspace_snapshot",
    "build_spreadsheet_snapshot",
    "build_transform_snapshot",
    "build_version_diff_response",
    "count_versions",
    "create_version",
    "diff_snapshots",
    "diff_to_dict",
    "get_version",
    "get_version_by_number",
    "latest_version",
    "list_versions",
    "restore_datatable_metadata",
    "restore_document_metadata",
    "restore_document_workspace_content",
    "restore_transform_content",
    "snapshot_datatable",
    "snapshot_document",
    "snapshot_document_workspace",
    "snapshot_spreadsheet_workspace",
    "snapshot_transform",
]
