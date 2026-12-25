"""Short-lived download capabilities for organization export archives.

A token names one archive object, its export and organization, and the
administrator it was issued to. Like every signed download link it is a bearer
capability for its five minutes. Redeeming it restores that administrator and
re-checks their live access, so it stops working the moment they lose access,
leave the organization, or the export expires. The email never carries one.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.auth.base import AuthUser
from backend.modules.object_storage.download_tokens import make_purpose_token, verify_purpose_token
from backend.modules.object_storage.factory import object_signing_secret
from backend.modules.object_storage.read_bindings import binding_ttl, capture_viewer_binding

PREFIX = "d1."
PURPOSE = b"lodge-organization-export-download-v1"
#: Long enough to start a download, short enough that a leaked link is stale.
TOKEN_TTL_SECONDS = 300


def issue_data_export_download_url(
    *, export_id: uuid.UUID, tenant_id: uuid.UUID, key: str, user: AuthUser
) -> tuple[str, int]:
    binding = capture_viewer_binding(user)
    ttl = binding_ttl(binding, TOKEN_TTL_SECONDS)
    token = make_purpose_token(
        {
            "key": key,
            "export_id": str(export_id),
            "tenant_id": str(tenant_id),
            "binding": binding,
        },
        prefix=PREFIX,
        purpose=PURPOSE,
        secret=object_signing_secret(),
        expires_in_seconds=ttl,
    )
    return "/api/data-export-downloads/" + token, ttl


def verify_data_export_download_token(token: str) -> dict[str, Any]:
    return verify_purpose_token(
        token, prefix=PREFIX, purpose=PURPOSE, secret=object_signing_secret()
    )


__all__ = [
    "issue_data_export_download_url",
    "verify_data_export_download_token",
]
