"""Compatibility facade for API-key lifecycle helpers."""

from __future__ import annotations

from backend.modules.api_keys.service_idle import revoke_idle_keys
from backend.modules.api_keys.service_lifecycle import (
    issue_api_key,
    list_api_keys,
    revoke_api_key,
    update_api_key_scopes,
)
from backend.modules.api_keys.service_rotation import (
    finalize_expired_rotations,
    rotate_api_key,
)
from backend.modules.api_keys.service_tokens import (
    generate_plaintext,
    hash_key,
    is_expired,
    verify_api_key,
)
from backend.modules.api_keys.service_types import (
    ISSUED_VERB,
    REVOKED_VERB,
    ROTATED_VERB,
    ROTATION_FINALIZED_VERB,
    SCOPES_CHANGED_VERB,
    ApiKeyAlreadyRotatedError,
    ApiKeyNotFoundError,
    IssuedApiKey,
    _key_audit_payload,
)

__all__ = [
    "ISSUED_VERB",
    "REVOKED_VERB",
    "ROTATED_VERB",
    "ROTATION_FINALIZED_VERB",
    "SCOPES_CHANGED_VERB",
    "ApiKeyAlreadyRotatedError",
    "ApiKeyNotFoundError",
    "IssuedApiKey",
    "finalize_expired_rotations",
    "generate_plaintext",
    "hash_key",
    "is_expired",
    "issue_api_key",
    "list_api_keys",
    "revoke_api_key",
    "revoke_idle_keys",
    "rotate_api_key",
    "update_api_key_scopes",
    "verify_api_key",
    "_key_audit_payload",
]
