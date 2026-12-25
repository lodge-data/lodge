"""Document persistence helpers for ingestion pipelines."""

import logging
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlmodel import Session, col, delete

from backend.core.ingestion.pdf_fallback import scrub_pg_unsafe
from backend.core.ingestion.source_blobs import (
    SOURCE_BLOB_ERROR,
    SourceBlobPersistenceError,
    mark_source_blob_failed,
    persist_source_blob,
    writable_document,
)
from backend.core.ingestion.tracker import record_processed
from backend.core.ingestion.unstructured_pipeline import Chunk, Element, PartitionResult
from backend.models.documents.documents import (
    Document,
    DocumentChunk,
    DocumentElement,
    document_parent_tenant_id,
)

if TYPE_CHECKING:
    from backend.modules.object_storage.base import ObjectStorageBackend

logger = logging.getLogger(__name__)


def persist_original_blob(
    *,
    session: Session,
    document_id: uuid.UUID,
    project_id: uuid.UUID,
    data: bytes,
    mime_type: str,
    object_storage: "ObjectStorageBackend | None",
) -> None:
    """Write the source bytes for a new/updated Document.

    The key remains UUID-only so filenames, source paths, and titles never
    leak through object keys or logs.
    """

    persist_source_blob(
        session=session,
        document_id=document_id,
        project_id=project_id,
        data=data,
        mime_type=mime_type,
        object_storage=object_storage,
    )


def stage_source_document_with_blob(
    *,
    session_factory: Callable[[], Session],
    object_storage: "ObjectStorageBackend | None",
    filename: str,
    title: str,
    mime_type: str,
    project_id: uuid.UUID,
    content_hash: str,
    data: bytes,
    connector_config_id: uuid.UUID | None = None,
    extra_metadata: dict | None = None,
) -> tuple[uuid.UUID | None, str | None]:
    """Create/update a pending source Document and persist its blob."""

    with session_factory() as session:
        doc = record_processed(
            session,
            source_path=filename,
            title=title,
            mime_type=mime_type,
            project_id=project_id,
            content_hash=content_hash,
            chunk_count=0,
            processing_status="pending",
            connector_config_id=connector_config_id,
            extra_metadata=extra_metadata,
            snapshot_on_complete=False,
        )
        try:
            persist_original_blob(
                session=session,
                document_id=doc.id,
                project_id=project_id,
                data=data,
                mime_type=mime_type,
                object_storage=object_storage,
            )
            session.commit()
        except SourceBlobPersistenceError:
            mark_source_blob_failed(session, doc.id)
            session.commit()
            return doc.id, SOURCE_BLOB_ERROR
        return doc.id, None


def mark_staged_document_failed(
    *,
    session: Session,
    document_id: uuid.UUID | None,
    processing_error: str,
) -> None:
    if document_id is None:
        return
    # A per-document failure must stay a per-document failure. Writing the
    # error state onto an inherited Main row raises inside a branch and takes
    # the whole batch down with it.
    doc = writable_document(session, document_id)
    if doc is None:
        return
    doc.processing_status = "failed"
    doc.processing_error = scrub_pg_unsafe(processing_error)
    doc.chunk_count = 0
    session.add(doc)


def document_metadata(
    *,
    existing: dict | None,
    partitioned: PartitionResult | None,
    source_metadata: dict | None = None,
) -> dict:
    metadata = dict(existing or {})
    if source_metadata:
        metadata.update(source_metadata)
    if partitioned is not None:
        metadata["structure"] = partitioned.metadata_json.get("structure_summary", {})
    return metadata


def snapshot_document_best_effort(
    *,
    session: Session,
    document_id: uuid.UUID,
) -> None:
    try:
        from backend.modules.versions import snapshot_document

        with session.begin_nested():
            snapshot_document(session, document_id, label="processed")
    except Exception:  # noqa: BLE001
        logger.exception("failed to record asset_version snapshot for document=%s", document_id)


def replace_document_structure(
    *,
    session: Session,
    document: Document,
    chunks: list[Chunk],
    elements: list[Element],
    chunk_ids: list[uuid.UUID],
) -> None:
    document_tenant_id = document_parent_tenant_id(session, document)
    session.exec(delete(DocumentChunk).where(col(DocumentChunk.document_id) == document.id))
    session.exec(delete(DocumentElement).where(col(DocumentElement.document_id) == document.id))
    for element in elements:
        session.add(
            DocumentElement(
                document_id=document.id,
                element_index=element.index,
                element_id=element.element_id,
                element_type=element.element_type,
                text=element.text,
                text_as_html=element.text_as_html,
                parent_element_id=element.parent_element_id,
                section_path=element.section_path,
                page_number=element.page_number,
                metadata_json=element.metadata_json,
                tenant_id=document_tenant_id,
            )
        )
    for i, chunk in enumerate(chunks):
        session.add(
            DocumentChunk(
                id=chunk_ids[i],
                document_id=document.id,
                chunk_index=chunk.index,
                content=chunk.text,
                token_count=chunk.token_count,
                metadata_json=chunk.metadata_json,
                tenant_id=document_tenant_id,
            )
        )
