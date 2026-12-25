"""Append-only history of tenant OIDC config mutations.

Every ``upsert_config`` / ``patch_config`` / ``delete_config`` writes a
revision row capturing the *pre-mutation* snapshot of the config, plus
a row capturing the rollback when one fires. The rollback endpoint
restores any previous snapshot in one call.

Plaintext secrets never enter this table. The snapshot stores
``client_secret_encrypted`` (Fernet ciphertext) so a rollback restores
the previous secret without re-prompting; the Read schema masks the
ciphertext to ``has_client_secret`` before any API response.

The first row written for a tenant captures the empty pre-state with
``verb='upsert'`` and ``snapshot=None`` — that lets the rollback
endpoint "rollback to nothing" cleanly.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow

RevisionVerb = Literal["upsert", "patch", "delete", "rollback"]


class TenantOidcConfigRevision(UUIDMixin, SQLModel, table=True):
    __tablename__ = "tenant_oidc_config_revisions"

    tenant_id: uuid.UUID = Field(
        foreign_key="tenants.id",
        sa_column_kwargs={"nullable": False},
        index=True,
    )
    config_id: uuid.UUID = Field(sa_column_kwargs={"nullable": False})
    # Stored as a plain string with a CHECK constraint enforcing the
    # ``RevisionVerb`` vocabulary (see migration 0144). SQLModel can't
    # infer a column type from a Literal alias, so the column type is
    # ``str`` and the alias is for callers / type narrowing.
    verb: str = Field(max_length=32, sa_column_kwargs={"nullable": False})
    # ``None`` snapshot represents the empty pre-state for the very
    # first revision row (or a delete's pre-state when the operator
    # had no config). The rollback endpoint treats it as "wipe".
    snapshot: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    actor_id: Optional[uuid.UUID] = Field(default=None)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )


class TenantOidcConfigRevisionRead(SQLModel):
    """API-safe revision shape. Masks the ciphertext to a boolean and
    elides every secret-bearing field — operators see WHEN a mutation
    happened and which fields changed without leaking secrets."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    config_id: uuid.UUID
    verb: RevisionVerb
    actor_id: Optional[uuid.UUID]
    created_at: datetime
    # The fields below come from the snapshot JSONB but with
    # ``client_secret_encrypted`` projected out.
    provider_url: Optional[str] = None
    client_id: Optional[str] = None
    has_client_secret: bool = False
    scopes: Optional[str] = None
    provider_name: Optional[str] = None
    enabled: Optional[bool] = None
    allowed_email_domains: Optional[str] = None
    auto_create_users: Optional[bool] = None
    require_invitation: Optional[bool] = None
    require_verified_domain: Optional[bool] = None


__all__ = [
    "RevisionVerb",
    "TenantOidcConfigRevision",
    "TenantOidcConfigRevisionRead",
]
