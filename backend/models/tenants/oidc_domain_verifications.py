"""DNS TXT-record proof-of-ownership for OIDC email-domain allowlist.

One row per ``(tenant_id, domain)``. The domain must already appear in
``tenant_oidc_configs.allowed_email_domains`` for the row to mean
anything at sign-in time — the verification API parses that field and
proposes/refreshes rows accordingly.

The challenge token is a fresh random string the operator publishes
under ``_lodge-verify.<domain>`` as a TXT record. The verify endpoint
performs the lookup and flips ``status`` to ``verified`` when the
token matches. The sign-in gate honors a domain only when its row is
``verified`` AND ``tenant_oidc_configs.require_verified_domain`` is
true.

Verification is durable — once a domain is ``verified`` it stays
verified across config patches that don't touch ``allowed_email_domains``.
A patch that REMOVES the domain from the allowlist makes the row
moot (sign-in gate ignores it) but the row is kept until the
operator deletes it explicitly, so re-adding the domain doesn't
require re-verification.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin

DomainVerificationStatus = Literal["pending", "verified", "failed"]


class TenantOidcDomainVerification(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "tenant_oidc_domain_verifications"

    tenant_id: uuid.UUID = Field(
        foreign_key="tenants.id",
        sa_column_kwargs={"nullable": False},
        index=True,
    )
    # Lowercased FQDN — the parser normalizes before insert so the
    # unique constraint catches case-only duplicates.
    domain: str = Field(max_length=255, sa_column_kwargs={"nullable": False})
    challenge_token: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    # Stored as a plain string with a CHECK constraint enforcing the
    # ``DomainVerificationStatus`` vocabulary (see migration 0144).
    # SQLModel can't infer a column type from a Literal alias.
    status: str = Field(
        default="pending",
        sa_column_kwargs={"nullable": False, "server_default": "pending"},
    )
    last_error: Optional[str] = Field(default=None)
    verified_at: Optional[datetime] = Field(default=None)
    last_checked_at: Optional[datetime] = Field(default=None)


class TenantOidcDomainVerificationRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    domain: str
    status: DomainVerificationStatus
    challenge_record_name: str
    challenge_record_value: str
    last_error: Optional[str]
    verified_at: Optional[datetime]
    last_checked_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


__all__ = [
    "DomainVerificationStatus",
    "TenantOidcDomainVerification",
    "TenantOidcDomainVerificationRead",
]
