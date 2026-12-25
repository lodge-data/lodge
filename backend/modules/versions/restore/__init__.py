"""Restore assets from previously-captured snapshots.

Admin-gated counterpart to the snapshot-on-write recorders. Most
asset kinds restore metadata/content fields captured in their snapshots.

Every restore:
- writes the live asset's metadata fields from the snapshot
- **captures a new AssetVersion of the post-restore state** labeled
  ``restored_from_v{N}`` so the restore itself is traceable in the
  history (you can always undo an undo)
- emits an ``asset.restored`` DomainEvent with the source version
  id + actor + target; the activity feed renders the audit trail

Not modeled as a lineage edge — an AssetEdge has a unique constraint
on ``(upstream, downstream, edge_type)`` and both sides of a restore
point at the same asset id, so a second restore would violate the
constraint. The DomainEvent stream is the correct audit path.

Admin gate is applied at the endpoint layer (:class:`AuthUser`
``is_admin``), not here — this module runs inside the service layer
and trusts its caller.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.assets.edges import (
    EMITTER_KIND_SYSTEM,
    EMITTER_KIND_USER_DIRECT,
    EmitterEnvelope,
)
from backend.models.assets.provenance_operations import ORIGIN_LEGACY_UNATTRIBUTED
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import (
    create_provenance_operation,
    document_text_units,
    replace_current_unit_provenance,
)
from backend.modules.versions.core.service import (
    AssetVersionError,
    AssetVersionNotFoundError,
    create_version,
    get_version,
)
from backend.modules.versions.snapshots.datatable import snapshot_datatable
from backend.modules.versions.snapshots.document import snapshot_document
from backend.modules.versions.snapshots.document_workspace import build_document_workspace_snapshot
from backend.modules.versions.snapshots.transform import snapshot_transform

logger = logging.getLogger(__name__)


class RestoreError(AssetVersionError):
    """Raised when a restore can't proceed (version kind mismatch,
    missing asset, snapshot payload incomplete). Endpoints map to
    400 / 404 depending on the specific cause."""


def _inherit_history_access(session: Session, kind: AssetKind, asset_id, version_id) -> None:
    session.execute(
        text("SELECT lodge_inherit_history_access(:kind, :asset, :version)"),
        {"kind": kind.value, "asset": asset_id, "version": version_id},
    )


def restore_datatable_metadata(
    session: Session,
    version_id: uuid.UUID,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> DataTable:
    """Restore the DataTable's metadata fields from the snapshot.

    Fields touched: ``display_name``, ``columns`` (schema),
    ``source_filename``, ``status``, ``archived_at``,
    ``expected_schema``. **Not** touched: ``pg_table_name``,
    ``row_count``, ``project_id``, ``tenant_id``, connector/document
    FKs — these are structural and changing them at restore time
    would break lineage + data access.

    After the metadata write, captures a fresh snapshot labeled
    ``restored_from_v{N}`` so the restore itself appears in the
    history with a clean checkpoint.
    """
    version = get_version(session, version_id)
    if version.asset_kind != AssetKind.DATATABLE.value:
        raise RestoreError(f"Version {version_id} is a {version.asset_kind}, not a datatable")
    # ``version.asset_id`` is the logical (Main) id. Inside a branch the row
    # this restore must write is the table's working copy, which the caller
    # already materialized through ``require_branch_owned_table``; a plain get
    # would re-fetch Main and silently discard that copy. ``pg_table_name`` is
    # globally allocated, so the generic copy-on-write must not run here -- the
    # working copy is resolved, never created.
    datatable = visible_scoped_row_or_none(session, DataTable, version.asset_id)
    if datatable is None:
        raise RestoreError(f"DataTable {version.asset_id} not found")
    branch_id = current_project_branch_id()
    if branch_id is not None and datatable.project_branch_id != branch_id:
        raise RestoreError(
            f"DataTable {version.asset_id} is still inherited from Main; check it out "
            "into this branch before restoring a version"
        )

    _inherit_history_access(session, AssetKind.DATATABLE, datatable.id, version.id)
    snap = version.snapshot
    _apply_scalar(datatable, snap, "display_name")
    _apply_scalar(datatable, snap, "source_filename")
    _apply_scalar(datatable, snap, "status")
    _apply_scalar(datatable, snap, "columns")
    _apply_scalar(datatable, snap, "expected_schema")
    # archived_at is stored as ISO string in the snapshot; restore
    # it back to a datetime (or None for un-archive).
    if "archived_at" in snap:
        datatable.archived_at = _iso_to_datetime(snap.get("archived_at"), field="archived_at")

    session.add(datatable)
    session.flush()

    # Capture a post-restore snapshot with a marker label so the
    # history shows the restore event explicitly.
    snapshot_datatable(
        session,
        datatable.id,
        label=f"restored_from_v{version.version_number}",
        actor_id=actor_id,
    )
    logger.info(
        "Restored datatable %s metadata from version %s (v%d)",
        datatable.id,
        version.id,
        version.version_number,
    )
    return datatable


def restore_document_metadata(
    session: Session,
    version_id: uuid.UUID,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> Document:
    """Restore the Document's metadata fields from the snapshot.

    Fields touched: ``title``, ``source_path``, ``mime_type``,
    ``extra_metadata``, ``archived_at``. **Not** touched:
    ``project_id``, ``tenant_id``, ``content_hash``,
    ``chunk_count``, ``processing_status``, ``kind``,
    ``connector_config_id`` — structural / lifecycle fields
    governed by the ingest pipeline, not by snapshot restore.
    """
    version = get_version(session, version_id)
    if version.asset_kind != AssetKind.DOCUMENT.value:
        raise RestoreError(f"Version {version_id} is a {version.asset_kind}, not a document")
    # ``version.asset_id`` is the logical (Main) id, so inside a branch the
    # working copy has to be resolved through the change link before the write
    # and created if this is the branch's first edit of the document.
    document = visible_scoped_row_or_none(session, Document, version.asset_id)
    if document is None:
        raise RestoreError(f"Document {version.asset_id} not found")
    document = ensure_working_copy(
        session,
        document,
        resource_kind=AssetKind.DOCUMENT.value,
        display_name=document.title,
        actor_id=actor_id,
    )

    _inherit_history_access(session, AssetKind.DOCUMENT, document.id, version.id)
    snap = version.snapshot
    _apply_scalar(document, snap, "title")
    _apply_scalar(document, snap, "source_path")
    _apply_scalar(document, snap, "mime_type")
    _apply_scalar(document, snap, "extra_metadata")
    if "archived_at" in snap:
        document.archived_at = _iso_to_datetime(snap.get("archived_at"), field="archived_at")

    session.add(document)
    session.flush()

    snapshot_document(
        session,
        document.id,
        label=f"restored_from_v{version.version_number}",
        actor_id=actor_id,
    )
    logger.info(
        "Restored document %s metadata from version %s (v%d)",
        document.id,
        version.id,
        version.version_number,
    )
    return document


def restore_document_workspace_content(
    session: Session,
    version_id: uuid.UUID,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> DocumentWorkspace:
    """Restore a document workspace's editable content from a snapshot.

    Fields touched: ``name``, ``description``, ``content_format``,
    ``materialized_text``, ``legacy_blocknote_json``, ``settings_json``,
    and ``archived_at``. Source-document identity, project/tenant
    scope, creator, and lineage anchors are structural and are not
    restored.

    Any active ``CollabDocument`` rows for the workspace are reset to
    the restored materialization and their Yjs binary state is cleared.
    Hocuspocus then re-seeds from ``materialized_text`` on the next
    load instead of replaying stale pre-restore Yjs updates. (Note:
    realtime sessions for document workspaces are no longer minted
    post-cutover, but legacy CollabDocument rows may still exist;
    keeping them coherent on restore costs nothing.)
    """
    version = get_version(session, version_id)
    if version.asset_kind != AssetKind.DOCUMENT_WORKSPACE.value:
        raise RestoreError(
            f"Version {version_id} is a {version.asset_kind}, not a document workspace"
        )
    # ``version.asset_id`` is the logical (Main) id, so inside a branch the
    # working copy has to be resolved through the change link before the write
    # and created if this is the branch's first edit of the workspace.
    workspace = visible_scoped_row_or_none(session, DocumentWorkspace, version.asset_id)
    if workspace is None:
        raise RestoreError(f"DocumentWorkspace {version.asset_id} not found")
    workspace = ensure_working_copy(
        session,
        workspace,
        resource_kind=AssetKind.DOCUMENT_WORKSPACE.value,
        display_name=workspace.name,
        actor_id=actor_id,
    )

    _inherit_history_access(session, AssetKind.DOCUMENT_WORKSPACE, workspace.id, version.id)
    snap = version.snapshot
    operation = create_provenance_operation(
        session,
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        project_id=workspace.project_id,
        operation_type="version_restore",
        origin_class=ORIGIN_LEGACY_UNATTRIBUTED,
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT if actor_id is not None else EMITTER_KIND_SYSTEM,
            user_id=actor_id,
            tool_name="asset_version.restore",
        ),
        tenant_id=workspace.tenant_id,
        metadata_json={"source_version_id": str(version.id)},
    )
    _apply_scalar(workspace, snap, "name")
    _apply_scalar(workspace, snap, "description")
    _apply_scalar(workspace, snap, "content_format")
    _apply_scalar(workspace, snap, "materialized_text")
    # Snapshots before migration 0187 carry the legacy JSON under the
    # old ``materialized_json`` key; snapshots after carry it under
    # both names. Read the new name first, fall back to the old, so
    # restore preserves the legacy JSON regardless of when the
    # snapshot was captured.
    legacy_json = snap.get("legacy_blocknote_json")
    if legacy_json is None:
        legacy_json = snap.get("materialized_json")
    if legacy_json is not None:
        workspace.legacy_blocknote_json = legacy_json
    _apply_scalar(workspace, snap, "settings_json")
    if "archived_at" in snap:
        workspace.archived_at = _iso_to_datetime(snap.get("archived_at"), field="archived_at")

    session.add(workspace)
    session.flush()
    replace_current_unit_provenance(
        session,
        operation=operation,
        units=document_text_units(workspace.materialized_text or ""),
    )

    collabs = session.scalars(
        select(CollabDocument)
        .where(CollabDocument.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value)
        .where(CollabDocument.asset_id == workspace.id)
    ).all()
    for collab in collabs:
        collab.materialized_text = workspace.materialized_text
        collab.materialized_json = workspace.legacy_blocknote_json
        collab.ydoc_state = None
        collab.updated_by = actor_id
        session.add(collab)

    create_version_snapshot = build_document_workspace_snapshot(workspace)
    restore_version = create_version(
        session,
        AssetKind.DOCUMENT_WORKSPACE,
        workspace.id,
        create_version_snapshot,
        label=f"restored_from_v{version.version_number}",
        actor_id=actor_id,
        tenant_id=workspace.tenant_id,
    )
    for collab in collabs:
        collab.last_checkpoint_version_id = restore_version.id
        session.add(collab)
    logger.info(
        "Restored document workspace %s content from version %s (v%d)",
        workspace.id,
        version.id,
        version.version_number,
    )
    return workspace


def restore_transform_content(
    session: Session,
    version_id: uuid.UUID,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> Transform:
    """Restore the Transform's authored content + scheduling
    config from the snapshot.

    Fields touched: ``display_name``, ``description``, ``kind``,
    ``operation_kind``, ``operation_config``, ``source_code``,
    ``inputs``, ``schedule_cron``, ``auto_rerun_on_upstream``. Increments
    ``Transform.version`` (the optimistic-concurrency counter)
    so the next concurrent edit detects the restore.

    **Not** touched: ``output_asset_kind`` / ``output_asset_id``
    (derived state from the executor — restoring would point at
    a stale or replaced DataTable; the next run re-stamps),
    ``last_run_at`` (scheduler state), ``project_id`` /
    ``tenant_id`` / ``created_by`` / ``created_at`` (row
    identity, immutable).

    After the content write, captures a fresh snapshot labeled
    ``restored_from_v{N}`` so the restore itself appears in the
    history.
    """
    version = get_version(session, version_id)
    if version.asset_kind != AssetKind.TRANSFORM.value:
        raise RestoreError(f"Version {version_id} is a {version.asset_kind}, not a transform")
    # ``version.asset_id`` is the logical (Main) id, so inside a branch the
    # working copy has to be resolved through the change link before the write
    # and created if this is the branch's first edit of the transform.
    transform = visible_scoped_row_or_none(session, Transform, version.asset_id)
    if transform is None:
        raise RestoreError(f"Transform {version.asset_id} not found")
    transform = ensure_working_copy(
        session,
        transform,
        resource_kind=AssetKind.TRANSFORM.value,
        display_name=transform.display_name,
        actor_id=actor_id,
    )

    _inherit_history_access(session, AssetKind.TRANSFORM, transform.id, version.id)
    snap = version.snapshot
    _apply_scalar(transform, snap, "display_name")
    _apply_scalar(transform, snap, "description")
    _apply_scalar(transform, snap, "kind")
    _apply_scalar(transform, snap, "operation_kind")
    _apply_scalar(transform, snap, "operation_config")
    _apply_scalar(transform, snap, "source_code")
    _apply_scalar(transform, snap, "inputs")
    _apply_scalar(transform, snap, "schedule_cron")
    _apply_scalar(transform, snap, "auto_rerun_on_upstream")
    # Bump the optimistic-concurrency counter so any in-flight
    # edits with a stale ``if_match_version`` see the conflict.
    # Without this, two operators racing edit + restore would
    # land an inconsistent merged row.
    transform.version = (transform.version or 1) + 1

    session.add(transform)
    session.flush()

    restore_version = snapshot_transform(
        session,
        transform.id,
        label=f"restored_from_v{version.version_number}",
        actor_id=actor_id,
    )
    collabs = session.scalars(
        select(CollabDocument)
        .where(CollabDocument.asset_kind == AssetKind.TRANSFORM.value)
        .where(CollabDocument.asset_id == transform.id)
        .where(col(CollabDocument.doc_key).in_(["source_code", "body"]))
    ).all()
    for collab in collabs:
        collab.materialized_text = transform.source_code
        collab.materialized_json = restore_version.snapshot
        collab.ydoc_state = None
        collab.schema_version = (collab.schema_version or 1) + 1
        collab.updated_by = actor_id
        collab.last_checkpoint_version_id = restore_version.id
        session.add(collab)
    logger.info(
        "Restored transform %s content from version %s (v%d)",
        transform.id,
        version.id,
        version.version_number,
    )
    return transform


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _apply_scalar(model: Any, snap: dict[str, Any], field: str) -> None:
    """Copy ``snap[field]`` onto the model attribute when the key
    is present in the snapshot. Skips missing keys (an older
    snapshot without a newer field leaves that field as-is).
    """
    if field in snap:
        setattr(model, field, snap[field])


def _iso_to_datetime(value: Any, *, field: str):
    """Parse an ISO-8601 string back to a datetime, or return
    ``None`` / pass-through. Mirrors the ``archived_at`` coercion
    the snapshot recorders use in reverse.

    Raises :class:`RestoreError` on an unparseable string rather
    than silently returning None — silently un-archiving an asset
    because the snapshot blob got corrupted would be invisible in
    the audit trail.
    """
    if value is None:
        return None
    if isinstance(value, str):
        from datetime import datetime

        try:
            return datetime.fromisoformat(value)
        except ValueError as exc:
            raise RestoreError(
                f"Snapshot {field} value is not a valid ISO-8601 timestamp: {value!r}"
            ) from exc
    return value


# Re-export so endpoint code can import RestoreError without a
# second import line on top of the restore functions.
__all__ = [
    "AssetVersionNotFoundError",
    "RestoreError",
    "restore_datatable_metadata",
    "restore_document_metadata",
    "restore_document_workspace_content",
    "restore_transform_content",
]
