"""Create a corpus document and preserve its source-file attribution."""

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, ContextManager

from sqlmodel import Session

from backend.core.ingestion.pipeline import IngestionPipeline
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.documents.documents import Document
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge


async def promote_document(
    *,
    pipeline: IngestionPipeline,
    session_factory: Callable[[], ContextManager[Session]],
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    actor_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    filename: str,
    content_type: str,
    display_name: str,
    data: bytes,
    source_path: str | None = None,
    should_cancel: Callable[[], bool] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    result = await pipeline.process_file(
        filename=source_path or f"file-promotion:{file_id}{Path(filename).suffix.lower()}",
        data=data,
        mime_type=content_type,
        project_id=project_id,
        title=display_name,
        extra_metadata={
            "source": "file_promotion",
            "source_file_id": str(file_id),
            "source_filename": filename,
        },
        should_cancel=should_cancel,
        on_progress=on_progress,
    )
    if (
        result.document_id is None
        or result.status == "failed"
        or (result.status == "skipped" and result.error not in (None, "pending_embedding"))
    ):
        raise ValueError(f"Document ingestion failed: {result.error or 'unknown error'}")
    with session_factory() as session:
        document = session.get(Document, result.document_id)
        if document is None:
            raise ValueError("Promoted document not found")
        record_edge(
            session,
            upstream_kind=AssetKind.FILE,
            upstream_id=file_id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=document.id,
            edge_type="derived_from",
            edge_metadata={"kind": "file_promotion", "source_filename": filename},
            tenant_id=tenant_id,
            created_by=actor_id,
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=actor_id,
                tool_name="file_promotion",
            ),
        )
        session.commit()
        return {
            "target_kind": "document",
            "status": "existing" if result.status == "skipped" and not result.error else "created",
            "assets": [
                {
                    "kind": "document",
                    "id": str(document.id),
                    "name": document.title or display_name,
                    "chunk_count": document.chunk_count,
                    "ingest_status": document.processing_status,
                }
            ],
        }
