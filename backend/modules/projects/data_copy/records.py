"""Copy a template's uploaded files, documents and map overlays into a new project.

Each copy takes the id the copy assigned up front, so a function, an app or a
record that names the template's file or document names the copy instead.

Object keys are scoped (and may be encrypted) per tenant, so bytes are read
under the template's storage scope and written under the copy's. Each write is
registered with the transaction, so a copy that rolls back deletes it again.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.files.persistence import file_blob_key
from backend.core.ingestion.source_blobs import source_blob_key
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.file_asset import FileAsset
from backend.models.knowledge.geo_raster_overlays import GeoRasterOverlay
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.document_vector_queue import PENDING_EMBEDDING
from backend.modules.library.transfers.blob_stream import copy_blob
from backend.modules.library.transfers.copy_document import DOCUMENT_CHILD_FIELDS
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.ontology.geo.raster_overlays import (
    RasterOverlaySettings,
    upsert_raster_overlay,
)
from backend.modules.projects.definition_copy.ids import IdMap

_BATCH = 200


def copy_files(
    session: Session,
    *,
    files: list[FileAsset],
    ids: IdMap,
    source: Project,
    target: Project,
    actor_id: uuid.UUID | None,
) -> dict[uuid.UUID, FileAsset]:
    """Each copied file, by its template id."""
    copies: dict[uuid.UUID, FileAsset] = {}
    for row in files:
        copy_id = ids.created[row.id]
        key = file_blob_key(project_id=target.id, file_id=copy_id)
        size = _copy_bytes(
            session,
            source=source,
            source_key=row.blob_key,
            target=target,
            target_key=key,
            content_type=row.content_type,
        )
        copies[row.id] = FileAsset(
            id=copy_id,
            tenant_id=target.tenant_id,
            project_id=target.id,
            name=row.name,
            filename=row.filename,
            content_type=row.content_type,
            size_bytes=size,
            blob_key=key,
            content_hash=row.content_hash,
            preview_text=row.preview_text,
            extra_metadata=ids.remap(row.extra_metadata or {}, where=f"File {row.name!r}"),
            created_by=actor_id,
        )
    session.add_all(list(copies.values()))
    session.flush()
    return copies


def copy_documents(
    session: Session,
    *,
    documents: list[Document],
    chunk_ids: dict[uuid.UUID, list[uuid.UUID]],
    ids: IdMap,
    source: Project,
    target: Project,
) -> None:
    """Copy each document with its chunks and elements.

    A copied document with chunks waits ``PENDING_EMBEDDING`` until the
    organization's own embedding model makes its vectors.
    """
    for row in documents:
        copy_id = ids.created[row.id]
        key = None
        if row.original_blob_key:
            key = source_blob_key(project_id=target.id, document_id=copy_id)
            _copy_bytes(
                session,
                source=source,
                source_key=row.original_blob_key,
                target=target,
                target_key=key,
                content_type=row.mime_type,
            )
        chunks = chunk_ids.get(row.id, [])
        document = Document(
            id=copy_id,
            tenant_id=target.tenant_id,
            project_id=target.id,
            title=row.title,
            source_path=row.source_path,
            mime_type=row.mime_type,
            kind=row.kind,
            original_blob_key=key,
            content_hash=row.content_hash,
            extra_metadata=ids.remap(row.extra_metadata or {}, where=f"Document {row.title!r}"),
            source_document_id=ids.created.get(row.source_document_id)
            if row.source_document_id
            else None,
            chunk_count=len(chunks),
            processing_status=PENDING_EMBEDDING if chunks else "complete",
        )
        session.add(document)
        session.flush()
        _copy_children(session, source=source, source_id=row.id, target=document, ids=ids)


def _copy_bytes(
    session: Session,
    *,
    source: Project,
    source_key: str,
    target: Project,
    target_key: str,
    content_type: str,
) -> int:
    return copy_blob(
        session,
        source_key,
        target_key,
        content_type,
        _no_checkpoint,
        source_scope=project_storage_scope(source.tenant_id, source.id),
        target_scope=project_storage_scope(target.tenant_id, target.id),
    )


def _no_checkpoint() -> None:
    """A template copy runs to completion; there is no cancellation to observe."""


def _copy_children(
    session: Session, *, source: Project, source_id: uuid.UUID, target: Document, ids: IdMap
) -> None:
    for model, table, order, fields in DOCUMENT_CHILD_FIELDS:
        # Tenant row security shows the template's rows only to its own tenant,
        # so they are read under that scope and written under the copy's.
        # These identifiers come exclusively from the Library's fixed schema.
        with tenant_scope(source.tenant_id):
            rows = (
                session.execute(
                    text(
                        f"SELECT id,{','.join(fields)} FROM {table} WHERE document_id=:id "
                        f"ORDER BY {order},id"
                    ),
                    {"id": source_id},
                )
                .mappings()
                .all()
            )
        # A chunk keeps the id the copy assigned it, so a citation naming the
        # template's chunk names its copy. Elements are named by no one.
        keeps_id = model is DocumentChunk
        copies = [
            model(
                id=ids.created[values["id"]] if keeps_id else uuid.uuid4(),
                tenant_id=target.tenant_id,
                project_branch_id=None,
                document_id=target.id,
                **{name: values[name] for name in fields},
            )
            for values in rows
        ]
        for start in range(0, len(copies), _BATCH):
            session.add_all(copies[start : start + _BATCH])
            session.flush()


def copy_overlays(
    session: Session,
    *,
    overlays: list[GeoRasterOverlay],
    files: dict[uuid.UUID, FileAsset],
    ids: IdMap,
    target: Project,
    actor_id: uuid.UUID | None,
) -> None:
    for row in overlays:
        entity_id = ids.created[row.entity_id] if row.entity_id else None
        settings = RasterOverlaySettings.model_validate(
            {
                "label": row.label,
                "bounds": (row.west, row.south, row.east, row.north),
                "opacity": row.opacity,
                "draw_order": row.draw_order,
                "legend": row.legend,
                "entity_id": entity_id,
            }
        )
        upsert_raster_overlay(
            session,
            project=target,
            key=row.key,
            overlay_settings=settings,
            file_asset=files[row.source_file_id],
            entity_id=entity_id,
            actor=None,
            actor_id=actor_id,
            provenance={"copied_from_template_overlay": row.key},
        )


__all__ = ["copy_documents", "copy_files", "copy_overlays"]
