"""``document.chunks`` — per-document chunk rematerialize asset.

A per-document partition where the partition key is the Document
UUID (stringified). The compute fn rematerializes one document's
chunks with the current chunk-size config and replaces the chunk
rows in a single transaction.

Two source paths, picked at run time:

1. **From-blob (preferred when available)**: the ingestion path
   persists
   original document bytes in object storage and stamps
   ``Document.original_blob_key``. When the column is set, the
   asset reads those bytes back and feeds them to
   ``partition_document`` exactly as the imperative ingestion
   path does on first ingest — same chunker, same boundaries.
   This is the architectural completion the asset pipeline
   was building toward: a config-change rematerialize is
   byte-faithful to the original ingest, not a reconstruction
   from joined text.

2. **Legacy join+rechunk**: when ``original_blob_key`` is NULL
   (documents ingested before original-bytes persistence shipped, or backends
   that fail blob persistence), the asset falls back to joining
   the existing ``DocumentChunk`` rows with single spaces and
   re-chunking the joined text. Approximation rather than
   reconstruction — the joined text has no format structure
   (``Title`` / ``ListItem`` / ``Table`` elements are flattened),
   so the output is effectively length-chunked using the
   current ``chunk_size_tokens``. Acceptable for legacy rows,
   strictly worse than the from-blob path.

Both paths produce the same DocumentChunk row shape; downstream
(``document.vectors``, ``entities``) consumes them identically.

What this asset does NOT do:

- Auto-fire on document arrival. The imperative ingestion path
  in ``IngestionPipeline.process_file`` does the first-time
  chunker call directly (immediate availability for upload UX);
  this asset is the rematerialize path triggered by the admin
  UI when chunk_size config changes.
- Replace ``IngestionPipeline.process_file``. A "true cutover"
  that removes the imperative chunker introduces a 0–2 minute
  latency between upload and search availability — out of scope
  here, deliberately deferred for explicit signoff.

Compute contract:

- ``context.partition_key`` MUST be set to the document UUID.
  Calling without it raises — the asset has no global "all
  documents" sense.
- The compute reads ``settings`` lazily inside the function so a
  config change is picked up on the next materialization without
  restarting the worker.
- Returns a small metadata dict ``{document_id, chunk_count,
  total_tokens}`` for downstream observability. Not relied on by
  the runner (the runner just propagates upstream values), but
  surfaces in the per-asset run result for the admin UI.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import col, delete

from backend.core.ingestion.unstructured_pipeline import partition_document
from backend.models.documents.documents import (
    Document,
    DocumentChunk,
    DocumentElement,
    document_parent_tenant_id,
)
from backend.modules.asset_graph import (
    DynamicPartitionsSpec,
    asset,
)
from backend.modules.asset_graph.assets.document_chunk_sources import (
    SOURCE_BLOB,
    SOURCE_LEGACY,
    document_text,
    try_read_original_bytes,
)
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.assets.types import AssetKind
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.lineage.materialization_contract import build_materialization_event_payload

logger = logging.getLogger(__name__)

#: Shared partition dimension for per-document assets. The
#: document.vectors and entities assets reuse the same name so they
#: alias the same key set: a sensor that registers a doc id under
#: ``"documents"`` makes that key visible to every per-document
#: asset.
DOCUMENTS_PARTITION_SPEC = DynamicPartitionsSpec(name="documents")


class DocumentChunksError(Exception):
    """Raised when the document.chunks compute fn can't proceed —
    missing partition key, document not found. Distinct from the
    runtime's generic ``Exception`` catch so per-asset handlers
    can decide whether to retry or skip."""


def _zero_chunk_result(
    session: Any,
    document: Document,
    document_id: uuid.UUID,
    source: str,
) -> dict:
    """Stamp a zero-chunk rematerialization on the document and
    return the standard result dict. Shared by the whitespace-only
    branch and the quality-floor-rejection branch so logging and
    materialization metadata stay in one place.

    ``source`` propagates the from-blob vs from-existing-chunks
    decision so the result dict shape stays consistent regardless
    of which branch produced zero chunks. The admin UI's run
    summary indexes by this field, so an early-return without it
    would KeyError on the consumer side."""
    session.execute(delete(DocumentChunk).where(col(DocumentChunk.document_id) == document_id))
    session.execute(delete(DocumentElement).where(col(DocumentElement.document_id) == document_id))
    document.chunk_count = 0
    session.add(document)
    _publish_chunks_materialized(session, document, source=source, chunk_count=0)
    return {
        "document_id": str(document_id),
        "source": source,
        "chunk_count": 0,
        "total_tokens": 0,
    }


def _publish_chunks_materialized(
    session: Any,
    document: Document,
    *,
    source: str,
    chunk_count: int,
) -> None:
    """Emit the per-document chunk-ready event consumed by downstream sensors."""
    publish_and_persist(
        session,
        build_domain_event(
            actor_id=None,
            verb="document.chunks.materialized",
            asset_kind="document",
            asset_id=document.id,
            project_id=document.project_id,
            tenant_id=document.tenant_id,
            payload=build_materialization_event_payload(
                base={
                    "source": source,
                    "chunk_count": chunk_count,
                },
                producer_kind="asset_graph",
                producer_id="document.chunks",
                materialization_role="document_chunks",
                target_asset_kind=AssetKind.DOCUMENT,
                target_asset_id=document.id,
                target_mode="commit_existing",
            ),
        ),
    )


#: Single source of truth for the @asset registration arguments.
#: Used at import time by ``register_document_chunks_asset`` and
#: again by tests that need to re-register after
#: ``_clear_registry()``. Keeping the kwargs in one place means
#: the test fixture can't drift from the production registration
#: (a description tweak in production stays in sync without a
#: parallel test edit).
_ASSET_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": "document.chunks",
    "description": (
        "Per-document chunked text. Reads original bytes from "
        "object storage when persisted and feeds them "
        "through the Unstructured pipeline; falls back to joining "
        "existing chunks for legacy / degraded-backend rows. "
        "Replaces all chunk rows for the document in one "
        "transaction."
    ),
    "group": "ingestion",
    "partitions": DOCUMENTS_PARTITION_SPEC,
}


def materialize_document_chunks(*, context: RunContext) -> dict:
    """Re-chunk one document's text with the current config.

    Convergent rather than strictly idempotent: run 1 may produce
    different chunks than the original ingest (different chunker
    config, different whitespace normalization), but run 2 == run 3
    on chunk content + count. Chunk-row UUIDs change on each run by
    design — the asset is a "rematerialize" not an "append".
    """
    if not context.partition_key:
        # The asset is partition-required: there's no meaningful
        # "all documents at once" compute. Better to fail loudly
        # than to silently pick a default doc.
        raise DocumentChunksError(
            "document.chunks requires a partition_key (document UUID); "
            "got None. Invoke via per-partition dispatch."
        )

    try:
        document_id = uuid.UUID(context.partition_key)
    except (ValueError, AttributeError) as exc:
        raise DocumentChunksError(
            f"document.chunks partition_key {context.partition_key!r} is not a valid UUID."
        ) from exc

    session = context.session
    document = session.get(Document, document_id)
    if document is None:
        raise DocumentChunksError(
            f"Document {document_id} not found — partition key references "
            "a deleted or never-existing row."
        )

    # Consent gate: refuse to rematerialize a document
    # whose subject withdrew consent. The imperative read-path
    # document endpoints already gate on
    # this; the worker-side @asset must inherit the same check or
    # admin-triggered rematerialize would silently re-process
    # withdrawn content. has_any_revoked_consent is by-doc-id only
    # — no user principal needed, so it composes cleanly with the
    # asset's worker context.
    from backend.modules.compliance.consent import has_any_revoked_consent

    if has_any_revoked_consent(session, document_id):
        raise DocumentChunksError(
            f"Document {document_id} rematerialize blocked: subject consent "
            "has been revoked. Restore consent or hard-delete the document "
            "before re-running this asset."
        )

    # Build the chunker input + log label. CR/LF stripped on the
    # label so an operator-poisoned title can't inject synthetic
    # structured-log records (same pattern as the imperative
    # pipeline and the vectors/entities assets).
    raw_label = document.source_path or document.title or f"document-{document_id}"
    chunk_label = raw_label.replace("\n", " ").replace("\r", " ")

    # Source-of-truth path: read the original bytes from object
    # storage when persisted, fall back to join+rechunk
    # on existing chunks for legacy / degraded-backend rows.
    source_bytes = try_read_original_bytes(document)
    if source_bytes is not None:
        # From-blob: feed the real bytes through the same chunker
        # the imperative ingestion path uses. ``mime_type`` from the
        # document row drives Unstructured's format auto-detection
        # so PDFs / docx / markdown produce the same structured
        # element stream as the original ingest.
        source_path = SOURCE_BLOB
        chunker_input = source_bytes
        chunker_mime = document.mime_type or "application/octet-stream"
    else:
        # Legacy join+rechunk. The joined text has no
        # original-format structure to recover, so output is
        # effectively length-chunked using the current
        # ``chunk_size_tokens`` / ``chunk_overlap_tokens``.
        text = document_text(session, document_id)
        if not text.strip():
            # No source text to chunk. Could mean the doc never had
            # chunks (extraction failed) or all chunks were deleted.
            return _zero_chunk_result(session, document, document_id, SOURCE_LEGACY)
        source_path = SOURCE_LEGACY
        chunker_input = text.encode("utf-8")
        chunker_mime = "text/plain"

    partitioned = partition_document(chunker_input, chunker_mime, chunk_label)
    if partitioned is None:
        # Hard partition failure. On the from-blob path this is a
        # real corrupt-bytes / unsupported-format case worth
        # surfacing; on the join-path it's suspicious (str-derived
        # bytes) but treated identically — both surface as
        # FAILED so the runner records the failure and the admin
        # UI shows it.
        raise DocumentChunksError(
            f"partition_document raised on document {document_id} "
            f"({source_path}) — chunker rejected the input."
        )
    if not partitioned.chunks:
        # Below the quality-filter floor (e.g. very short text).
        # Treat as zero-chunk rematerialization, same as the
        # whitespace-only path above.
        return _zero_chunk_result(session, document, document_id, source_path)

    # Replace existing chunks atomically. The runner owns the outer
    # commit (per the runner contract); this function does NOT commit. Any
    # exception here propagates and the runner records FAILED for
    # this asset, leaving the prior chunks intact.
    session.execute(delete(DocumentChunk).where(col(DocumentChunk.document_id) == document_id))
    session.execute(delete(DocumentElement).where(col(DocumentElement.document_id) == document_id))
    total_tokens = 0
    tenant_id = document_parent_tenant_id(session, document)
    try:
        for element in partitioned.elements:
            session.add(
                DocumentElement(
                    document_id=document_id,
                    element_index=element.index,
                    element_id=element.element_id,
                    element_type=element.element_type,
                    text=element.text,
                    text_as_html=element.text_as_html,
                    parent_element_id=element.parent_element_id,
                    section_path=element.section_path,
                    page_number=element.page_number,
                    metadata_json=element.metadata_json,
                    tenant_id=tenant_id,
                )
            )
        for new_chunk in partitioned.chunks:
            session.add(
                DocumentChunk(
                    document_id=document_id,
                    chunk_index=new_chunk.index,
                    content=new_chunk.text,
                    token_count=new_chunk.token_count,
                    metadata_json={
                        **new_chunk.metadata_json,
                        "rematerialize_source": source_path,
                    },
                    tenant_id=tenant_id,
                )
            )
            total_tokens += new_chunk.token_count
        session.flush()
    except IntegrityError as exc:
        # str(IntegrityError) embeds the offending row's VALUES,
        # which would surface raw chunk text in the runner's
        # AssetRunResult.error field (capped at 500 chars). The
        # error field is exposed in the admin UI / audit log /
        # exported run summaries — channels with broader read
        # access than the document itself. Strip the ORM detail
        # from the asset-level error; full traceback still goes to
        # the structured log via exc_info=True.
        logger.warning(
            "document.chunks IntegrityError on insert: document_id=%s",
            document_id,
            exc_info=True,
        )
        raise DocumentChunksError(
            f"IntegrityError on chunk insert for document {document_id} — "
            "see worker logs for the full SQLAlchemy detail."
        ) from exc

    document.chunk_count = len(partitioned.chunks)
    metadata = dict(document.extra_metadata or {})
    metadata["structure"] = partitioned.metadata_json.get("structure_summary", {})
    document.extra_metadata = metadata
    session.add(document)
    _publish_chunks_materialized(
        session,
        document,
        source=source_path,
        chunk_count=len(partitioned.chunks),
    )

    logger.info(
        "document.chunks rematerialized: document_id=%s source=%s "
        "chunk_count=%d total_tokens=%d (previous chunk_count was overwritten)",
        document_id,
        source_path,
        len(partitioned.chunks),
        total_tokens,
    )
    return {
        "document_id": str(document_id),
        "source": source_path,
        "chunk_count": len(partitioned.chunks),
        "element_count": len(partitioned.elements),
        "total_tokens": total_tokens,
    }


def register_document_chunks_asset() -> None:
    """Apply the ``@asset`` decorator with the canonical kwargs.
    Called once at module import (below) and re-callable by tests
    that need to recover the registration after
    ``_clear_registry()``. Keeping registration as a function +
    single-source kwargs dict means the test fixture can't drift
    from the production registration."""
    asset(**_ASSET_REGISTRATION_KWARGS)(materialize_document_chunks)


# Production-time registration. Tests that wipe the registry
# call ``register_document_chunks_asset()`` from their fixture.
register_document_chunks_asset()


__all__ = [
    "DOCUMENTS_PARTITION_SPEC",
    "DocumentChunksError",
    "materialize_document_chunks",
    "register_document_chunks_asset",
]
