"""Per-tenant encrypted-at-rest secrets store.

A tenant may need to store sensitive values that aren't covered by
the existing typed connector / webhook / Slack tables — examples
include OIDC client secrets for tenant-specific IdPs, SMTP creds
for outgoing tenant email, custom-domain TLS keys eventually, and
arbitrary integration tokens. Rather than adding a column per use
case, this is a tenant-scoped key/value store with **encrypted-at
rest values**.

**Encryption model**: values are wrapped via the existing
``encrypt_credentials`` helper (Fernet AES-128-CBC + HMAC-SHA256,
key derived from ``settings.secret_key``). The DB never sees
plaintext at rest. Same pattern as webhook secrets and
connector creds — a single rotation of ``LODGE_SECRET_KEY``
unwinds every encrypted store. The cipher can be swapped
for an envelope-encryption KMS backend without changing this
model: :class:`backend.modules.object_storage.cipher.Cipher` already
defines the protocol the swap would target.

**API contract**: admins SET secrets (write-only at the HTTP
boundary; the response never echoes plaintext). Applications GET
secrets via :func:`backend.modules.tenants.secrets.get_secret`,
which decrypts at use-time. There is intentionally no admin-facing
"reveal" endpoint — to rotate a leaked credential, the admin sets
a new value, and the old one is gone.

**On-delete**: ``ON DELETE CASCADE`` on ``tenant_id`` so deleting
a tenant sweeps its secrets along with everything else. Hand-rolled
SET NULL would leave orphaned-tenant secrets which is exactly the
wrong durability story for credential material.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class TenantSecret(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One encrypted secret value scoped to a tenant.

    The (tenant_id, key) pair is unique so callers can address
    secrets by stable name (``"smtp.password"``, ``"oidc.client_secret"``,
    etc.) without juggling row IDs.
    """

    __tablename__ = "tenant_secrets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "key", name="uq_tenant_secrets_tenant_key"),
        Index("ix_tenant_secrets_tenant_id", "tenant_id"),
    )

    tenant_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )

    # Stable caller-supplied identifier. Validated at the service
    # layer against a regex so it's safe in URL path segments + log
    # lines (no slashes, no control chars). VARCHAR(128) — long
    # enough for dotted namespaces like ``oidc.tenant_a.client_secret``
    # without inviting a slug-as-blob anti-pattern.
    key: str = Field(max_length=128, sa_column_kwargs={"nullable": False})

    # Fernet ciphertext. Real values are typically 100-1000 bytes
    # encrypted; cap at 8KB so a misuse (someone trying to store a
    # whole TLS private key file) hits a hard wall instead of
    # silently growing the row. TLS keys belong in object storage.
    ciphertext: str = Field(max_length=8192, sa_column_kwargs={"nullable": False})

    # Tracks who SET the current value. SET NULL on user delete so
    # the secret survives a creator's removal, but we lose the
    # attribution — that's the right tradeoff (credential material
    # outlives staff transitions, attribution is best-effort).
    created_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = ["TenantSecret"]
