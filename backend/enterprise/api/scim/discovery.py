"""SCIM discovery endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from .common import _require_scim_token, _scim_base_url

router = APIRouter()


@router.get(
    "/ServiceProviderConfig",
    dependencies=[Depends(_require_scim_token)],
)
def service_provider_config(request: Request) -> dict[str, Any]:
    """Advertise the SCIM capabilities Lodge actually implements."""
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "documentationUri": "https://github.com/lodge-data/lodge/blob/main/docs/auth/scim.md",
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": 200},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [
            {
                "type": "oauthbearertoken",
                "name": "OAuth Bearer Token",
                "description": "Bearer token in Authorization header.",
                "primary": True,
            }
        ],
        "meta": {
            "location": f"{_scim_base_url(request)}/ServiceProviderConfig",
            "resourceType": "ServiceProviderConfig",
        },
    }
