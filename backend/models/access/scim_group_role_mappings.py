"""Operator-managed bridge from IdP groups to Lodge roles.

One row per (tenant, idp_group_id). Each mapping declares what
should happen to a SCIM-provisioned user who is a member of the
named IdP group:

- ``grants_admin=True`` flips ``User.is_admin`` to True for the
  mapped user.
- ``lodge_group_id`` (when set) attaches the user to the named Lodge
  Group, whose existing ``ProjectGroupMember`` rows then carry the
  per-project role grants.

Either or both can apply. A mapping with neither set is a no-op
(operator records the IdP group exists but doesn't grant anything
yet — useful for staging).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ScimGroupRoleMapping(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "scim_group_role_mappings"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idp_group_id",
            name="uq_scim_group_role_mappings_tenant_group",
        ),
    )

    # Stable IdP-side identifier (RFC 7643 §4.2 ``id`` field). NEVER
    # use displayName as the join key — IdPs rename groups, ids are
    # forever.
    idp_group_id: str = Field(max_length=255, sa_column_kwargs={"nullable": False})
    idp_group_display: Optional[str] = Field(default=None, max_length=512)
    lodge_group_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="groups.id",
        index=True,
    )
    grants_admin: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": "false"},
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        index=True,
    )


class ScimGroupRoleMappingCreate(SQLModel):
    idp_group_id: str = Field(min_length=1, max_length=255)
    idp_group_display: Optional[str] = Field(default=None, max_length=512)
    lodge_group_id: Optional[uuid.UUID] = None
    grants_admin: bool = False


class ScimGroupRoleMappingUpdate(SQLModel):
    """PATCH body — all fields optional."""

    idp_group_display: Optional[str] = Field(default=None, max_length=512)
    lodge_group_id: Optional[uuid.UUID] = None
    grants_admin: Optional[bool] = None


class ScimGroupRoleMappingRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    idp_group_id: str
    idp_group_display: Optional[str]
    lodge_group_id: Optional[uuid.UUID]
    grants_admin: bool
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


__all__ = [
    "ScimGroupRoleMapping",
    "ScimGroupRoleMappingCreate",
    "ScimGroupRoleMappingRead",
    "ScimGroupRoleMappingUpdate",
]
