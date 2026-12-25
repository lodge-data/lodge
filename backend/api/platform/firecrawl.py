"""Admin-facing Firecrawl integration status.

Firecrawl is an optional service dependency for Firecrawl connector nodes. The
connector itself still owns per-node source settings and credentials, but admins
need one canonical place to see whether Lodge's default self-hosted Firecrawl
endpoint is actually reachable before building pipelines around it.
"""

from __future__ import annotations

from typing import Literal

import httpx
from fastapi import APIRouter, Depends
from sqlmodel import SQLModel

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.core.auth.base import AuthUser
from backend.core.connectors.sources.firecrawl import (
    FIRECRAWL_DEFAULT_BASE_URL,
    FIRECRAWL_SAAS_BASE_URL,
)

router = APIRouter(prefix="/firecrawl-config", tags=["firecrawl"])

_PROBE_TIMEOUT_SECONDS = 3.0


class FirecrawlIntegrationStatus(SQLModel):
    local_base_url: str
    local_status: Literal["running", "unreachable"]
    local_message: str | None = None
    cloud_base_url: str
    cloud_credentials_mode: Literal["pipeline_node"]
    cloud_message: str


async def _probe_firecrawl(base_url: str) -> tuple[Literal["running", "unreachable"], str | None]:
    url = base_url.rstrip("/") + "/"
    try:
        async with httpx.AsyncClient(
            timeout=_PROBE_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as client:
            response = await client.get(url)
    except httpx.HTTPError as exc:
        return "unreachable", f"{exc.__class__.__name__}: {exc}"

    if 200 <= response.status_code < 500:
        return "running", None
    return "unreachable", f"Firecrawl returned HTTP {response.status_code}"


@router.get("", response_model=FirecrawlIntegrationStatus)
async def get_firecrawl_config_status(
    admin: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> FirecrawlIntegrationStatus:
    del admin
    status, message = await _probe_firecrawl(FIRECRAWL_DEFAULT_BASE_URL)
    return FirecrawlIntegrationStatus(
        local_base_url=FIRECRAWL_DEFAULT_BASE_URL,
        local_status=status,
        local_message=message,
        cloud_base_url=FIRECRAWL_SAAS_BASE_URL,
        cloud_credentials_mode="pipeline_node",
        cloud_message=(
            "Firecrawl Cloud API keys are stored on Firecrawl connector nodes. "
            "Use the Cloud base URL and API key in that node when the local "
            "self-hosted service is not running."
        ),
    )
