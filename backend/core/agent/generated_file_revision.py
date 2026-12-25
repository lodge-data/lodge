"""Revise an agent-delivered File asset in place.

When the agent re-delivers a filename it already delivered in the same
conversation, the existing FileAsset is updated instead of creating a
duplicate: same asset id (links, citation pills, and conversation-asset
cards stay valid), new content blob, bumped ``metadata["version"]``.

History is preserved through the generic :class:`AssetVersion` store
(``backend/modules/versions``): before mutating, the prior FileAsset
state — including its blob key — is snapshotted via ``create_version``.
Each revision writes its bytes to a fresh versioned blob key, so the
blob referenced by every historical snapshot remains readable.
"""

from __future__ import annotations

import uuid
from hashlib import sha256
from pathlib import Path
from typing import Any

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.files.persistence import file_revision_blob_key
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope
from backend.models.automation import AgentProjectAsset
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import record_edge
from backend.modules.object_storage import get_object_storage
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.versions.core.service import create_version

_SNAPSHOT_PREVIEW_CHARS = 2_000


def find_revisable_file_asset(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    conversation_id: uuid.UUID,
    filename: str,
) -> tuple[FileAsset, AgentProjectAsset] | None:
    """Locate the deliverable a re-delivery of ``filename`` should revise.

    Scoped to the conversation's own file attachments so the same filename
    delivered in a different conversation never matches. Only assets the
    agent generated (``metadata["agent_generated"]``) are revisable —
    operator uploads that happen to share a filename are left alone, as are
    deleted/archived assets. Newest attachment wins when several match
    (earlier ``deliver_as_new`` copies keep their history).
    """
    safe_filename = Path(filename).name.strip()[:512]
    if not safe_filename:
        return None
    attachments = session.exec(
        select(AgentProjectAsset)
        .where(AgentProjectAsset.project_id == project_id)
        .where(
            or_(
                col(AgentProjectAsset.tenant_id) == tenant_id,
                col(AgentProjectAsset.tenant_id).is_(None),
            )
        )
        .where(AgentProjectAsset.conversation_id == conversation_id)
        .where(AgentProjectAsset.asset_kind == AssetKind.FILE.value)
        .order_by(col(AgentProjectAsset.created_at).desc())
    ).all()
    for attached in attachments:
        file_asset = session.get(FileAsset, attached.asset_id)
        if file_asset is None or file_asset.project_id != project_id:
            continue
        if file_asset.deleted_at is not None or file_asset.archived_at is not None:
            continue
        if file_asset.filename != safe_filename:
            continue
        if (file_asset.extra_metadata or {}).get("agent_generated") is not True:
            continue
        return file_asset, attached
    return None


def list_conversation_deliverable_filenames(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    conversation_id: uuid.UUID,
) -> list[str]:
    """Filenames of agent-generated deliverables in this conversation."""
    attachments = session.exec(
        select(AgentProjectAsset)
        .where(AgentProjectAsset.project_id == project_id)
        .where(
            or_(
                col(AgentProjectAsset.tenant_id) == tenant_id,
                col(AgentProjectAsset.tenant_id).is_(None),
            )
        )
        .where(AgentProjectAsset.conversation_id == conversation_id)
        .where(AgentProjectAsset.asset_kind == AssetKind.FILE.value)
    ).all()
    filenames: list[str] = []
    for attached in attachments:
        file_asset = session.get(FileAsset, attached.asset_id)
        if file_asset is None or file_asset.project_id != project_id:
            continue
        if file_asset.deleted_at is not None or file_asset.archived_at is not None:
            continue
        if (file_asset.extra_metadata or {}).get("agent_generated") is not True:
            continue
        if file_asset.filename:
            filenames.append(file_asset.filename)
    return filenames


