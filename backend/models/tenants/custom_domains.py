"""Per-tenant custom domain bindings.

Slug-based resolution on the unauth ``/api/branding`` endpoint
(``?slug=acme``) is the baseline. This row supersedes
that with Host-header resolution: when a tenant's login page
lives at ``acme.example.com``, the public branding endpoint
looks up the tenant from ``Host`` (or ``X-Forwarded-Host`` when
behind a reverse proxy) instead of needing the slug in the URL.

**Domain uniqueness is global.** A hostname can only point at
one tenant — enforced by ``UniqueConstraint("domain")`` so two
tenants can't both claim ``support.example.com``.

**Ownership verification is required.** A row starts as ``pending``
and cannot drive Host-header tenant resolution until a DNS TXT
challenge verifies control of the hostname.

**Email links**: at most one verified domain per tenant may carry
``use_for_links``. Password-setup and guest sign-in emails for that
tenant then link to it instead of ``LODGE_FRONTEND_URL``. An admin sets it
once the domain serves TLS, so links never point at a host that is not
reachable yet.

**Cascade on tenant delete**: ON DELETE CASCADE so a tenant
purge sweeps every domain row. There's no operational meaning
in keeping a domain pinned to a no-longer-existent tenant — the
DNS hostname will keep resolving but the lookup returns None,
and the public endpoint maps that to 404.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, UniqueConstraint, text
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class TenantCustomDomain(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One verified hostname binding for a tenant."""

    __tablename__ = "tenant_custom_domains"
    __table_args__ = (
        UniqueConstraint("domain", name="uq_tenant_custom_domains_domain"),
        CheckConstraint(
            "verification_status IN ('pending', 'verified', 'failed')",
            name="ck_tenant_custom_domains_verification_status",
        ),
        Index(
            "uq_tenant_custom_domains_link_domain",
            "tenant_id",
            unique=True,
            postgresql_where=text("use_for_links"),
        ),
    )

    tenant_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    # 253 = RFC-1035 max FQDN length (including the implicit
    # trailing dot). Stored lowercased + trimmed; service-layer
    # validators reject anything that doesn't match the
    # RFC-1123 hostname shape.
    domain: str = Field(max_length=253, sa_column_kwargs={"nullable": False})
    verification_token: str = Field(max_length=128, sa_column_kwargs={"nullable": False})
    verification_status: str = Field(
        default="pending",
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )
    verified_at: datetime | None = Field(default=None)
    last_checked_at: datetime | None = Field(default=None)
    last_error: str | None = Field(default=None, max_length=128)
    use_for_links: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": text("false")},
    )


__all__ = ["TenantCustomDomain"]
