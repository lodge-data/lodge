"""Shared SCIM route helpers."""

from __future__ import annotations

import hmac
import re
from typing import Any

from fastapi import Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from backend.api.deps import get_session
from backend.config import settings
from backend.core.ops.audit_log import record_event
from backend.enterprise.entitlements import require_scim_entitlement

SCIM_LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
SCIM_ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
SCIM_PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
SCIM_USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"

_SCIM_EQ_FILTER_RE = re.compile(
    r"^\s*(?P<attr>[A-Za-z][A-Za-z0-9_.:-]*)\s+eq\s+(?P<quote>['\"])(?P<value>.*?)"
    r"(?P=quote)\s*$",
    re.IGNORECASE,
)


def _require_scim_token(authorization: str | None = Header(default=None)) -> None:
    """Bearer-token gate. Disabled when no token is configured."""
    require_scim_entitlement()
    if not settings.scim_auth_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SCIM provisioning is not configured.",
        )
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or malformed Authorization header.",
        )
    presented = authorization.split(" ", 1)[1].strip()
    if not hmac.compare_digest(presented, settings.scim_auth_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid SCIM bearer token.",
        )


def _scim_error(status_code: int, detail: str) -> JSONResponse:
    """SCIM error responses follow RFC 7644 section 3.12."""
    return JSONResponse(
        status_code=status_code,
        content={
            "schemas": [SCIM_ERROR_SCHEMA],
            "status": str(status_code),
            "detail": detail,
        },
    )


def _parse_scim_eq_filter(filter_value: str | None, *, attribute: str) -> str | None:
    """Parse the supported SCIM ``attribute eq "value"`` list filter."""
    if not filter_value:
        return None
    match = _SCIM_EQ_FILTER_RE.match(filter_value)
    if match is None or match.group("attr").lower() != attribute.lower():
        raise ValueError(f'Unsupported SCIM filter. Use {attribute} eq "value".')
    value = match.group("value").strip()
    if not value:
        raise ValueError(f"SCIM filter {attribute} value must not be empty.")
    return value


def _scim_base_url(request: Request) -> str:
    """Absolute URL of the SCIM root used in resource metadata."""
    return f"{request.url.scheme}://{request.headers.get('host', '')}/scim/v2"


def _audit(
    *,
    event_type: str,
    target_id: str | None,
    request: Request,
    details: dict[str, Any],
) -> None:
    """Record IdP-driven SCIM mutations as actor_email='scim'."""
    with get_session() as session:
        record_event(
            session=session,
            event_type=event_type,
            actor_email="scim",
            target_type="user",
            target_id=target_id,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details=details,
        )
