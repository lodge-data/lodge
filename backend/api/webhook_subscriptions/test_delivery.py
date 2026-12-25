"""Synthetic webhook test delivery route."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.webhooks import (
    HttpPoster,
    HttpxPoster,
    SubscriptionNotFoundError,
    dispatch_test_delivery,
)


def _default_test_poster() -> HttpPoster:
    """FastAPI ``Depends`` factory for the webhook test endpoint's HTTP poster."""
    return HttpxPoster()


class TestDeliveryResponse(BaseModel):
    """Outcome of a one-shot synthetic delivery."""

    status_code: Optional[int]
    error: Optional[str]
    signature: str


router = APIRouter()


@router.post(
    "/{subscription_id}/test",
    response_model=TestDeliveryResponse,
)
def post_test_delivery(
    subscription_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
    poster: HttpPoster = Depends(_default_test_poster),
) -> TestDeliveryResponse | Response:
    """Send a synthetic ``webhook.test`` POST to the subscription's URL."""
    with get_session() as session:
        try:
            outcome = dispatch_test_delivery(
                session,
                subscription_id=subscription_id,
                tenant_id=get_tenant_id(),
                poster=poster,
            )
        except SubscriptionNotFoundError as e:
            raise HTTPException(status_code=404, detail="not found") from e
    body = TestDeliveryResponse(
        status_code=outcome.status_code,
        error=outcome.error,
        signature=outcome.signature,
    )
    if outcome.status_code is None:
        return JSONResponse(
            status_code=502,
            content=body.model_dump(),
        )
    return body
