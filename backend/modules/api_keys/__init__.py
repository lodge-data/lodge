"""API key service — issue, verify, revoke, list.

Plaintext key format: ``exk_<48 lowercase-hex chars>`` — 24
random bytes = 192 bits of entropy, well beyond any practical
brute-force bar. Caller receives the plaintext **once**, at
issuance time. The server stores only the SHA-256 hex digest +
the first 8 chars for display. Losing the plaintext means
re-issuing; the server cannot display it again.
"""

from backend.modules.api_keys.rate_limit import RateLimitCheck, check_rate_limit
from backend.modules.api_keys.service import (
    ISSUED_VERB,
    REVOKED_VERB,
    ROTATED_VERB,
    ROTATION_FINALIZED_VERB,
    SCOPES_CHANGED_VERB,
    ApiKeyAlreadyRotatedError,
    ApiKeyNotFoundError,
    IssuedApiKey,
    finalize_expired_rotations,
    generate_plaintext,
    hash_key,
    is_expired,
    issue_api_key,
    list_api_keys,
    revoke_api_key,
    revoke_idle_keys,
    rotate_api_key,
    update_api_key_scopes,
    verify_api_key,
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
    "RateLimitCheck",
    "check_rate_limit",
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
]
