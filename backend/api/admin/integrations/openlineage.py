"""Admin endpoint for OpenLineage event preview.

  GET /admin/openlineage/preview?asset_kind=...&asset_id=...

Returns the JSON-LD event that WOULD be POSTed to the configured
collector, without dispatching it. Lets operators verify the
schema + namespace shape before flipping the
``LODGE_OPENLINEAGE_ENABLED`` flag.

The endpoint runs even when emission is disabled — preview is
strictly local.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlmodel import Session

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.assets.registry import model_for
from backend.modules.assets.types import AssetKind
from backend.modules.interop import EVENT_TYPE_COMPLETE, build_run_event

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/openlineage",
    tags=["admin", "interop"],
)


class OpenLineagePreviewResponse(BaseModel):
    """The full RunEvent JSON the emitter would dispatch +
    operator-facing config snapshot. Returning the config inline
    saves a second round-trip when the admin wants to confirm
    "is this the right namespace / endpoint?".

    SECURITY: ``openlineage_api_key`` is DELIBERATELY excluded
    from this response. The bearer token must never round-trip
    through the browser. Any response field that exposes the API
    key is a regression; this model is locked to the four fields
    below.
    """

    event: dict
    enabled: bool
    endpoint: str
    namespace: str
    producer: str


def _verify_asset_owner(
    session: Session,
    *,
    asset_kind: str,
    asset_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """Resolve the asset's tenant_id; raise 404 if the asset
    doesn't exist OR belongs to a different tenant. Same
    anti-enumeration shape as the rest of the admin surface."""
    try:
        kind_enum = AssetKind(asset_kind)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"unknown asset_kind: {asset_kind!r}",
        ) from exc
    model_cls = model_for(kind_enum)
    row = session.get(model_cls, asset_id)
    if row is None:
        raise HTTPException(status_code=404, detail="asset not found")
    row_tenant = getattr(row, "tenant_id", None)
    if row_tenant != tenant_id:
        # Cross-tenant probe surfaces as 404, not 403 — anti-enumeration
        # opacity (same convention as the ontology endpoints).
        raise HTTPException(status_code=404, detail="asset not found")
    return row_tenant


@router.get("/preview", response_model=OpenLineagePreviewResponse)
def preview_event(
    asset_kind: str = Query(),
    asset_id: uuid.UUID = Query(),
    # Admin-controlled but bounded — same shape allowed for OL
    # job names: word chars + a few separators. Caps at 256 so a
    # pathological 1MB query string can't reach the JSON shape.
    job_name: str = Query(
        default="materialize",
        max_length=256,
        pattern=r"^[A-Za-z0-9._\-/:]+$",
    ),
    _user: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
) -> OpenLineagePreviewResponse:
    """Return the OpenLineage RunEvent that emit() would build
    for ``(asset_kind, asset_id)``.

    The runId is randomly generated per preview call (since
    there's no real run); operators inspecting the event for
    schema-compliance only care about shape, not runId
    stability.
    """
    tenant_id = get_tenant_id()
    with get_session() as session:
        owner_tenant = _verify_asset_owner(
            session,
            asset_kind=asset_kind,
            asset_id=asset_id,
            tenant_id=tenant_id,
        )
    event = build_run_event(
        event_type=EVENT_TYPE_COMPLETE,
        run_id=uuid.uuid4(),
        job_name=job_name,
        tenant_id=owner_tenant,
        output_asset_kind=asset_kind,
        output_asset_id=asset_id,
    )
    return OpenLineagePreviewResponse(
        event=event,
        enabled=settings.openlineage_enabled,
        endpoint=settings.openlineage_endpoint,
        namespace=settings.openlineage_namespace,
        producer=settings.openlineage_producer,
    )


__all__ = ["router"]
