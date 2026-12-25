"""Admin observability/traces readout endpoint.

``GET /api/admin/observability/traces`` returns a JSON summary of
the current OTel configuration plus the operator-configured
external trace viewer URL (Jaeger UI / Grafana Tempo / Honeycomb
/ Lightstep / etc.). The app itself never renders span detail —
that's what the external backend is for — but the admin UI needs
a single place to see "is tracing on, where does it go, and where
do I click to see a trace?"

Admin-only because the payload exposes the OTLP endpoint the
collector is receiving at. That's a network-topology detail that
isn't a secret per se, but leaking it to unauthenticated callers
gives attackers free reconnaissance on the observability pipeline
(collector endpoint, service name + version, resource attributes
which often encode cluster / region identifiers).

No span rendering happens here: the "Distributed trace UI"
scope explicitly treats Jaeger / Tempo / etc. as external
renderers. Building a mini-viewer inside this app would duplicate
years of work those backends have already done. Instead the admin
page links out.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.config import settings
from backend.core.auth.base import AuthUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/observability", tags=["admin", "observability"])


class TracesStatusResponse(BaseModel):
    """One-shot snapshot of the tracing pipeline."""

    otel_enabled: bool
    # When ``otel_enabled=False`` the remaining fields are still
    # returned (with the configured values) so the admin UI can
    # show "currently disabled, will ship to X when turned on"
    # — easier to troubleshoot than having the UI re-fetch after
    # the operator flips the flag.
    otel_endpoint: str
    service_name: str
    sample_ratio: float
    capture_sql_statement: bool
    resource_attributes: str
    # External trace viewer URL. Empty string → not configured;
    # the admin UI renders a link only when non-empty.
    trace_viewer_url: str
    # Derived flag: ``otel_endpoint`` is non-empty AND
    # ``otel_enabled`` is True. Convenience so the frontend
    # doesn't re-derive the "is my collector actually going to
    # receive traces" question from the raw fields.
    actively_shipping: bool


def _build_status() -> TracesStatusResponse:
    """Pure read of the current settings snapshot. No DB, no
    network — the tracer state is entirely determined by env
    vars the operator set at process start."""
    return TracesStatusResponse(
        otel_enabled=settings.otel_enabled,
        otel_endpoint=settings.otel_endpoint,
        service_name=settings.otel_service_name,
        sample_ratio=settings.otel_sample_ratio,
        capture_sql_statement=settings.otel_capture_sql_statement,
        resource_attributes=settings.otel_resource_attributes,
        trace_viewer_url=settings.otel_trace_viewer_url,
        actively_shipping=bool(settings.otel_enabled and settings.otel_endpoint.strip()),
    )


@router.get("/traces", response_model=TracesStatusResponse)
def get_traces_status(
    _admin: AuthUser = Depends(require_system_admin),
) -> TracesStatusResponse:
    """Return the current OTel + trace-viewer configuration."""
    return _build_status()


__all__ = ["TracesStatusResponse", "_build_status", "router"]
