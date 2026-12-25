"""Inbound OpenLineage event endpoints.

  POST /api/lineage/openlineage
       Accepts one OpenLineage RunEvent JSON body, validates,
       persists. Auth required (any authenticated principal —
       user OR service-account API key). The producer side is
       typically a Spark/dbt/Airflow job using a service-
       account API key.

  GET  /api/admin/lineage/openlineage
       Admin viewer with filters by run_id + job_namespace.
       Tenant-scoped — operators see their own tenant's
       received events only.

The cross-system asset-id mapping (turning an inbound
``s3://acme/orders`` dataset reference into an Lodge
``DataTable`` row) is plan-deferred: it needs per-tenant
namespace mapping config that's its own UX surface.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.modules.interop.openlineage_inbound import (
    MAX_PAYLOAD_BYTES,
    DuplicateEventError,
    InvalidEventError,
    ingest,
    list_events,
)

logger = logging.getLogger(__name__)


# Two routers — the ingest endpoint sits under /api/lineage/...
# (not admin-prefixed because the producer side typically uses
# a service-account API key). The list endpoint is admin-only.
ingest_router = APIRouter(prefix="/lineage/openlineage", tags=["interop"])
admin_router = APIRouter(
    prefix="/admin/lineage/openlineage",
    tags=["admin", "interop"],
)


class IngestResponse(BaseModel):
    event_id: uuid.UUID
    created: bool = Field(
        description=(
            "True on first insert; False on idempotent retry "
            "(same run_id + event_type already received)."
        ),
    )


class ExternalLineageEventRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    run_id: str
    event_type: str
    event_time: datetime
    job_namespace: str
    job_name: str
    producer: str
    raw_event: dict
    created_at: datetime


@ingest_router.post(
    "",
    response_model=IngestResponse,
    status_code=status.HTTP_200_OK,
)
def ingest_event(
    request: Request,
    event: dict = Body(...),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
    _user: AuthUser = Depends(get_current_user),
) -> IngestResponse:
    """Accept one OpenLineage RunEvent. Validates the minimum
    required fields per spec; stores raw payload for inspection.

    Idempotency: a producer retrying delivery (same run_id +
    event_type) returns 200 with ``created=False``. Per
    OpenLineage's delivery contract, retries are first-class —
    a 4xx here would cause well-behaved producers to escalate
    to dead-letter handling unnecessarily.

    Body size cap. The ``Content-Length`` header check below
    is the cheap pre-parse fast-path: declared > limit returns
    413 immediately without reading the body. The service-
    layer check (``ingest``) is the second line — it runs
    after FastAPI has parsed the dict, so by then the body is
    already in memory. **For real memory-DoS protection,
    operators MUST configure an ASGI body-size limit at the
    deployment layer** (uvicorn ``--limit-max-request-size``,
    nginx ``client_max_body_size``, etc.). Producers using
    chunked transfer encoding or omitting Content-Length can
    bypass this header check; the deployment-layer cap is the
    last word.
    """
    # Cheap pre-parse: reject when the declared size already
    # busts the cap. Does NOT prevent a chunked-transfer
    # producer from streaming arbitrary bytes through —
    # operators set the ASGI cap for that.
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            length = int(content_length)
        except ValueError:
            length = 0
        if length > MAX_PAYLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"payload exceeds {MAX_PAYLOAD_BYTES} bytes",
            )

    with get_session() as session:
        try:
            result = ingest(session, tenant_id=tenant_id, event=event)
        except InvalidEventError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except DuplicateEventError as exc:
            # Pathological case: IntegrityError fired but row
            # not findable. Rare; surface so operators see it
            # in logs rather than silently 200ing.
            logger.warning("openlineage ingest fell into dup-no-row path: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="duplicate event but row not found on re-fetch",
            ) from exc
        session.commit()
        return IngestResponse(event_id=result.event_id, created=result.created)


@admin_router.get("", response_model=list[ExternalLineageEventRead])
def list_received(
    run_id: Optional[str] = Query(default=None, max_length=64),
    job_namespace: Optional[str] = Query(default=None, max_length=512),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
    _user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> list[ExternalLineageEventRead]:
    """List received events for the caller's tenant. Filters
    are optional; results are newest-first."""
    with get_session() as session:
        rows = list_events(
            session,
            tenant_id=tenant_id,
            run_id=run_id,
            job_namespace=job_namespace,
            limit=limit,
            offset=offset,
        )
        # Build the response shape WHILE the session is open.
        # SQLAlchemy expires attributes on session close so an
        # outside-the-block ``_to_read`` would raise
        # DetachedInstanceError on every attribute read.
        return [_to_read(row) for row in rows]


def _to_read(row: Any) -> ExternalLineageEventRead:
    return ExternalLineageEventRead(
        id=row.id,
        tenant_id=row.tenant_id,
        run_id=row.run_id,
        event_type=row.event_type,
        event_time=row.event_time,
        job_namespace=row.job_namespace,
        job_name=row.job_name,
        producer=row.producer,
        raw_event=row.raw_event,
        created_at=row.created_at,
    )


__all__ = ["admin_router", "ingest_router"]
