"""A tenant-wide role grant to one user or one group.

This is the grant surface that replaces the ``users.is_admin`` boolean as the
source of administrative authority inside a tenant. ``is_admin`` keeps exactly
one meaning after that change: system operator, checked through
``is_system_admin_request``.

The principal is a user or a group, never both — same XOR shape as ``api_keys``.
There is deliberately no service-account column: service-account principals carry
a ``service_accounts.id`` in ``AuthUser.user_id``, a disjoint UUID space from
``users.id``, so a FK to ``users.id`` makes "a service account cannot hold a
tenant role" a schema fact rather than something the resolver has to remember.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class TenantRoleGrant(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One (tenant, principal, role) grant."""

    __tablename__ = "tenant_role_grants"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "user_id",
            "group_id",
            "role_id",
            name="uq_tenant_role_grant_principal_role",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_tenant_role_grant_user", "user_id"),
        Index("ix_tenant_role_grant_group", "group_id"),
        Index("ix_tenant_role_grant_role", "role_id"),
        CheckConstraint(
            "(user_id IS NOT NULL AND group_id IS NULL) OR "
            "(user_id IS NULL AND group_id IS NOT NULL)",
            name="ck_tenant_role_grant_principal_xor",
        ),
    )

    user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    group_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("groups.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    # RESTRICT, not CASCADE: deleting a role definition must not silently
    # delete the grants that depend on it. The role service refuses the delete
    # with a 409 that names how many grants are in the way.
    role_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("role_definitions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    added_by: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        index=True,
    )


class TenantRoleGrantRead(SQLModel):
    """Response payload for one tenant role grant."""

    id: uuid.UUID
    user_id: Optional[uuid.UUID]
    group_id: Optional[uuid.UUID]
    role_id: uuid.UUID
    role_key: str
    role_name: str


__all__ = ["TenantRoleGrant", "TenantRoleGrantRead"]
