"""Files recorded as an object's media evidence."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, AssetEdge, EmitterEnvelope
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.citations import record_citations
from backend.modules.lineage.service.types import (
    CITATION_EDGE_TYPE_EVIDENCE_FOR,
    CitationSource,
)

#: The entity locator media evidence is filed under, as the entity inspector's
#: media section files it.
MEDIA_PROPERTY = "media"

#: ``FileAsset.metadata["source"]`` of bytes a user sent through the project
#: upload route, as opposed to files a pipeline, agent or connector wrote on
#: their behalf.
DIRECT_UPLOAD_SOURCE = "project_file_upload"


def uploaded_directly_by(
    session: Session,
    project_id: uuid.UUID,
    file_ids: list[uuid.UUID],
    user_id: uuid.UUID | None,
) -> bool:
    """Whether every one of ``file_ids`` is a live file ``user_id`` uploaded here.

    Only bytes the user sent themselves count. A materialized function output or
    an agent-written file also carries a ``created_by``, but its content came
    from data the user may not be entitled to read.
    """
    wanted = set(file_ids)
    if user_id is None or not wanted:
        return False
    own = set(
        session.exec(
            select(FileAsset.id)
            .where(col(FileAsset.id).in_(wanted))
            .where(FileAsset.project_id == project_id)
            .where(FileAsset.created_by == user_id)
            .where(col(FileAsset.deleted_at).is_(None))
            .where(col(FileAsset.extra_metadata)["source"].as_string() == DIRECT_UPLOAD_SOURCE)
        )
    )
    return own == wanted


def _media_citations(column):
    """``column`` of each file-to-entity citation filed as media evidence."""
    return (
        select(column)
        .where(AssetEdge.upstream_kind == AssetKind.FILE.value)
        .where(AssetEdge.downstream_kind == AssetKind.ENTITY.value)
        .where(AssetEdge.edge_type == CITATION_EDGE_TYPE_EVIDENCE_FOR)
        .where(col(AssetEdge.downstream_locator)["property"].as_string() == MEDIA_PROPERTY)
    )


def require_project_files(
    session: Session, project_id: uuid.UUID, file_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    """The distinct ``file_ids``, all live files in ``project_id``.

    Raises ``ValueError`` when one is missing, deleted, or in another project,
    rather than dropping it: the caller asked for that evidence.
    """
    wanted = list(dict.fromkeys(file_ids))
    if not wanted:
        return []
    found = set(
        session.exec(
            select(FileAsset.id)
            .where(col(FileAsset.id).in_(wanted))
            .where(FileAsset.project_id == project_id)
            .where(col(FileAsset.deleted_at).is_(None))
        )
    )
    if found != set(wanted):
        raise ValueError("Every evidence file must be a file in this project")
    return wanted


def cite_entity_evidence_files(
    session: Session,
    entity: Entity,
    file_ids: list[uuid.UUID],
    *,
    actor_id: uuid.UUID | None,
) -> None:
    """Record each file (checked by :func:`require_project_files`) as media evidence."""
    if not file_ids:
        return
    record_citations(
        session,
        target_kind=AssetKind.ENTITY,
        target_id=entity.id,
        target_locator={"property": MEDIA_PROPERTY},
        sources=[
            CitationSource(
                kind=AssetKind.FILE, id=file_id, edge_type=CITATION_EDGE_TYPE_EVIDENCE_FOR
            )
            for file_id in file_ids
        ],
        emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_USER_DIRECT, user_id=actor_id),
        tenant_id=entity.tenant_id,
    )


def entity_media_files(session: Session, entity: Entity, *, limit: int) -> list[FileAsset]:
    """The live project files cited as ``entity``'s media evidence, oldest first."""
    cited = (
        _media_citations(AssetEdge.upstream_id)
        .where(AssetEdge.tenant_id == entity.tenant_id)
        .where(AssetEdge.downstream_id == entity.id)
    )
    return list(
        session.exec(
            select(FileAsset)
            .where(col(FileAsset.id).in_(cited))
            .where(FileAsset.project_id == entity.project_id)
            .where(col(FileAsset.deleted_at).is_(None))
            .order_by(col(FileAsset.created_at))
            .limit(limit)
        )
    )


def entities_citing_media_file(session: Session, file_asset: FileAsset) -> list[uuid.UUID]:
    """Every entity in the file's project that cites it as media evidence."""
    citing = (
        _media_citations(AssetEdge.downstream_id)
        .where(AssetEdge.tenant_id == file_asset.tenant_id)
        .where(AssetEdge.upstream_id == file_asset.id)
    )
    return list(
        session.exec(
            select(Entity.id)
            .where(col(Entity.id).in_(citing))
            .where(Entity.project_id == file_asset.project_id)
        )
    )


__all__ = [
    "DIRECT_UPLOAD_SOURCE",
    "MEDIA_PROPERTY",
    "cite_entity_evidence_files",
    "entities_citing_media_file",
    "entity_media_files",
    "require_project_files",
    "uploaded_directly_by",
]
