"""Response mappers for API key rows."""

from __future__ import annotations

import uuid
from datetime import datetime

from backend.api.api_keys.schemas import ApiKeyRead
from backend.models.access.api_keys import ApiKey
from backend.modules.api_keys import is_expired


def api_key_to_read(row: ApiKey, *, now: datetime) -> ApiKeyRead:
    return ApiKeyRead(
        id=row.id,
        name=row.name,
        user_id=row.user_id,
        service_account_id=row.service_account_id,
        key_prefix=row.key_prefix,
        created_by=row.created_by,
        created_at=row.created_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        rate_limit_per_minute=row.rate_limit_per_minute,
        max_concurrent_requests=row.max_concurrent_requests,
        expires_at=row.expires_at,
        is_expired=is_expired(row.expires_at, now=now),
        scopes=list(row.scopes),
        # Listing has to show the allowlist or an operator cannot tell a
        # confined key from an unrestricted one before handing it out.
        # Stored as strings (JSONB); the response model is typed UUID.
        project_ids=(
            None if row.project_ids is None else [uuid.UUID(str(p)) for p in row.project_ids]
        ),
    )


__all__ = ["api_key_to_read"]
