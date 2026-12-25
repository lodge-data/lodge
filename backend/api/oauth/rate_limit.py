"""Bound open client registration, per client address and deployment-wide."""

from __future__ import annotations

import uuid

from fastapi import Request

from backend.api.client_address import client_address
from backend.modules.api_keys.rate_limit import check_rate_limit

#: Registrations per client address per minute. Registration is open by design
#: (MCP clients register themselves); this bounds table growth from one source.
REGISTRATIONS_PER_MINUTE = 20
#: Registrations per minute across the deployment, so rotating addresses cannot
#: grow the client table without bound either.
DEPLOYMENT_REGISTRATIONS_PER_MINUTE = 300

_NAMESPACE = uuid.UUID("5b0d8f8e-6f1c-4c55-9a43-3c4f2f0e6a11")
_DEPLOYMENT_BUCKET = uuid.uuid5(_NAMESPACE, "oauth-register:deployment")


def admit_registration(request: Request) -> bool:
    """Count one registration; ``False`` when the address or the deployment is over its cap.

    Uses the shared Redis minute-bucket limiter, which admits when Redis is
    unavailable.
    """

    bucket = uuid.uuid5(_NAMESPACE, f"oauth-register:{client_address(request)}")
    if not check_rate_limit(bucket, REGISTRATIONS_PER_MINUTE).admitted:
        return False
    return check_rate_limit(_DEPLOYMENT_BUCKET, DEPLOYMENT_REGISTRATIONS_PER_MINUTE).admitted


__all__ = ["admit_registration"]
