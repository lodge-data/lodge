"""Carry issuer-verified facts across the runtime database privilege boundary.

Only authentication code that verified the issuer's credential may create an
assertion. PostgreSQL checks its signature, identity, lifetime and one-use nonce
before it replaces the person's grant-rule inputs. Database credentials alone
cannot manufacture claims or reuse an assertion for a different person.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope

MAX_CLAIMS_BYTES = 32_768


def signed_assertion(
    *,
    tenant_id: uuid.UUID | None,
    principal_kind: Literal["user", "guest"],
    principal_id: str,
    issuer: str,
    subject: str,
    claims: dict[str, Any],
) -> tuple[str, str]:
    """Sign the complete verified claim set for one immediate database write."""
    encoded = json.dumps(claims, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode()) > MAX_CLAIMS_BYTES:
        raise ValueError("verified claims are too large to store")
    return sign_auth_assertion(
        "lodge-db:issuer-verified-claims",
        {
            "tenant": str(tenant_id) if tenant_id else None,
            "kind": principal_kind,
            "principal": principal_id,
            "issuer": issuer,
            "subject": subject,
            "claims": claims,
        },
    )


def record_issuer_verified_claims(
    session: Session,
    tenant_id: uuid.UUID | None,
    principal_kind: Literal["user", "guest"],
    principal_id: str,
    *,
    issuer: str,
    subject: str,
    claims: dict[str, Any],
) -> None:
    """Persist claims inside the transaction that verified this exact issuer and subject."""
    payload, signature = signed_assertion(
        tenant_id=tenant_id,
        principal_kind=principal_kind,
        principal_id=principal_id,
        issuer=issuer,
        subject=subject,
        claims=claims,
    )
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal(principal_kind, principal_id)):
        session.execute(
            text("SELECT lodge_record_verified_auth_claims(:payload, :signature)"),
            {"payload": payload, "signature": signature},
        )


__all__ = ["record_issuer_verified_claims"]
