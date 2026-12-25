"""Extraction batch runner: one-document dispatch + outcome classification.

Split out of ``runner.py``; see that module for the runner overview.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
    exact_branch_predicate_sql,
)
from backend.core.utils.datetime import to_aware_utc
from backend.models.assets.graph_executions import AssetGraphExecutionStatus
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_DOCUMENT_FAILED,
    BATCH_DOCUMENT_SKIPPED,
    BATCH_DOCUMENT_SUCCEEDED,
)
from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.runtime.runner import MaterializationRunResult, RunStatus
from backend.modules.ontology.extraction_batch.runner_config import (
    DispatchFn,
    SessionFactory,
    _BatchRunConfig,
    _DocOutcome,
    _looks_like_rate_limit,
)

logger = logging.getLogger(__name__)


def _is_fresh_succeeded(
    session: Session,
    *,
    document_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> bool:
    """True when the document already has a succeeded ``entities`` execution that
    finished at or after the document's ``updated_at`` (so re-extracting would be
    a wasted, convergent no-op). Used to skip fresh docs for ``stale`` /
    ``never_run`` scopes on a resume, where a document may have become fresh
    between scope resolution and this document's dispatch."""
    doc_tenant = "d.tenant_id = :tenant_id" if tenant_id is not None else "d.tenant_id IS NULL"
    exec_tenant = "e.tenant_id = :tenant_id" if tenant_id is not None else "e.tenant_id IS NULL"
    document_branch = branch_resource_overlay_predicate_sql(
        "d", resource_kind="document", column="project_branch_id"
    )
    execution_branch = exact_branch_predicate_sql("e", column="project_branch_id")
    row = (
        session.execute(
            text(
                f"""
            SELECT d.updated_at AS updated_at,
                   max(e.last_finished_at) FILTER (WHERE e.status = :succeeded) AS latest
            FROM documents d
            LEFT JOIN asset_graph_executions e
              ON e.partition_key = d.id::text
             AND e.asset_key = 'entities'
             AND {exec_tenant}
             AND {execution_branch}
            WHERE d.id = :document_id
              AND d.project_id = :project_id
              AND {doc_tenant}
              AND {document_branch}
            GROUP BY d.id, d.updated_at
            """
            ),
            {
                "document_id": document_id,
                "project_id": project_id,
                "tenant_id": tenant_id,
                "succeeded": AssetGraphExecutionStatus.SUCCEEDED,
                **branch_scope_sql_params(),
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return False
    latest = row["latest"]
    updated_at = row["updated_at"]
    if latest is None or updated_at is None:
        return False
    return to_aware_utc(latest) >= to_aware_utc(updated_at)


def _classify_dispatch_result(
    result: MaterializationRunResult, document_id: uuid.UUID
) -> _DocOutcome:
    """Map a ``dispatch_single_asset`` result to a document outcome.

    The batch scope already requires complete, chunked documents, so dispatch
    consumes the durable chunk rows without rematerializing ``document.chunks``.
    The document succeeded only when the ``entities`` asset itself succeeded.
    Any failing asset's error is scanned for a rate-limit signal."""
    entities = next((r for r in result.per_asset if r.key == "entities"), None)
    if entities is not None and entities.status == RunStatus.SUCCESS:
        return _DocOutcome(document_id=document_id, status=BATCH_DOCUMENT_SUCCEEDED)
    errors = [r.error for r in result.per_asset if r.status != RunStatus.SUCCESS and r.error]
    joined = "; ".join(errors)
    return _DocOutcome(
        document_id=document_id,
        status=BATCH_DOCUMENT_FAILED,
        rate_limited=_looks_like_rate_limit(joined),
        error=(joined[:500] or None),
    )


def _extract_one(
    document_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    config: _BatchRunConfig,
    batch_id: uuid.UUID,
    skip_fresh: bool,
    session_factory: SessionFactory,
    dispatch: DispatchFn,
) -> _DocOutcome:
    """Extract one document by dispatching the ``entities`` asset. Never raises:
    every failure (including a raised rate-limit) becomes a ``failed`` outcome so
    one bad document can never kill the pool."""
    try:
        with session_factory() as session:
            if skip_fresh and _is_fresh_succeeded(
                session,
                document_id=document_id,
                project_id=project_id,
                tenant_id=tenant_id,
            ):
                return _DocOutcome(document_id=document_id, status=BATCH_DOCUMENT_SKIPPED)
            from backend.modules.ontology.document_extraction_admission import (
                contract_ready_document_ids,
            )

            if not contract_ready_document_ids(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                document_ids=[document_id],
            ):
                return _DocOutcome(
                    document_id=document_id,
                    status=BATCH_DOCUMENT_SKIPPED,
                    error="Extraction contract is missing, disabled, or incomplete.",
                )
            # Idempotent: the document was chunked (eligibility requires
            # chunk_count > 0) so its partition key already exists, but register
            # defensively so a dispatch never trips UnknownPartitionKeyError.
            add_partition_key(session, DOCUMENTS_PARTITION_SPEC, str(document_id))
            session.commit()
            result = dispatch(
                session,
                "entities",
                partition_key=str(document_id),
                # Batch extraction is a consumer of the durable ingestion
                # output. Re-running the upstream rematerialization asset here
                # would parse the original blob again and can replace a
                # higher-quality provider extraction (for example Codex PDF
                # text) with the legacy PDF/OCR fallback immediately before
                # entity extraction.
                include_upstream=False,
                metadata={
                    "max_chunk_tokens": config.chunk_size_tokens,
                    "batch_id": str(batch_id),
                    "project_relationships": config.project_relationships,
                },
            )
            return _classify_dispatch_result(result, document_id)
    except Exception as exc:  # noqa: BLE001 -- one bad doc must not kill the batch
        logger.warning("extraction batch %s: document %s failed: %s", batch_id, document_id, exc)
        return _DocOutcome(
            document_id=document_id,
            status=BATCH_DOCUMENT_FAILED,
            rate_limited=_looks_like_rate_limit(str(exc)),
            error=str(exc)[:500],
        )


__all__ = [
    "_is_fresh_succeeded",
    "_classify_dispatch_result",
    "_extract_one",
]
