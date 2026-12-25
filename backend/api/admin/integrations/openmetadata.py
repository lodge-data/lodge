"""Admin endpoints for OpenMetadata catalog push.

Mirrors the DataHub admin shape:

  GET  /admin/openmetadata/preview/{publication_id}
       Returns the Container JSON Lodge WOULD push, without
       dispatching. Lets operators verify FQN + extension
       shape before flipping the flag.

  POST /admin/openmetadata/push/{publication_id}
       Force-push one publication's Container body to the
       configured OpenMetadata API.

Both routes admin-only. Pusher is fail-open at the service
layer — transport / collector failure logs WARNING + returns a
``success=False`` body, never raises 5xx.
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
    OpenMetadataInvalidServiceNameError,
    build_container_body,
    container_fqn,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/openmetadata", tags=["admin", "interop"])


class OpenMetadataPreviewResponse(BaseModel):
    """SECURITY: ``openmetadata_jwt`` is DELIBERATELY excluded
    from this model. The JWT must never round-trip through the
    browser. Any response field that exposes the JWT is a
    regression; this model is locked to the fields below."""

    fqn: str
    body: dict
    enabled: bool
    url: str
    service_name: str


class OpenMetadataPushResponse(BaseModel):
    success: bool
    fqn: str


def _load_publication(
    session: Session,
    publication_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> PublishedDataset:
    """Fetch + tenant-scope check. Anti-enumeration 404 on miss
    OR cross-tenant — same opacity convention as the rest of
    the admin surface."""
    row = session.get(PublishedDataset, publication_id)
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="publication not found")
    return row


def _resolve_owner_email(session: Session, publication: PublishedDataset) -> str | None:
    user = session.scalar(select(User).where(User.id == publication.published_by))
    if user is None:
        return None
    return user.email


@router.get(
    "/preview/{publication_id}",
    response_model=OpenMetadataPreviewResponse,
)
def preview_push(
    publication_id: uuid.UUID,
    _user: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
) -> OpenMetadataPreviewResponse:
    """Build + return the Container JSON without dispatching."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        pub = _load_publication(session, publication_id, tenant_id)
        owner_email = _resolve_owner_email(session, pub)
        try:
            fqn = container_fqn(
                service_name=settings.openmetadata_service_name,
                publication_id=str(pub.id),
            )
        except OpenMetadataInvalidServiceNameError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        body = build_container_body(
            publication=pub,
            citation_metadata=pub.citation_metadata,
            service_name=settings.openmetadata_service_name,
            owner_email=owner_email,
            frontend_url=settings.frontend_url or None,
        )
    return OpenMetadataPreviewResponse(
        fqn=fqn,
        body=body,
        enabled=settings.openmetadata_enabled,
        url=settings.openmetadata_url,
        service_name=settings.openmetadata_service_name,
    )


@router.post(
    "/push/{publication_id}",
    response_model=OpenMetadataPushResponse,
)
def push_publication(
    publication_id: uuid.UUID,
    _user: AuthUser = Depends(
        require_tenant_capability("tenant.integration.manage", read_tenant_records=True)
    ),
) -> OpenMetadataPushResponse:
    """Force-push one publication to OpenMetadata. Uses httpx
    for the real network call (lazy-imported, zero-cost when
    the feature is disabled). Transport failures land as
    ``success=False`` with HTTP 200 — a downstream catalog
    outage isn't an Lodge 5xx."""
    from backend.modules.interop.openmetadata import OpenMetadataPusher

    tenant_id = get_tenant_id()
    with get_session() as session:
        pub = _load_publication(session, publication_id, tenant_id)
        owner_email = _resolve_owner_email(session, pub)
        try:
            fqn = container_fqn(
                service_name=settings.openmetadata_service_name,
                publication_id=str(pub.id),
            )
        except OpenMetadataInvalidServiceNameError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        result = OpenMetadataPusher(poster=_HttpxPoster()).push(
            publication=pub, owner_email=owner_email
        )
    return OpenMetadataPushResponse(success=result.success, fqn=fqn)


class _HttpxPoster:
    """Real HTTP poster using httpx for OpenMetadata.

    Conforms to the ``HttpPoster`` Protocol shape from the
    openmetadata module — same ``.post()`` method name for
    cross-adapter consistency — but issues a REAL ``PUT``
    under the hood. OpenMetadata's Dropwizard backend rejects
    POST-with-X-HTTP-Method-Override (that's a Rails idiom),
    and POST against ``/v1/containers`` creates-only + 409s on
    every retry. PUT is the canonical upsert verb here."""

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
                response = client.put(url, json=json_body, headers=headers)
            return (response.status_code, None)
        except httpx.RequestError as exc:
            return (None, type(exc).__name__)


__all__ = ["router"]
