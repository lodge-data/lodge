"""Stable connector file identity, immutable revisions, and legacy consolidation."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from sqlalchemy import or_, text
from sqlmodel import Session, col, select

from backend.core.files.persistence import (
    create_file_asset,
    create_registered_file_asset,
    file_revision_blob_key,
)
from backend.core.ingestion.large_connector_file import StagedConnectorFile
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.file_asset import FileAsset
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.project_branches.branches import current_branch
from backend.modules.versions import create_version


def _snapshot(file: FileAsset) -> dict[str, Any]:
    return {
        "file_id": str(file.id),
        "project_id": str(file.project_id),
        "name": file.name,
        "filename": file.filename,
        "content_type": file.content_type,
        "size_bytes": file.size_bytes,
        "blob_key": file.blob_key,
        "content_hash": file.content_hash,
        "preview_text": file.preview_text,
        "metadata": dict(file.extra_metadata or {}),
        "created_at": file.created_at.isoformat(),
        "updated_at": file.updated_at.isoformat(),
    }


def _require_staged_scope(
    staged: StagedConnectorFile | None, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> None:
    if staged is not None:
        staged.require_verified(project_id, tenant_id)


def upsert_connector_file(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    connector_id: uuid.UUID,
    source_path: str,
    data: bytes | StagedConnectorFile,
    filename: str,
    content_type: str,
    name: str,
    metadata: dict[str, Any],
    object_storage: ObjectStorageBackend | None = None,
) -> FileAsset:
    """Advance one source file; the caller commits with its connector lineage.

    Identity includes the tenant, project, branch, connector, and provider path.
    The transaction lock also covers the first insert, when no row exists yet.
    Legacy copies remain readable by id, with their blobs and lineage intact.
    """
    staged = data if isinstance(data, StagedConnectorFile) else None
    _require_staged_scope(staged, project_id, tenant_id)
    branch = current_branch(session, project_id=project_id)
    branch_id = branch.id if branch is not None else None
    identity = f"connector_file:{tenant_id}:{project_id}:{branch_id}:{connector_id}:{source_path}"
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": identity}
    )
    matches = list(
        session.exec(
            select(FileAsset)
            .where(
                FileAsset.project_id == project_id,
                FileAsset.tenant_id == tenant_id,
                owned_by_clause(FileAsset, branch_id),
                col(FileAsset.deleted_at).is_(None),
                or_(
                    col(FileAsset.archived_at).is_(None),
                    col(FileAsset.extra_metadata)["superseded_by_file_id"].astext.is_(None),
                ),
                col(FileAsset.extra_metadata)["connector_config_id"].astext == str(connector_id),
                col(FileAsset.extra_metadata)["source_path"].astext == source_path,
            )
            .order_by(col(FileAsset.created_at), col(FileAsset.id))
            .with_for_update()
        ).all()
    )
    roots = [row for row in matches if not (row.extra_metadata or {}).get("superseded_by_file_id")]
    if not roots:
        roots = [row for row in matches if row.archived_at is None]
    if not roots:
        if staged is not None:
            file = create_registered_file_asset(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                created_by=None,
                filename=filename,
                content_type=content_type,
                size_bytes=staged.size,
                content_hash=staged.digest,
                name=name,
                metadata={**metadata, "version": 1},
            )
            file.blob_key = staged.key
            session.add(file)
            session.flush()
            return file
        assert isinstance(data, bytes)
        return create_file_asset(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            created_by=None,
            data=data,
            filename=filename,
            content_type=content_type,
            name=name,
            metadata={**metadata, "version": 1},
            object_storage=object_storage,
        )

    # Archiving hides a source without disconnecting it. Keep advancing that
    # file when no active original remains, rather than creating a visible copy.
    file = next((row for row in roots if row.archived_at is None), roots[0])
    if staged is not None:
        content_hash = staged.digest
    else:
        assert isinstance(data, bytes)
        content_hash = sha256(data).hexdigest()
    safe_filename = Path(filename).name.strip()[:512] or "artifact.bin"
    display_name = name[:1024]
    bytes_changed = file.content_hash != content_hash
    changed = (
        bytes_changed
        or file.filename != safe_filename
        or file.name != display_name
        or file.content_type != content_type
    )
    # Scan before snapshots, archiving, or writes, including repeated content.
    from backend.core.security.malware import scan_bytes

    if staged is None:
        assert isinstance(data, bytes)
        scan_bytes(data)
    if changed:
        create_version(
            session,
            AssetKind.FILE,
            file.id,
            _snapshot(file),
            label="Before connector sync",
            tenant_id=tenant_id,
        )
    for duplicate in matches:
        if duplicate.id == file.id or duplicate.archived_at is not None:
            continue
        # History stays on its original file so later access restrictions on
        # that copy also protect its earlier bytes.
        create_version(
            session,
            AssetKind.FILE,
            duplicate.id,
            _snapshot(duplicate),
            label="Earlier connector sync",
            tenant_id=tenant_id,
        )
        record_edge(
            session,
            upstream_kind=AssetKind.FILE,
            upstream_id=duplicate.id,
            downstream_kind=AssetKind.FILE,
            downstream_id=file.id,
            edge_type="derived_from",
            tenant_id=tenant_id,
            edge_metadata={"kind": "connector_file_consolidation"},
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_SYSTEM,
                tool_name="connector_file_consolidation",
            ),
        )
        duplicate.archived_at = datetime.now(timezone.utc)
        duplicate.extra_metadata = {
            **(duplicate.extra_metadata or {}),
            "superseded_by_file_id": str(file.id),
        }
        session.add(duplicate)

    if bytes_changed:
        # A UUID revision key cannot overwrite any prior blob, even after a
        # failed database commit and retry. History always names immutable bytes.
        if staged is None:
            assert isinstance(data, bytes)
            key = file_revision_blob_key(
                project_id=project_id, file_id=file.id, version=uuid.uuid4().int
            )
            with project_storage_scope(tenant_id, project_id):
                (object_storage or get_object_storage()).put(key, data, content_type=content_type)
            size_bytes = len(data)
        else:
            key = staged.key
            size_bytes = staged.size
        file.blob_key = key
        file.content_hash = content_hash
        file.size_bytes = size_bytes
        file.preview_text = None
    file.filename = safe_filename
    file.name = display_name
    file.content_type = content_type
    old_metadata = dict(file.extra_metadata or {})
    old_metadata.pop("superseded_by_file_id", None)
    version = old_metadata.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool):
        version = 1
    file.extra_metadata = {**old_metadata, **metadata, "version": max(1, version) + int(changed)}
    session.add(file)
    session.flush()
    return file
