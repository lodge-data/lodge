"""Extract one document under its configured ontology contract.

Admission precedes source cleanup, model calls, and graph writes. A rerun
replaces the document's prior contributions while shared entities retain other
sources. Registry binding and source provenance use one persisted projection run.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from typing import Any, Awaitable, Callable, Optional, TypeVar

from backend.models.documents.documents import Document
from backend.modules.asset_graph import asset
from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
from backend.modules.asset_graph.assets.document_entity_resolver import (
    validate_llm_base_url,
)
from backend.modules.asset_graph.assets.entities_dispatch import (
    asset_graph_execution_id,
    cancel_checker,
    requested_chunk_tokens,
)
from backend.modules.asset_graph.assets.entity_resolver_chunks import (
    resolver_chunks_for_document,
)
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.ontology.document_entity_projection_runs import (
    document_resume_key,
    fail_document_entity_projection_run,
    finish_document_entity_projection_run,
    hold_document_entity_projection_run,
    record_document_entity_progress,
    start_document_entity_projection_run,
)
from backend.modules.ontology.extraction_review.settings import (
    EXTRACTION_REVIEW_MODE_HOLD,
    EXTRACTION_REVIEW_MODE_OFF,
    project_extraction_review_mode,
)
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_COMPLETED,
    PROJECTION_RUN_STATUS_FAILED,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


class EntitiesError(Exception):
    """Raised when the entities compute fn can't proceed —
    missing partition key, document not found, agent config
    missing. Distinct exception class so per-asset handlers can
    decide retry vs skip semantics."""


class EntitiesCancelled(EntitiesError):
    """Raised when an operator cancels the backing asset execution."""


# Stable thread-local event loop for async clients/pools that bind to
# the loop they are first awaited on.

_loop_local = threading.local()


def _get_loop() -> asyncio.AbstractEventLoop:
    loop = getattr(_loop_local, "loop", None)
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        _loop_local.loop = loop
    return loop


def _run_sync(coro: Awaitable[T]) -> T:
    return _get_loop().run_until_complete(coro)


# Dependency injection hooks. Production lazy-builds real clients from
# the per-project agent and embedder configs.

# Override hook for tests. When set, the asset uses this callable
# in place of ``resolve_single_pass_document`` — same signature, same
# return shape. Production leaves this None and the asset
# constructs real clients in ``_default_resolve``.
_resolve_fn: Optional[Callable[..., Awaitable[dict]]] = None

# Override hook for tests. When set, the asset uses this callable
# as the session factory the resolution tools open sessions with.
# Production defaults to ``backend.workers.ingest._get_session``
# (the same factory the imperative actor uses).
_session_factory_override: Optional[Callable[[], Any]] = None


def _get_session_factory() -> Callable[[], Any]:
    """Return the session factory used by the resolution tools.
    Tests override via ``_session_factory_override``; production
    falls back to the worker's session factory (already configured
    with the right engine + pool settings)."""
    if _session_factory_override is not None:
        return _session_factory_override
    # Lazy import — avoid a top-level dep on backend.workers
    # (which transitively pulls dramatiq + redis, both heavy).
    from backend.workers.ingest import _get_session

    return _get_session


def _validate_llm_base_url(url: Optional[str]) -> None:
    validate_llm_base_url(url, error_cls=EntitiesError)


async def _default_resolve(
    *,
    project_id: uuid.UUID,
    chunks: list[dict],
    session_factory: Callable[[], Any],
    on_progress: Callable[[int, int, int], None] | None = None,
    allowed_entity_types: tuple[str, ...] = (),
    allowed_relationship_types: tuple[str, ...] = (),
    project_relationships: bool = True,
    resume_key: str | None = None,
    should_cancel: Callable[[], bool] | None = None,
    max_chunk_tokens: int | None = None,
    projection_envelope: Any = None,
    extraction_review_mode: str = EXTRACTION_REVIEW_MODE_OFF,
) -> dict:
    """Production resolver: one open-vocab extraction read per document produces
    entities + relationships + denials, with types bound at resolution time.

    ``projection_envelope`` is the asset-level run's write envelope; every graph
    write the extractor makes lands on that one run (one run per document).

    ``max_chunk_tokens`` is the per-batch re-chunk window forwarded from the
    dispatch metadata; None falls back to the ``extraction_chunk_size_tokens``
    setting inside the extractor (the sensor path passes no metadata)."""

    from backend.core.ontology.extraction.single_pass import resolve_single_pass_document

    return await resolve_single_pass_document(
        session_factory=session_factory,
        project_id=project_id,
        chunks=chunks,
        on_progress=on_progress,
        allowed_entity_types=allowed_entity_types,
        allowed_relationship_types=allowed_relationship_types,
        project_relationships=project_relationships,
        resume_key=resume_key,
        should_cancel=should_cancel,
        max_chunk_tokens=max_chunk_tokens,
        projection_envelope=projection_envelope,
        extraction_review_mode=extraction_review_mode,
    )


def _raise_if_cancelled(should_cancel: Callable[[], bool] | None) -> None:
    if should_cancel is not None and should_cancel():
        raise EntitiesCancelled("entities asset execution cancelled by operator")


_ASSET_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": "entities",
    "description": (
        "Per-document entity extraction. Reads current chunks, "
        "runs the single-pass open-vocab extractor (one LLM read → "
        "entities + relationships + denials → type binding → commit), "
        "merges new entities into the project's entity registry. "
        "Convergent merge, not wipe-and-replace."
    ),
    "group": "ingestion",
    "deps": frozenset({"document.chunks"}),
    "partitions": DOCUMENTS_PARTITION_SPEC,
}


def materialize_entities(*, context: RunContext) -> dict:
    """Re-run entity extraction on one document with the current
    LLM config.

    Convergent: re-running on the same document with unchanged
    chunks produces no new entities (the resolver binds extracted
    records against the registry and merges). Re-running after
    a chunk-text change may produce new mentions / new entities;
    pre-existing entities for this doc remain unchanged.
    """
    if not context.partition_key:
        raise EntitiesError(
            "entities requires a partition_key (document UUID); "
            "got None. Invoke via per-partition dispatch."
        )

    try:
        document_id = uuid.UUID(context.partition_key)
    except (ValueError, AttributeError) as exc:
        raise EntitiesError(
            f"entities partition_key {context.partition_key!r} is not a valid UUID."
        ) from exc

    session = context.session
    document = session.get(Document, document_id)
    if document is None:
        raise EntitiesError(
            f"Document {document_id} not found — partition key references "
            "a deleted or never-existing row."
        )
    if document.project_id is None:
        raise EntitiesError(f"Document {document_id} has no project_id — cannot extract entities.")

    # The project is the tenant authority (legacy documents predate tenancy);
    # graph/contribution rows are stamped with this tenant, so cleanup must
    # query with the same one. The cancel checker stays on the DOCUMENT tenant:
    # it reads the asset-graph execution ledger, which follows the legacy
    # source-row convention.
    from backend.models.documents.documents import document_parent_tenant_id

    parent_tenant_id = document_parent_tenant_id(session, document)
    should_cancel = cancel_checker(
        session,
        asset_graph_execution_id(context.metadata),
        document_id=document_id,
        tenant_id=document.tenant_id,
    )
    _raise_if_cancelled(should_cancel)

    from backend.modules.ontology.document_extraction_admission import (
        require_document_extraction_contract,
    )

    contract = require_document_extraction_contract(
        session,
        document,
        metadata=context.metadata,
        error_cls=EntitiesError,
    )

    from backend.core.ontology.provenance.contributions import cleanup_document_entity_contributions

    # Held extraction writes nothing until a reviewer accepts it, and that
    # includes removing the document's previous contribution: acceptance
    # replaces it, rejection leaves it in place.
    review_mode = project_extraction_review_mode(session, document.project_id)
    if review_mode == EXTRACTION_REVIEW_MODE_HOLD:
        cleanup: dict[str, int] = {}
    else:
        cleanup = cleanup_document_entity_contributions(
            session,
            project_id=document.project_id,
            document_id=document_id,
            tenant_id=parent_tenant_id,
        )

    resolver_chunks = resolver_chunks_for_document(session, document)
    safe_title = resolver_chunks.safe_title
    table_backed_source = resolver_chunks.table_backed_source
    raw_chunks = resolver_chunks.raw_chunks
    chunks = resolver_chunks.chunks
    table_like_chunks = resolver_chunks.table_like_chunks
    projection_run, projection_envelope = start_document_entity_projection_run(
        session,
        document=document,
        safe_title=safe_title,
        chunks=chunks,
        cleanup=cleanup,
        trigger_metadata=context.metadata,
        admitted_contract=contract,
    )
    from backend.models.projects.projects import get_project_tenant_id
    from backend.modules.ontology.asset_contracts.service import (
        CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
    )

    # The resolver tools use their own session factory and commit
    # independently, so make cleanup and this operational projection
    # run visible before the extractor reads the registry and writes
    # fresh contribution-level projection runs.
    session.commit()
    _raise_if_cancelled(should_cancel)
    if not chunks:
        # No chunks → nothing to extract from. Don't dispatch the
        # extractor (which would still bill for a "no chunks" prompt
        # round-trip). Return zeros explicitly so the run-result
        # signals "skipped, not failed."
        skip_reason = (
            "document has no prose chunks after table filter"
            if raw_chunks and table_like_chunks
            else "document has no chunks"
        )
        logger.info(
            "entities: %s for document_id=%s, skipping extraction",
            skip_reason,
            document_id,
        )
        finish_document_entity_projection_run(
            session,
            projection_run,
            status=PROJECTION_RUN_STATUS_COMPLETED,
            entity_details={
                "chunks_processed": 0,
                "total_chunks": 0,
                "entities_created": 0,
                "entities_merged": 0,
                "failed_batches": [],
            },
            graph_details={"reason": skip_reason},
            metadata={
                "cleanup": cleanup,
                "table_prose_filter": {
                    "table_backed_source": table_backed_source,
                    "skipped_chunks": len(table_like_chunks),
                },
            },
        )
        result = _result(
            document_id,
            created=0,
            merged=0,
            relationships=0,
            failed_batches=[],
            cleanup=cleanup,
            projection_run_id=projection_run.id,
        )
        session.commit()
        return result

    resolve_fn = _resolve_fn if _resolve_fn is not None else _default_resolve
    session_factory = _get_session_factory()

    def _record_progress(chunks_done: int, total_chunks: int, entity_count: int) -> None:
        _raise_if_cancelled(should_cancel)
        record_document_entity_progress(
            session,
            projection_run,
            chunks_done=chunks_done,
            total_chunks=total_chunks,
            entity_count=entity_count,
        )

    # The contract mode decides whether relationships project as edges. An
    # ``entities_only`` contract still gets the single extraction read but only
    # its entities persist (mirrors the deleted relationship-projection gate).
    project_relationships = (
        contract.mode == CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS
        and context.metadata.get("project_relationships", True) is not False
    )
    max_chunk_tokens = requested_chunk_tokens(context.metadata)
    try:
        totals = _run_sync(
            resolve_fn(
                project_id=document.project_id,
                chunks=chunks,
                session_factory=session_factory,
                on_progress=_record_progress,
                allowed_entity_types=contract.allowed_entity_types,
                allowed_relationship_types=contract.allowed_relationship_types,
                project_relationships=project_relationships,
                resume_key=document_resume_key(
                    project_id=document.project_id,
                    document_id=document.id,
                    chunks=chunks,
                ),
                should_cancel=should_cancel,
                max_chunk_tokens=max_chunk_tokens,
                # One run per document: the extractor writes into THIS run
                # instead of opening (and never completing) a second one.
                projection_envelope=projection_envelope,
                extraction_review_mode=review_mode,
            )
        )
    except EntitiesCancelled as exc:
        fail_document_entity_projection_run(
            session,
            projection_run,
            cleanup=cleanup,
            message=str(exc),
        )
        raise
    except Exception as exc:
        fail_document_entity_projection_run(
            session,
            projection_run,
            cleanup=cleanup,
            message=str(exc),
        )
        raise
    # Relationships now come from the single extraction read (with polarity, so
    # denials are first-class); there is no separate inference pass.
    _raise_if_cancelled(should_cancel)
    if totals.get("held"):
        # The extraction succeeded and waits for a reviewer: the execution
        # succeeds (no retry, no dead letter) and the run reads needs_review.
        hold_document_entity_projection_run(
            session,
            projection_run,
            review_id=str(totals.get("review_id") or ""),
            records=int(totals.get("records_held", 0)),
            relations=int(totals.get("relations_held", 0)),
            metadata={
                "extraction_review_mode": review_mode,
                "table_prose_filter": {
                    "table_backed_source": table_backed_source,
                    "skipped_chunks": len(table_like_chunks),
                },
            },
        )
        session.commit()
        held_result = _result(
            document_id,
            created=0,
            merged=0,
            relationships=0,
            failed_batches=[],
            cleanup=cleanup,
            projection_run_id=projection_run.id,
        )
        held_result["held"] = True
        held_result["review_id"] = totals.get("review_id")
        return held_result

    # Dispatch the learned resolution engine per entity type this document touched
    # so newly extracted entities merge into the canonical graph (relationships
    # collapse for free as endpoints merge). Guarded on an entity_resolution
    # contract being configured for the type; resolution runs in its own session
    # (the extractor already committed the entities, so a fresh session sees them)
    # and is best-effort -- a per-type failure is surfaced on the run, not allowed
    # to lose the extraction.
    from backend.core.ontology.extraction.resolution_dispatch import dispatch_document_resolution

    resolution_summary = dispatch_document_resolution(
        session_factory=session_factory,
        # The project tenant, not the document's (legacy documents predate
        # tenancy with NULL): resolution reads tenanted contracts and entities.
        tenant_id=get_project_tenant_id(session, document.project_id),
        project_id=document.project_id,
        entity_types_touched=totals.get("entity_types_touched", []),
        resolution_contracts=contract.resolution_contracts or {},
        should_cancel=should_cancel,
    )

    failed_batches = totals.get("failed_batches", [])
    # A categorical extraction failure (unparseable/errored LLM output, zero
    # records persisted) is a FAILED materialization, not a zero-entity
    # success: the run records failed, and raising below marks the execution
    # failed so batch runners retry the document and the sensor path
    # dead-letters instead of pretending the document was extracted.
    extraction_failed = bool(failed_batches) and totals.get("created", 0) == 0
    logger.info(
        "entities materialized: document_id=%s created=%d merged=%d "
        "relationships=%d failed_batches=%d resolution_types=%d resolution_merges=%d",
        document_id,
        totals.get("created", 0),
        totals.get("merged", 0),
        totals.get("relationships", 0),
        len(failed_batches),
        len(resolution_summary.dispatched),
        sum(r.auto_merge for r in resolution_summary.dispatched),
    )
    finish_document_entity_projection_run(
        session,
        projection_run,
        status=(
            PROJECTION_RUN_STATUS_FAILED if extraction_failed else PROJECTION_RUN_STATUS_COMPLETED
        ),
        entity_details={
            "chunks_processed": len(chunks),
            "total_chunks": len(chunks),
            "entities_created": totals.get("created", 0),
            "entities_merged": totals.get("merged", 0),
            "failed_batches": failed_batches,
            "table_like_chunks_skipped": len(table_like_chunks),
        },
        graph_details={
            "resolver_relationships_created": totals.get("relationships", 0),
        },
        metadata={
            "cleanup": cleanup,
            "failed_batches": failed_batches,
            "table_prose_filter": {
                "table_backed_source": table_backed_source,
                "skipped_chunks": len(table_like_chunks),
            },
        },
        resolution_summary=resolution_summary,
        funnel=totals.get("funnel"),
    )
    session.commit()
    if extraction_failed:
        raise EntitiesError(
            f"Document {document_id} extraction failed with no output: {failed_batches[0]}"
        )
    return _result(
        document_id,
        created=totals.get("created", 0),
        merged=totals.get("merged", 0),
        relationships=totals.get("relationships", 0),
        failed_batches=failed_batches,
        cleanup=cleanup,
        projection_run_id=projection_run.id,
    )


def _result(
    document_id: uuid.UUID,
    *,
    created: int,
    merged: int,
    relationships: int,
    failed_batches: list,
    cleanup: dict | None = None,
    projection_run_id: uuid.UUID | None = None,
) -> dict:
    """Canonical run-result. Single-source for both the no-chunks
    branch and the happy path so future-added fields land in one
    place."""
    return {
        "document_id": str(document_id),
        "entities_created": created,
        "entities_merged": merged,
        "relationships_created": relationships,
        "failed_batches": failed_batches,
        "cleanup": cleanup or {},
        "projection_run_id": str(projection_run_id) if projection_run_id else None,
    }


def register_entities_asset() -> None:
    """Apply the ``@asset`` decorator with the canonical kwargs.
    Called once at module import; test fixtures call this again
    after ``_clear_registry()``."""
    asset(**_ASSET_REGISTRATION_KWARGS)(materialize_entities)


# Production-time registration. Tests that wipe the registry
# call ``register_entities_asset()`` from their fixture.
register_entities_asset()


__all__ = [
    "EntitiesCancelled",
    "EntitiesError",
    "materialize_entities",
    "register_entities_asset",
]