def revise_generated_file_asset(
    session: Session,
    *,
    file_asset: FileAsset,
    attached: AgentProjectAsset,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    content: bytes,
    content_type: str,
    display_name: str | None = None,
    summary: str | None = None,
    text: str | None = None,
    source: str = "agent_artifact_generation",
    role: str | None = None,
    emitter: EmitterEnvelope | None = None,
) -> tuple[FileAsset, AgentProjectAsset, int, int]:
    """Replace a delivered file's content in place, preserving history.

    Returns ``(file_asset, attached, provenance_records, new_version)``.
    Caller owns the transaction; this flushes but does not commit.
    """
    from backend.core.security.malware import scan_bytes

    scan_bytes(content)
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError("project not found for generated file revision")
    if tenant_id != project.tenant_id:
        raise ValueError("generated file revision tenant_id does not match project")
    # Revising a Main-owned deliverable from inside a branch has to fork the
    # FileAsset first, otherwise every row mutation below is refused at flush.
    # The version snapshot is taken from the copy so the branch's history is
    # its own; Main keeps serving the bytes it already had.
    file_asset = ensure_working_copy(
        session,
        file_asset,
        resource_kind=AssetKind.FILE.value,
        display_name=file_asset.name,
        actor_id=actor_id,
    )
    if attached.asset_id != file_asset.id:
        # The attach row is a Main row that other branches still read, and it
        # has no registered asset kind, so it cannot have a working copy. The
        # branch gets its own attachment instead, stamped by the write guard
        # and pointing at the forked file.
        attached = AgentProjectAsset(
            tenant_id=attached.tenant_id,
            project_id=attached.project_id,
            conversation_id=attached.conversation_id,
            asset_kind=attached.asset_kind,
            asset_id=file_asset.id,
            display_name=attached.display_name,
            summary=attached.summary,
            metadata_json=dict(attached.metadata_json or {}),
            created_by=actor_id,
        )
        session.add(attached)
        session.flush()

    prior_version = _current_version(file_asset)
    new_version = prior_version + 1
    create_version(
        session,
        AssetKind.FILE,
        file_asset.id,
        _file_asset_snapshot(file_asset, version=prior_version),
        label=f"v{prior_version}",
        actor_id=actor_id,
        tenant_id=tenant_id,
    )

    # New bytes land on a versioned key; the prior blob stays readable at
    # the key the AssetVersion snapshot recorded. A put failure raises
    # before any row mutation below.
    new_blob_key = file_revision_blob_key(
        project_id=project_id, file_id=file_asset.id, version=new_version
    )
    get_object_storage().put(new_blob_key, content, content_type=content_type)

    file_asset.blob_key = new_blob_key
    file_asset.size_bytes = len(content)
    file_asset.content_type = content_type
    file_asset.content_hash = sha256(content).hexdigest()
    # Preview text describes the new content; a stale excerpt of the old
    # revision would mislead search/preview, so absent text clears it.
    file_asset.preview_text = text or None
    if display_name:
        file_asset.name = display_name[:1024]
    metadata = dict(file_asset.extra_metadata or {})
    metadata["version"] = new_version
    metadata["source"] = source
    if role:
        metadata["role"] = role
    file_asset.extra_metadata = metadata
    session.add(file_asset)

    attached.display_name = file_asset.name
    if summary:
        attached.summary = summary
    attached.metadata_json = {
        **(attached.metadata_json or {}),
        "source": source,
        "filename": file_asset.filename,
        "content_type": file_asset.content_type,
        "size_bytes": file_asset.size_bytes,
        "version": new_version,
        **({"role": role} if role else {}),
    }
    session.add(attached)
    session.flush()

    edge_emitter = emitter or EmitterEnvelope(
        emitter_kind=EMITTER_KIND_AGENT,
        user_id=actor_id,
        conversation_id=conversation_id,
        tool_name="run_python",
        extra={"generation_source": source},
    )
    turn_locator = (
        {"turn_index": edge_emitter.turn_index} if edge_emitter.turn_index is not None else None
    )
    records = 0
    record_edge(
        session,
        upstream_kind=AssetKind.CONVERSATION,
        upstream_id=conversation_id,
        downstream_kind=AssetKind.FILE,
        downstream_id=file_asset.id,
        edge_type="edited_from",
        tenant_id=tenant_id,
        created_by=actor_id,
        locator=turn_locator,
        downstream_locator={
            "surface": "original_blob",
            "filename": file_asset.filename,
        },
        emitter=edge_emitter,
        edge_metadata={
            "display_surface": "agent_artifact",
            "revision": True,
            "version": new_version,
            "filename": file_asset.filename,
            "content_type": file_asset.content_type,
            "size_bytes": file_asset.size_bytes,
        },
    )
    records += 1

    from backend.core.agent.agent_project_assets import (
        _record_context_asset_edges_to_file,
    )

    records += _record_context_asset_edges_to_file(
        session,
        conversation_id=conversation_id,
        project_id=project_id,
        tenant_id=tenant_id,
        file_asset=file_asset,
        emitter=edge_emitter,
        actor_id=actor_id,
    )
    from backend.modules.managed_pipelines.runtime.artifact_access import (
        protect_conversation_artifact,
    )

    protect_conversation_artifact(
        session, project, conversation_id, "file", file_asset.id, written=True
    )
    return file_asset, attached, records, new_version


def _current_version(file_asset: FileAsset) -> int:
    raw = (file_asset.extra_metadata or {}).get("version")
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        return 1
    try:
        return max(int(raw), 1)
    except ValueError:
        return 1


def _file_asset_snapshot(file_asset: FileAsset, *, version: int) -> dict[str, Any]:
    """Bounded point-in-time record of the FileAsset row being replaced."""
    preview = file_asset.preview_text or ""
    return {
        "file_id": str(file_asset.id),
        "project_id": str(file_asset.project_id) if file_asset.project_id else None,
        "version": version,
        "name": file_asset.name,
        "filename": file_asset.filename,
        "content_type": file_asset.content_type,
        "size_bytes": int(file_asset.size_bytes or 0),
        "blob_key": file_asset.blob_key,
        "content_hash": file_asset.content_hash,
        "preview_text_excerpt": preview[:_SNAPSHOT_PREVIEW_CHARS] or None,
        "preview_text_truncated": len(preview) > _SNAPSHOT_PREVIEW_CHARS,
        "metadata": dict(file_asset.extra_metadata or {}),
        "created_at": file_asset.created_at.isoformat() if file_asset.created_at else None,
        "updated_at": file_asset.updated_at.isoformat() if file_asset.updated_at else None,
    }


__all__ = [
    "find_revisable_file_asset",
    "list_conversation_deliverable_filenames",
    "revise_generated_file_asset",
]
