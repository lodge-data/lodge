"""Durable ownership for a connector's in-flight checked object."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlmodel import col, select

from backend.config import settings
from backend.core.files.persistence import file_blob_key
from backend.models.file_upload_sessions import FileUploadSession
from backend.modules.object_storage import project_storage_scope
from backend.modules.object_storage.cleanup import delete_written_keys
from backend.modules.project_branches.branches import current_branch


def create_owner(session_factory: Callable, connector: Any, file_info: Any, key: str) -> uuid.UUID:
    """Record cleanup ownership before any persistent source bytes are written."""
    if not valid_owned_key(connector.project_id, key):
        raise ValueError("Invalid connector staging object")
    with session_factory() as session:
        branch = current_branch(session, project_id=connector.project_id)
        row = FileUploadSession(
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            project_branch_id=branch.id if branch else None,
            filename=(file_info.name or file_info.path)[:512],
            content_type=(file_info.mime_type or "application/octet-stream")[:256],
            size_bytes=file_info.size,
            chunk_bytes=file_info.size,
            expires_at=datetime.now(timezone.utc)
            + timedelta(hours=max(72, settings.upload_session_ttl_hours)),
            finalization_context={"connector_staging_key": key},
        )
        session.add(row)
        session.commit()
        return row.id


class ConnectorStagingInProgress(ValueError):
    """Project deletion must be retried after connector cleanup."""


def require_no_connector_staging(session, project_id: uuid.UUID, tenant_id) -> None:
    """Keep cleanup evidence alive while a project is being removed."""
    owner = session.exec(
        select(FileUploadSession.id)
        .where(
            FileUploadSession.project_id == project_id,
            FileUploadSession.tenant_id == tenant_id,
            col(FileUploadSession.finalization_context)["connector_staging_key"].astext.is_not(
                None
            ),
        )
        .execution_options(include_all_project_branches=True)
        .limit(1)
    ).first()
    if owner is not None:
        raise ConnectorStagingInProgress(
            "A connector file transfer or its cleanup is still in progress; "
            "retry project deletion after it finishes"
        )


def require_owner(session, owner_id: uuid.UUID, project_id: uuid.UUID, tenant_id, key: str):
    row = session.exec(
        select(FileUploadSession).where(FileUploadSession.id == owner_id).with_for_update()
    ).first()
    if (
        row is None
        or row.project_id != project_id
        or row.tenant_id != tenant_id
        or (row.finalization_context or {}).get("connector_staging_key") != key
    ):
        raise ValueError("Connector staging ownership is unavailable")
    return row


def record_scan_allocation(
    session_factory: Callable, owner_id, project_id, tenant_id, key, name
) -> None:
    if (
        not isinstance(name, str)
        or not name.startswith("scans/")
        or str(uuid.UUID(name[6:])) != name[6:]
    ):
        raise ValueError("Invalid scanner staging object")
    with session_factory() as session:
        row = require_owner(session, owner_id, project_id, tenant_id, key)
        row.finalization_context = {**(row.finalization_context or {}), "scan_blob": name}
        session.add(row)
        session.commit()


def record_pending_scan(
    session_factory: Callable, owner_id, project_id, tenant_id, key, proof
) -> None:
    from backend.core.security.azure_malware import PendingScan

    pending = PendingScan(**proof)
    with session_factory() as session:
        row = require_owner(session, owner_id, project_id, tenant_id, key)
        allocated = (row.finalization_context or {}).get("scan_blob")
        if allocated and allocated != pending.blob_name:
            raise ValueError("Scanner evidence does not match the allocated object")
        row.finalization_context = {
            **(row.finalization_context or {}),
            "pending_scan": pending.as_payload(),
        }
        session.add(row)
        session.commit()


def valid_owned_key(project_id: uuid.UUID, key: str) -> bool:
    try:
        name = key.removeprefix(f"files/{project_id}/").removesuffix(".bin")
        return key == file_blob_key(project_id=project_id, file_id=uuid.UUID(name))
    except (ValueError, AttributeError):
        return False


def discard_owner(session_factory: Callable, owner_id, connector, key: str, storage) -> None:
    """Delete only uncommitted bytes; retain the owner if any cleanup fails."""
    with session_factory() as session:
        row = require_owner(session, owner_id, connector.project_id, connector.tenant_id, key)
        from backend.models.file_asset import FileAsset

        referenced = session.exec(
            select(FileAsset.id)
            .where(
                FileAsset.project_id == connector.project_id,
                FileAsset.tenant_id == connector.tenant_id,
                FileAsset.blob_key == key,
            )
            .execution_options(include_all_project_branches=True)
            .limit(1)
        ).first()
        pending = (row.finalization_context or {}).get("pending_scan")
        scan_blob = (row.finalization_context or {}).get("scan_blob")
        if pending:
            from backend.core.security.azure_malware import PendingScan, delete_scan

            receipt = PendingScan(**pending)
            if scan_blob and scan_blob != receipt.blob_name:
                raise ValueError("Scanner evidence does not match the allocated object")
            delete_scan(receipt)
        elif scan_blob:
            from backend.core.security.azure_malware import delete_scan_blob

            delete_scan_blob(scan_blob)
        if referenced is None:
            with project_storage_scope(connector.tenant_id, connector.project_id):
                delete_written_keys(storage, [key])
        session.delete(row)
        session.commit()
