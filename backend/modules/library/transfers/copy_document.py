"""Copy complete document structure and original bytes only with whole-payload admission."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from copy import deepcopy

from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.modules.asset_graph.assets.document_vector_queue import PENDING_EMBEDDING
from backend.modules.assets import AssetKind
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import source_or_404
from backend.modules.library.transfers.blob_stream import copy_blob
from backend.modules.library.transfers.copy_configuration import (
    copy_input_scope,
    copy_name,
    record_copy,
)
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_document_payload_evidence,
)

#: Per child model: its table, its order column and the fields a copy carries.
DOCUMENT_CHILD_FIELDS = (
    (
        DocumentChunk,
        "document_chunks",
        "chunk_index",
        (
            "chunk_index",
            "content",
            "token_count",
            "metadata_json",
        ),
    ),
    (
        DocumentElement,
        "document_elements",
        "element_index",
        (
            "element_index",
            "element_id",
            "element_type",
            "text",
            "text_as_html",
            "parent_element_id",
            "section_path",
            "page_number",
            "metadata_json",
        ),
    ),
)


def _copy_children(
    session: Session, source: Document, target: Document, checkpoint: Callable[[], None]
) -> int:
    chunks = 0
    for model, table, order, fields in DOCUMENT_CHILD_FIELDS:
        # These identifiers come exclusively from the fixed schema above.
        rows = session.execute(
            text(
                f"SELECT {','.join(fields)} FROM {table} WHERE document_id=:id "
                f"ORDER BY {order},id FOR SHARE"
            ),
            {"id": source.id},
            execution_options={"stream_results": True, "yield_per": 200},
        )
        batch = []
        try:
            for row in rows.mappings():
                checkpoint()
                batch.append(
                    model(
                        id=uuid.uuid4(),
                        tenant_id=target.tenant_id,
                        project_branch_id=None,
                        document_id=target.id,
                        **deepcopy(dict(row)),
                    )
                )
                if model is DocumentChunk:
                    chunks += 1
                if len(batch) == 200:
                    session.add_all(batch)
                    session.flush()
                    batch.clear()
            if batch:
                session.add_all(batch)
                session.flush()
        finally:
            rows.close()
    return chunks


def clone_document(
    session: Session,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    user: AuthUser,
    job_id: uuid.UUID,
    checkpoint: Callable[[], None],
) -> tuple[Document, frozenset[uuid.UUID]]:
    source_or_404(session, project_id, user, ItemRef("document", source_id), copy=True)
    # Stabilize original-key and metadata changes while the bounded copy runs.
    source = session.exec(
        select(Document).where(Document.id == source_id).with_for_update(read=True)
    ).one()
    captured = admitted_document_payload_evidence(session, project_id, source.id, "read")
    checkpoint()
    target_id = uuid.uuid4()
    key = None
    if source.original_blob_key is not None:
        key = f"library/copies/{job_id}/{target_id}/original"
        copy_blob(session, source.original_blob_key, key, source.mime_type, checkpoint)
    target = Document(
        id=target_id,
        project_id=project_id,
        tenant_id=source.tenant_id,
        title=copy_name(AssetKind.DOCUMENT, source.title, target_id),
        source_path=source.source_path,
        mime_type=source.mime_type,
        kind=source.kind,
        original_blob_key=key,
        content_hash=source.content_hash,
        extra_metadata=deepcopy(source.extra_metadata),
        processing_status=PENDING_EMBEDDING,
    )
    with copy_input_scope(session, project_id, user, "document", target.id):
        session.add(target)
        session.flush()
        target.chunk_count = _copy_children(session, source, target, checkpoint)
        session.add(target)
        session.flush()
    # A child classification or current grant change during the blob/structure
    # phase invalidates the entire target transaction and compensates its bytes.
    captured |= admitted_document_payload_evidence(session, project_id, source.id, "read")
    record_copy(session, AssetKind.DOCUMENT, source, target, user, job_id)
    if target.chunk_count:
        from backend.modules.asset_graph.assets.document_vector_queue import (
            queue_document_vectors,
        )

        queue_document_vectors(
            session, target.id, source="library_copy", tenant_id=target.tenant_id
        )
    else:
        target.processing_status = "complete"
        session.add(target)
    return target, captured
