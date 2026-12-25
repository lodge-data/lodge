"""Admin endpoints for DataHub catalog push.

Two routes:

  GET  /admin/datahub/preview/{publication_id}
       Returns the MCP JSON Lodge WOULD push for a given
       publication, without dispatching. Lets operators
       verify the URN + customProperties shape before flipping
       the ``LODGE_DATAHUB_ENABLED`` flag.

  POST /admin/datahub/push/{publication_id}
       Force-push one publication's aspects to the configured
       DataHub GMS. Returns ``{"success": bool,
       "aspects_pushed": int}``.

Both routes are admin-only. The pusher is fail-open at the
service layer — a transport / collector failure logs WARNING
+ returns a non-success response, never raises 5xx.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.models.publishing import PublishedDataset
from backend.modules.interop import (
    ASPECT_DATASET_PROPERTIES,
    ASPECT_OWNERSHIP,
    DataHubInvalidEnvError,
    DataHubInvalidPlatformError,
    build_dataset_properties_aspect,
    build_mcp,
    build_ownership_aspect,
    dataset_urn,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/datahub", tags=["admin", "interop"])


class DataHubPreviewResponse(BaseModel):
    """JSON the pusher would dispatch — operator-inspectable.

    SECURITY: ``datahub_token`` is DELIBERATELY excluded from
    this response model. The bearer token must never round-trip
    through the browser. Any response field that exposes the token
    is a regression; this model is locked to the fields below.
    """

    urn: str
    aspects: list[dict]
    enabled: bool
    gms_url: str
    platform: str
    env: str


class DataHubPushResponse(BaseModel):
    success: bool
    aspects_pushed: int
    urn: str


def _load_publication(
    session: Session,
    publication_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> PublishedDataset:
    """Fetch + tenant-scope check. Anti-enumeration 404 on
    miss OR cross-tenant — same opacity convention as the
    rest of the admin surface."""
    row = session.get(PublishedDataset, publication_id)
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="publication not found")
    return row


def _resolve_owner_email(session: Session, publication: PublishedDataset) -> str | None:
    """Look up the publisher's email for the ownership aspect.
    Returns ``None`` if the user record is gone (User CASCADE
    delete or admin scrub via GDPR erasure) — DataHub
    tolerates absent ownership."""
    user = session.scalar(select(User).where(User.id == publication.published_by))
    if user is None:
        return None
    return user.email


@router.get(
    "/preview/{publication_id}",
    response_model=DataHubPreviewResponse,
)
def preview_push(
    publication_id: uuid.UUID,
    _user: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
) -> DataHubPreviewResponse:
    """Build + return the MCP JSON without dispatching."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        pub = _load_publication(session, publication_id, tenant_id)
        owner_email = _resolve_owner_email(session, pub)
        try:
            urn = dataset_urn(
                platform_name=settings.datahub_platform_name,
                env=settings.datahub_env,
                publication_id=str(pub.id),
            )
        except (DataHubInvalidPlatformError, DataHubInvalidEnvError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        aspects: list[dict] = []
        props = build_dataset_properties_aspect(
            publication=pub,
            citation_metadata=pub.citation_metadata,
        )
        aspects.append(
            build_mcp(
                urn=urn,
                aspect_name=ASPECT_DATASET_PROPERTIES,
                aspect_value=props,
            )
        )
        ownership = build_ownership_aspect(publication=pub, owner_email=owner_email)
        if ownership is not None:
            aspects.append(
                build_mcp(
                    urn=urn,
                    aspect_name=ASPECT_OWNERSHIP,
                    aspect_value=ownership,
                )
            )
    return DataHubPreviewResponse(
        urn=urn,
        aspects=aspects,
        enabled=settings.datahub_enabled,
        gms_url=settings.datahub_gms_url,
        platform=settings.datahub_platform_name,
        env=settings.datahub_env,
    )


@router.post(
    "/push/{publication_id}",
    response_model=DataHubPushResponse,
)
def push_publication(
    publication_id: uuid.UUID,
    _user: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
) -> DataHubPushResponse:
    """Force-push one publication's aspects to DataHub. Uses
    httpx for the real network call (lazy-imported so the
    feature is zero-cost when disabled). Result reflects
    success status from the pusher; transport failures land as
    ``success=False`` with a 200 HTTP code (a downstream
    catalog outage isn't an Lodge 5xx)."""
    from backend.modules.interop.datahub import DataHubPusher

    tenant_id = get_tenant_id()
    with get_session() as session:
        pub = _load_publication(session, publication_id, tenant_id)
        owner_email = _resolve_owner_email(session, pub)
        try:
            urn = dataset_urn(
                platform_name=settings.datahub_platform_name,
                env=settings.datahub_env,
                publication_id=str(pub.id),
            )
        except (DataHubInvalidPlatformError, DataHubInvalidEnvError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        # Need a stable copy of the row before the session
        # closes — the pusher only reads attributes, but
        # DetachedInstanceError on attribute access after the
        # session exits is a real risk.
        # Pull the row's data into the pusher synchronously.
        result = DataHubPusher(poster=_HttpxPoster()).push(publication=pub, owner_email=owner_email)

    return DataHubPushResponse(
        success=result.success,
        aspects_pushed=result.aspects_pushed,
        urn=urn,
    )


class _HttpxPoster:
    """Real HTTP poster using httpx. Conforms to the
    ``HttpPoster`` Protocol from datahub module. Production
    impl; tests inject a fake."""

    def post(
        self,
        url: str,
        *,
        json_body: dict,
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[int | None, str | None]:
        import httpx

        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(url, json=json_body, headers=headers)
            return (response.status_code, None)
        except httpx.RequestError as exc:
            # Transport failure (DNS / TCP / TLS / timeout).
            # Per the protocol contract, we MUST NOT raise.
            return (None, type(exc).__name__)


__all__ = ["router"]
