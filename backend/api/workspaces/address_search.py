"""Project-scoped access to the managed address search provider."""

from __future__ import annotations

import asyncio
import uuid
from functools import lru_cache
from typing import Annotated

import anyio.to_thread
import httpx
from azure.core.exceptions import AzureError
from azure.identity import DefaultAzureCredential
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.modules.api_keys.rate_limit import check_rate_limit
from backend.modules.managed_pipelines.enrichment_providers import (
    AZURE_MAPS_API_URL,
    AZURE_MAPS_API_VERSION,
    AZURE_MAPS_TOKEN_SCOPE,
)

router = APIRouter()
_slots = asyncio.Semaphore(4)


class AddressSearchRequest(BaseModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class AddressResult(BaseModel):
    label: str
    latitude: float
    longitude: float


@lru_cache(maxsize=1)
def _credential() -> DefaultAzureCredential:
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def _search_addresses(query: str) -> list[AddressResult]:
    token = _credential().get_token(AZURE_MAPS_TOKEN_SCOPE).token
    response = httpx.get(
        f"{AZURE_MAPS_API_URL}/geocode",
        params={"api-version": AZURE_MAPS_API_VERSION, "query": query, "top": 5},
        headers={
            "Authorization": f"Bearer {token}",
            "x-ms-client-id": settings.azure_maps_client_id,
        },
        timeout=6,
        follow_redirects=False,
    )
    response.raise_for_status()
    payload = response.json()
    results: list[AddressResult] = []
    for feature in payload["features"][:5]:
        geometry = feature.get("geometry") or {}
        label = ((feature.get("properties") or {}).get("address") or {}).get("formattedAddress")
        coords = geometry.get("coordinates")
        if not isinstance(label, str) or not label.strip() or geometry.get("type") != "Point":
            continue
        if not isinstance(coords, list) or len(coords) < 2:
            continue
        longitude, latitude = coords[:2]
        if (
            type(latitude) in (int, float)
            and type(longitude) in (int, float)
            and -90 <= latitude <= 90
            and -180 <= longitude <= 180
        ):
            result = AddressResult(label=label, latitude=latitude, longitude=longitude)
            if result not in results:
                results.append(result)
    return results


@router.post("/address-search", response_model=list[AddressResult])
async def search_app_addresses(
    project_id: uuid.UUID,
    body: AddressSearchRequest,
    user: AuthUser = Depends(get_current_user),
) -> list[AddressResult]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.read")
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
    if not settings.azure_maps_client_id:
        raise HTTPException(status_code=503, detail="Address search is unavailable.")
    bucket = uuid.uuid5(uuid.NAMESPACE_URL, f"lodge:app-address-search:{project_id}")
    decision = await anyio.to_thread.run_sync(check_rate_limit, bucket, 60)
    if not decision.admitted:
        raise HTTPException(
            status_code=429,
            detail="Too many address searches. Try again shortly.",
            headers={"Retry-After": str(decision.retry_after)},
        )
    if _slots.locked():
        raise HTTPException(status_code=429, detail="Address search is busy. Try again.")
    try:
        async with _slots:
            return await anyio.to_thread.run_sync(_search_addresses, body.query)
    except (AzureError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(
            status_code=502, detail="Address search is temporarily unavailable."
        ) from None
