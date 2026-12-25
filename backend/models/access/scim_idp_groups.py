"""Cached snapshot of every Group an IdP has pushed via SCIM.

The drift report joins this against ``scim_group_role_mappings`` to
compute what's mapped, what's stale, and which users currently differ
from what their IdP membership would imply. Without the cache every
drift query would have to walk the IdP API on demand — Azure AD
tenants commonly expose tens of thousands of groups, and the round
trip is incompatible with an admin-page render time.

A row is upserted on every ``POST /scim/v2/Groups`` and refreshed on
``PATCH``. Deletion via ``DELETE /scim/v2/Groups/{id}`` removes the
row (the matching mapping, if any, is preserved — the operator
chooses whether to clean it up after seeing it in the drift report).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ScimIdpGroup(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "scim_idp_groups"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idp_group_id",
            name="uq_scim_idp_groups_tenant_group",
        ),
    )

    idp_group_id: str = Field(max_length=255, sa_column_kwargs={"nullable": False})
    display_name: Optional[str] = Field(default=None, max_length=512)
    # Lodge user UUIDs resolved from the SCIM members list at push time.
    # The drift evaluator joins these against the current User.is_admin
    # state to surface mismatches.
    member_user_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    last_seen_at: datetime = Field(sa_column_kwargs={"nullable": False})


class ScimIdpGroupRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    idp_group_id: str
    display_name: Optional[str]
    member_user_ids: list[str]
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime


__all__ = [
    "ScimIdpGroup",
    "ScimIdpGroupRead",
]
