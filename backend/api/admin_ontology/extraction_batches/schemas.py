"""Request / response models for the extraction-batch job-control API.

``ExtractionBatchRead`` is the single contract the extraction console renders:
raw progress counters plus three derived fields (progress fraction, throughput,
ETA) computed from the batch timestamps so the frontend never re-derives them.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from sqlmodel import Session

from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_STATUS_COMPLETED,
    BATCH_TERMINAL_STATUSES,
    OntologyExtractionBatch,
)

# Guardrails on operator-supplied throughput knobs. A batch worker holds ~2 DB
# sessions (outer runner + inner extractor) plus an in-flight LLM call for the
# whole call, so concurrency is capped well under the worker engine's pool
# budget (see ``backend/workers/runtime.py``) to keep one batch from starving
# connections for the rest of the actors.
_MAX_CONCURRENCY = 12
# A floor as well as a ceiling on the per-doc re-chunk window: a chunk size of 1
# would explode one document into hundreds of thousands of single-token LLM
# calls (a cost denial-of-service), so clamp to a sane structural range.
_MIN_CHUNK_SIZE_TOKENS = 1_000
_MAX_CHUNK_SIZE_TOKENS = 200_000
# Bound the explicit id list a "selected" create (or a scope preview) may carry
# so a single request cannot pin an unbounded payload in memory / the batch row.
_MAX_SELECTED_DOCUMENT_IDS = 5_000
# Upper bound on a live-edited rate-limit stop: enough headroom to effectively
# disable the breaker on a huge corpus without letting the column carry an
# arbitrarily large operator typo.
_MAX_RATE_LIMIT_STOP = 1_000


class ExtractionBatchConfigInput(BaseModel):
    """Optional per-batch overrides of the extraction throughput knobs. Any field
    left None falls back to the corresponding server setting at snapshot time."""

    concurrency: Optional[int] = Field(default=None, ge=1, le=_MAX_CONCURRENCY)
    chunk_size_tokens: Optional[int] = Field(
        default=None, ge=_MIN_CHUNK_SIZE_TOKENS, le=_MAX_CHUNK_SIZE_TOKENS
    )
    rate_limit_stop: Optional[int] = Field(default=None, ge=0)
    project_relationships: Optional[bool] = None


class ExtractionBatchConfigUpdate(BaseModel):
    """PATCH body for live-editing a non-terminal batch's throughput knobs.

    Only the fields present are merged into the batch's config snapshot; the
    runner re-reads the row every wave, so the change takes effect without
    restarting the batch. ``chunk_size_tokens`` / ``project_relationships`` are
    deliberately NOT editable mid-run: in-flight documents already carry their
    chunking metadata, so a mid-run edit would silently split one batch into two
    different extraction plans."""

    concurrency: Optional[int] = Field(default=None, ge=1, le=_MAX_CONCURRENCY)
    rate_limit_stop: Optional[int] = Field(default=None, ge=0, le=_MAX_RATE_LIMIT_STOP)


class ExtractionBatchCreate(BaseModel):
    """POST body for creating a batch."""

    project_id: uuid.UUID
    scope_kind: str
    document_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=_MAX_SELECTED_DOCUMENT_IDS
    )
    config: Optional[ExtractionBatchConfigInput] = None


def build_config_snapshot(
    config: ExtractionBatchConfigInput | None,
    session: "Session | None" = None,
    tenant_id: "uuid.UUID | None" = None,
) -> dict[str, object]:
    """Snapshot the throughput knobs at create time (body overrides, else the
    per-tenant/server settings) so a later settings edit never rewrites an
    in-flight batch.

    When ``session`` is given, the server-default knobs resolve per tenant
    (a tenant's extraction override, else the global default), so one tenant's
    heavy batches don't have to share the deployment default. Without a session
    the global default applies. Every knob is re-clamped here (not only at the
    Pydantic edge) so a setting default that drifts out of range still lands
    inside the safe envelope."""
    from backend.config import settings

    def _default(key: str) -> Any:
        if session is not None:
            from backend.core.settings.tenant_store import resolve_setting

            return resolve_setting(session, key, tenant_id)
        return getattr(settings, key)

    payload = config or ExtractionBatchConfigInput()
    concurrency = payload.concurrency or int(_default("extraction_default_concurrency"))
    chunk = payload.chunk_size_tokens or int(_default("extraction_chunk_size_tokens"))
    rate_stop = (
        payload.rate_limit_stop
        if payload.rate_limit_stop is not None
        else int(_default("extraction_rate_limit_stop"))
    )
    relationships = (
        payload.project_relationships if payload.project_relationships is not None else True
    )
    return {
        "concurrency": max(1, min(_MAX_CONCURRENCY, int(concurrency))),
        "chunk_size_tokens": max(
            _MIN_CHUNK_SIZE_TOKENS, min(_MAX_CHUNK_SIZE_TOKENS, int(chunk))
        ),
        "rate_limit_stop": max(0, int(rate_stop)),
        "project_relationships": bool(relationships),
    }


class ExtractionScopePreview(BaseModel):
    """GET /scope-preview response: the document count a scope resolves to."""

    count: int


class ExtractionBatchRead(BaseModel):
    """The extraction console's batch view: counters + derived progress."""

    id: uuid.UUID
    project_id: uuid.UUID
    status: str
    scope_kind: str
    config: dict[str, object]
    total_documents: int
    succeeded: int
    failed: int
    skipped: int
    processed: int
    rate_limit_hits: int
    last_error: Optional[str]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    heartbeat_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    progress: float
    throughput_per_min: float
    eta_seconds: Optional[int]

    @classmethod
    def from_batch(cls, batch: OntologyExtractionBatch) -> "ExtractionBatchRead":
        # ``processed`` is the count of finished documents. Each finished
        # document has exactly one child row (status in succeeded/failed/skipped)
        # and the batch counters are those child-row counts, so the count equals
        # succeeded + failed + skipped without a second query.
        done = batch.succeeded + batch.failed + batch.skipped
        total = batch.total_documents
        progress = _progress_fraction(done=done, total=total, status=batch.status)
        throughput = _throughput_per_min(batch=batch, done=done)
        eta = _eta_seconds(
            batch=batch, done=done, total=total, throughput_per_min=throughput
        )
        return cls(
            id=batch.id,
            project_id=batch.project_id,
            status=batch.status,
            scope_kind=batch.scope_kind,
            config=dict(batch.config or {}),
            total_documents=total,
            succeeded=batch.succeeded,
            failed=batch.failed,
            skipped=batch.skipped,
            processed=done,
            rate_limit_hits=batch.rate_limit_hits,
            last_error=batch.last_error,
            started_at=batch.started_at,
            completed_at=batch.completed_at,
            heartbeat_at=batch.heartbeat_at,
            created_at=batch.created_at,
            updated_at=batch.updated_at,
            progress=progress,
            throughput_per_min=throughput,
            eta_seconds=eta,
        )


def _progress_fraction(*, done: int, total: int, status: str) -> float:
    if total > 0:
        return max(0.0, min(1.0, done / total))
    # No documents in scope: a completed empty batch is fully done.
    return 1.0 if status == BATCH_STATUS_COMPLETED else 0.0


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _elapsed_seconds(batch: OntologyExtractionBatch) -> float:
    started = _as_utc(batch.started_at)
    if started is None:
        return 0.0
    end = _as_utc(batch.completed_at) or _as_utc(batch.heartbeat_at) or datetime.now(timezone.utc)
    return max(0.0, (end - started).total_seconds())


def _throughput_per_min(*, batch: OntologyExtractionBatch, done: int) -> float:
    elapsed = _elapsed_seconds(batch)
    if elapsed <= 0 or done <= 0:
        return 0.0
    return round(done / (elapsed / 60.0), 3)


def _eta_seconds(
    *,
    batch: OntologyExtractionBatch,
    done: int,
    total: int,
    throughput_per_min: float,
) -> Optional[int]:
    if batch.status in BATCH_TERMINAL_STATUSES:
        return None
    remaining = total - done
    if remaining <= 0 or throughput_per_min <= 0:
        return None
    return int(round(remaining / (throughput_per_min / 60.0)))


__all__ = [
    "ExtractionBatchConfigInput",
    "ExtractionBatchConfigUpdate",
    "ExtractionBatchCreate",
    "ExtractionBatchRead",
    "ExtractionScopePreview",
    "build_config_snapshot",
]
