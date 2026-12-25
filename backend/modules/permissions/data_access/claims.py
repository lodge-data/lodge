"""Record the claims an identity provider asserted at a verified sign-in.

Call this from the sign-in flow that verified the claims, in the sign-in
transaction, so grant rules that read a claim run on every login. A claim the
caller did not verify must never reach here: grant rules trust it as the person.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

MAX_CLAIMS_BYTES = 32_768


def record_verified_claims(
    session: Session,
    tenant_id: uuid.UUID | None,
    principal_kind: str,
    principal_id: str,
    *,
    issuer: str,
    claims: dict[str, Any],
) -> None:
    """Replace the claims this issuer last asserted for the person.

    Database triggers queue the person's grants for recomputation when the claims
    changed. Unchanged claims write nothing.
    """
    encoded = json.dumps(claims, sort_keys=True)
    if len(encoded.encode()) > MAX_CLAIMS_BYTES:
        raise ValueError("verified claims are too large to store")
    session.execute(
        text(
            "DELETE FROM principal_verified_claims WHERE principal_kind = :kind "
            "AND principal_id = :id AND issuer <> :issuer"
        ),
        {"kind": principal_kind, "id": principal_id, "issuer": issuer},
    )
    session.execute(
        text(
            "INSERT INTO principal_verified_claims(tenant_id, principal_kind, principal_id, "
            "issuer, claims) VALUES (:tenant, :kind, :id, :issuer, CAST(:claims AS jsonb)) "
            "ON CONFLICT (principal_kind, principal_id, issuer) DO UPDATE SET "
            "claims = EXCLUDED.claims, verified_at = now() "
            "WHERE principal_verified_claims.claims IS DISTINCT FROM EXCLUDED.claims"
        ),
        {
            "tenant": tenant_id,
            "kind": principal_kind,
            "id": principal_id,
            "issuer": issuer,
            "claims": encoded,
        },
    )
