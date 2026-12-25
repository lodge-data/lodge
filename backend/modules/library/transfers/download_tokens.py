"""Purpose-bound archive capabilities that retain the initiating viewer."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.auth.base import AuthUser
from backend.modules.object_storage.download_tokens import make_purpose_token, verify_purpose_token
from backend.modules.object_storage.factory import object_signing_secret
from backend.modules.object_storage.read_bindings import binding_ttl, capture_viewer_binding

PREFIX = "l1."
PURPOSE = b"lodge-library-archive-download-v1"


def issue_library_download_url(job_id: uuid.UUID, user: AuthUser, key: str) -> str:
    binding = capture_viewer_binding(user)
    token = make_purpose_token(
        {"key": key, "job_id": str(job_id), "binding": binding},
        prefix=PREFIX,
        purpose=PURPOSE,
        secret=object_signing_secret(),
        expires_in_seconds=binding_ttl(binding, 300),
    )
    return "/api/library-downloads/" + token


def verify_library_download_token(token: str) -> dict[str, Any]:
    return verify_purpose_token(
        token, prefix=PREFIX, purpose=PURPOSE, secret=object_signing_secret()
    )
