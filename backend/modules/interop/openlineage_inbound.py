"""Inbound OpenLineage consumption.

Receives OpenLineage RunEvents from external producers (Spark,
dbt, Airflow, Databricks) and persists them to the
``external_lineage_events`` landing table for operator
inspection. Cross-system asset-id mapping (e.g. matching an
inbound ``s3://acme-warehouse/orders`` dataset to an Lodge
``DataTable`` row) is plan-deferred — it needs per-tenant
namespace mapping config that's its own UX surface.

Validation: shallow per-spec required-field check. We do NOT
schema-validate against the full OpenLineage JSON Schema —
that would reject events from emitter versions newer than this
deployment, which is hostile to a producer that's just doing
its job. Instead: assert the minimum required fields, store
the raw event as-is, let operators see what came in.

Idempotency: per the migration, ``(tenant_id, run_id,
event_type)`` is the unique scope. A producer that retries
delivery (Airflow's default behavior on transient receiver
failures) lands as the same row — the second insert hits
``IntegrityError`` which we map to ``DuplicateEventError`` so
the endpoint can return 200 (not 409) on retry. Per
OpenLineage producer expectations, an idempotent retry path
is a 2xx response.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.assets.external_lineage_events import ExternalLineageEvent
from backend.models.base import utcnow
from backend.modules.interop.openlineage import EVENT_TYPES

logger = logging.getLogger(__name__)


# Cap on the raw event payload accepted at the boundary. 1 MB
# is enough for a typical OpenLineage RunEvent (Spark events
# with ~50 input datasets ~150 KB; dbt events ~30 KB). A
# pathological event with thousands of dataset references would
# strain JSONB indexes and is more likely a buggy producer than
# legitimate data — reject at the boundary.
MAX_PAYLOAD_BYTES = 1 * 1024 * 1024


class InvalidEventError(ValueError):
    """Raised when a received event is missing required fields
    or has malformed values. The endpoint maps this to 422."""


class DuplicateEventError(ValueError):
    """Raised when a (tenant, run_id, event_type) collision
    fires on insert. Endpoint maps this to 200 with a no-op
    response — retries are first-class per OpenLineage's
    delivery contract."""


@dataclass(frozen=True)
class IngestResult:
    """Outcome of a single ingest call. ``created`` is False
    when the row was already present (idempotent retry)."""

    event_id: uuid.UUID
    created: bool


def _coerce_event_time(value: Any) -> datetime:
    """Parse the OpenLineage ``eventTime`` field. Spec mandates
    ISO-8601 with timezone designator (``...Z``), but emitter
    libraries vary on whether they include sub-second precision
    + on whether they coerce to UTC. We accept both.

    Returns a tz-aware datetime in UTC. Raises
    :class:`InvalidEventError` for unrecognized shapes.
    """
    if not isinstance(value, str) or not value:
        raise InvalidEventError(
            f"eventTime must be a non-empty ISO-8601 string; got {type(value).__name__}"
        )
    cleaned = value.strip()
    # Python's ``fromisoformat`` accepts ``+00:00`` but rejects
    # ``Z``. Normalize before parse — the spec says Z is the
    # canonical UTC marker.
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise InvalidEventError(f"eventTime is not ISO-8601: {value!r}") from exc
    if parsed.tzinfo is None:
        # Spec requires timezone designator. Reject naive
        # datetimes — silently coercing to UTC would silently
        # accept events from a producer with a config bug.
        raise InvalidEventError(f"eventTime must include timezone designator; got {value!r}")
    return parsed.astimezone(timezone.utc)


def validate_event(event: Any) -> tuple[str, str, datetime, str, str, str]:
    """Validate the minimum-required field set for an inbound
    OpenLineage RunEvent.

    Returns a tuple of ``(run_id, event_type, event_time,
    job_namespace, job_name, producer)`` extracted from the
    payload. Raises :class:`InvalidEventError` on the first
    failure.

    Field length caps mirror the model's column widths so a
    payload with a 10MB ``job.name`` doesn't reach the DB and
    fail with an opaque error.
    """
    if not isinstance(event, dict):
        raise InvalidEventError("event must be a JSON object")

    # eventType — must be one of the spec's four values.
    event_type = event.get("eventType")
    if event_type not in EVENT_TYPES:
        raise InvalidEventError(
            f"eventType must be one of {sorted(EVENT_TYPES)!r}; got {event_type!r}"
        )

    # eventTime — ISO-8601 with timezone.
    event_time = _coerce_event_time(event.get("eventTime"))

    # run.runId — required. Spec says UUID; we accept any
    # non-empty string ≤ 64 chars.
    run = event.get("run")
    if not isinstance(run, dict):
        raise InvalidEventError("event.run must be an object")
    run_id = run.get("runId")
    if not isinstance(run_id, str) or not run_id.strip():
        raise InvalidEventError("event.run.runId must be a non-empty string")
    run_id = run_id.strip()
    if len(run_id) > 64:
        raise InvalidEventError("event.run.runId must be ≤ 64 chars")

    # job.namespace + job.name — required.
    job = event.get("job")
    if not isinstance(job, dict):
        raise InvalidEventError("event.job must be an object")
    job_namespace = job.get("namespace")
    if not isinstance(job_namespace, str) or not job_namespace.strip():
        raise InvalidEventError("event.job.namespace must be a non-empty string")
    job_namespace = job_namespace.strip()
    if len(job_namespace) > 512:
        raise InvalidEventError("event.job.namespace must be ≤ 512 chars")
    job_name = job.get("name")
    if not isinstance(job_name, str) or not job_name.strip():
        raise InvalidEventError("event.job.name must be a non-empty string")
    job_name = job_name.strip()
    if len(job_name) > 512:
        raise InvalidEventError("event.job.name must be ≤ 512 chars")

    # producer — required URL identifying the emitter software.
    producer = event.get("producer")
    if not isinstance(producer, str) or not producer.strip():
        raise InvalidEventError("event.producer must be a non-empty string")
    producer = producer.strip()
    if len(producer) > 512:
        raise InvalidEventError("event.producer must be ≤ 512 chars")

    return (run_id, event_type, event_time, job_namespace, job_name, producer)


def ingest(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    event: Any,
) -> IngestResult:
    """Validate + persist one OpenLineage RunEvent.

    Returns an :class:`IngestResult` with ``created=False`` on
    idempotent retry. Raises :class:`InvalidEventError` on bad
    shape — caller (endpoint) maps to 422.
    """
    if tenant_id is None:
        raise InvalidEventError("tenant context required for OpenLineage ingest")
    run_id, event_type, event_time, job_namespace, job_name, producer = validate_event(event)
    # Defensive: reject events whose serialized form exceeds
    # the cap. This catches CLI / batch / future-importer
    # callers that bypass the endpoint's Content-Length check.
    # NOTE: by the time this fires the dict is already in
    # process memory — the cap reduces DB-write impact,
    # not memory exposure. True memory-DoS protection is the
    # deployment's ASGI body-size limit (uvicorn / nginx).
    encoded = json.dumps(event).encode("utf-8")
    if len(encoded) > MAX_PAYLOAD_BYTES:
        raise InvalidEventError(
            f"event payload {len(encoded)} bytes exceeds {MAX_PAYLOAD_BYTES} limit"
        )

    row = ExternalLineageEvent(
        tenant_id=tenant_id,
        run_id=run_id,
        event_type=event_type,
        event_time=event_time,
        job_namespace=job_namespace,
        job_name=job_name,
        producer=producer,
        raw_event=event,
        created_at=utcnow(),
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        # Idempotent retry path. Look up the existing row so the
        # caller can return its id — clients matching on
        # response shape don't need a special path for retries.
        existing = session.scalar(
            select(ExternalLineageEvent)
            .where(col(ExternalLineageEvent.run_id) == run_id)
            .where(col(ExternalLineageEvent.event_type) == event_type)
            .where(
                col(ExternalLineageEvent.tenant_id).is_(None)
                if tenant_id is None
                else col(ExternalLineageEvent.tenant_id) == tenant_id
            )
        )
        if existing is None:
            # Shouldn't happen — IntegrityError but no row?
            # Surface so the caller can decide instead of
            # masking with a fake success.
            raise DuplicateEventError(
                f"duplicate event for run {run_id!r} type {event_type!r} "
                "but row not found on re-fetch"
            ) from None
        return IngestResult(event_id=existing.id, created=False)
    return IngestResult(event_id=row.id, created=True)


def list_events(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    run_id: Optional[str] = None,
    job_namespace: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[ExternalLineageEvent]:
    """List recent events for the admin viewer. Filters are
    optional; results sort newest-first."""
    if tenant_id is None:
        raise ValueError("tenant context required for OpenLineage event listing")
    capped_limit = max(1, min(limit, 500))
    capped_offset = max(0, offset)
    stmt = select(ExternalLineageEvent)
    stmt = stmt.where(col(ExternalLineageEvent.tenant_id) == tenant_id)
    if run_id is not None:
        stmt = stmt.where(col(ExternalLineageEvent.run_id) == run_id)
    if job_namespace is not None:
        stmt = stmt.where(col(ExternalLineageEvent.job_namespace) == job_namespace)
    stmt = (
        stmt.order_by(col(ExternalLineageEvent.created_at).desc())
        .offset(capped_offset)
        .limit(capped_limit)
    )
    return list(session.scalars(stmt))


__all__ = [
    "MAX_PAYLOAD_BYTES",
    "DuplicateEventError",
    "IngestResult",
    "InvalidEventError",
    "ingest",
    "list_events",
    "validate_event",
]
