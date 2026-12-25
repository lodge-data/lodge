"""Scheduled reclamation of abandoned chunked-upload staging.

A chunked upload stages one object per part and releases them when it
completes or is cancelled. What is left over is the upload nobody came
back to: a closed laptop, a killed tab, a browser that lost the network
and never retried. Those parts are real stored bytes with no asset
pointing at them, so a sweep owns their end of life.

Terminal sessions are swept too. Their parts are normally released
inline, but that release is deliberately best-effort -- a storage hiccup
there must not fail an upload that already produced a durable file -- so
this is where anything it missed is finally reclaimed.

The sweep runs unattended with no branch or tenant scope of its own,
while the sessions it reclaims belong to specific ones. It therefore
reads across branches explicitly (registered in
``CROSS_BRANCH_LOOKUP_MODULES``) and re-enters each session's own tenant
and branch scope before touching that session's objects or row. A
branch-scoped read here would see only Main's sessions and then mistake
a live branch upload for an abandoned one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.file_upload_sessions import (
    FileUploadSession,
)
from backend.modules.object_storage import project_storage_scope

logger = logging.getLogger(__name__)

#: Sessions considered per tick. The scheduler runs tasks serially, so an
#: unbounded sweep would hold up every other periodic task behind it.
#: Anything left over is picked up on the next tick.
SWEEP_BATCH = 200

#: Staged parts deleted per tick. Bounding only the session count is not
#: enough: one abandoned multi-gigabyte upload can hold hundreds of
#: parts, and object deletes are one blocking round trip each, so a
#: session-only bound still lets a single tick issue tens of thousands
#: of them and stall every connector queued behind this task.
SWEEP_PART_BUDGET = 2_000


@dataclass(frozen=True)
class UploadSweepResult:
    sessions_reclaimed: int
    parts_deleted: int


def run_scheduled_upload_session_sweep(session: Session) -> UploadSweepResult:
    """Release staged parts for expired and finished upload sessions."""
    # Object storage is reached from inside the handler, as the document
    # retention purge does: a scheduler registry module that pulls the
    # storage package in at import time becomes its first importer, and
    # that package only initializes cleanly once the asset modules above
    # it are already loaded.
    from backend.core.files.staged_uploads import staged_part_keys
    from backend.modules.object_storage.cleanup import purge_blob_keys_strict

    now = datetime.now(timezone.utc)
    stale = session.scalars(
        select(FileUploadSession)
        .where(
            col(FileUploadSession.expires_at) <= now,
        )
        .order_by(col(FileUploadSession.expires_at))
        .limit(SWEEP_BATCH)
        .execution_options(include_all_project_branches=True)
    ).all()

    # Everything the loop needs is read off the row before anything is
    # committed. A commit expires the instance, and re-reading a deleted
    # one raises -- which would turn an ordinary reclamation into an
    # error, and a logged failure into a second one.
    pending = [
        (
            upload.id,
            upload.project_id,
            upload.tenant_id,
            upload.project_branch_id,
            upload.received_chunks,
            dict(upload.finalization_context or {}),
        )
        for upload in stale
    ]

    parts_deleted = 0
    reclaimed = 0
    for upload_id, project_id, tenant_id, branch_id, chunk_count, details in pending:
        if parts_deleted >= SWEEP_PART_BUDGET:
            break
        try:
            connector_key = details.get("connector_staging_key")
            if connector_key:
                from backend.core.ingestion.connector_staging_owner import valid_owned_key
                from backend.models.file_asset import FileAsset

                if not isinstance(connector_key, str) or not valid_owned_key(
                    project_id, connector_key
                ):
                    raise ValueError("Invalid connector staging object")
                with selected_branch_scope(branch_id):
                    locked = session.exec(
                        select(FileUploadSession)
                        .where(FileUploadSession.id == upload_id)
                        .with_for_update()
                    ).first()
                    if locked is None:
                        session.rollback()
                        continue
                    session.refresh(locked)
                    if locked.expires_at > now:
                        session.rollback()
                        continue
                    details = dict(locked.finalization_context or {})
                    if details.get("connector_staging_key") != connector_key:
                        raise ValueError("Connector staging object changed during cleanup")
                    referenced = session.exec(
                        select(FileAsset.id)
                        .where(
                            FileAsset.project_id == project_id,
                            FileAsset.tenant_id == tenant_id,
                            FileAsset.blob_key == connector_key,
                        )
                        .execution_options(include_all_project_branches=True)
                    ).first()
                    connector_key = connector_key if referenced is None else None
                    if connector_key:
                        with project_storage_scope(tenant_id, project_id):
                            parts_deleted += purge_blob_keys_strict([connector_key])
            start = details.get("cleanup_index", 0)
            end = min(chunk_count, start + SWEEP_PART_BUDGET - parts_deleted)
            with project_storage_scope(tenant_id, project_id):
                parts_deleted += purge_blob_keys_strict(
                    staged_part_keys(
                        project_id=project_id,
                        session_id=upload_id,
                        count=chunk_count,
                    )[start:end]
                )
            with selected_branch_scope(branch_id):
                row = session.get(FileUploadSession, upload_id)
                if row is None:
                    continue
                if end < chunk_count:
                    row.finalization_context = {**details, "cleanup_index": end}
                    session.add(row)
                    session.commit()
                    continue
                if details.get("pending_scan"):
                    from backend.core.security.azure_malware import PendingScan, delete_scan

                    pending_scan = PendingScan(**details["pending_scan"])
                    if details.get("scan_blob") and details["scan_blob"] != pending_scan.blob_name:
                        raise ValueError("Scanner staging evidence does not match")
                    delete_scan(pending_scan)
                elif details.get("scan_blob"):
                    from backend.core.security.azure_malware import delete_scan_blob

                    delete_scan_blob(details["scan_blob"])
                session.delete(row)
                session.commit()
            reclaimed += 1
        except Exception:
            # One unreachable object or contended row must not strand the
            # rest of the batch; the row stays and the next tick retries.
            session.rollback()
            logger.warning("Upload session %s could not be reclaimed", upload_id, exc_info=True)

    if reclaimed:
        logger.info(
            "Upload session sweep reclaimed %d session(s) and %d staged part(s)",
            reclaimed,
            parts_deleted,
        )
    return UploadSweepResult(sessions_reclaimed=reclaimed, parts_deleted=parts_deleted)


__all__ = [
    "SWEEP_BATCH",
    "SWEEP_PART_BUDGET",
    "UploadSweepResult",
    "run_scheduled_upload_session_sweep",
]
