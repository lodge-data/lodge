"""User groups + group memberships + project-to-group grants.

Groups are named collections of users. A project admin can grant a
role to a *group* just like they can grant a role to a user — every
member of the group inherits the grant. Membership changes propagate
to project access automatically; no per-user rewiring per project.

Three tables live here so they can be defined in one place:

``groups``
    ``(id, tenant_id, name, description, created_by, ts)``
    One per named group. ``name`` is unique within a tenant so the
    admin UI can present a flat list.

``group_members``
    ``(group_id, user_id, added_by, ts)`` with
    ``UniqueConstraint(group_id, user_id)`` — one user per group,
    once. ``ON DELETE CASCADE`` on both FKs sweeps membership rows
    when either side goes away.

``project_group_members``
    ``(project_id, group_id, role, added_by, ts)`` with
    ``UniqueConstraint(project_id, group_id)``. Same role ladder as
    ``project_members`` (``viewer`` / ``editor`` / ``admin``); the
    effective role for a user on a project is the max of their
    direct membership and every group grant they inherit.

Project ownership + system-admin still short-circuit to admin; those
are never downgraded by a group grant. See
``backend.modules.permissions.groups`` for the helpers and the
effective-role integration in ``backend.api.deps.effective_role``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, event
from sqlmodel import Field, Index, SQLModel, Text, UniqueConstraint

from backend.models.base import (
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
    stamp_tenant_from_project,
)


class Group(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "groups"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_group_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
    )

    name: str = Field(max_length=128, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    # Stable IdP-side group identifier when the row originates
    # from a SCIM Group push. Nullable for app-internal groups created
    # via the admin UI. Per-tenant uniqueness is enforced by the
    # partial index ``ix_groups_tenant_external_id`` (NULLs allowed
    # via WHERE external_id IS NOT NULL).
    external_id: Optional[str] = Field(default=None, max_length=255)


class GroupMember(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "group_members"
    __table_args__ = (
        UniqueConstraint(
            "group_id",
            "user_id",
            name="uq_group_member_group_user",
        ),
        Index("ix_group_member_group", "group_id"),
        Index("ix_group_member_user", "user_id"),
    )

    group_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    added_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class ProjectGroupMember(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "project_group_members"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "group_id",
            name="uq_project_group_member_project_group",
        ),
        Index("ix_project_group_member_project", "project_id"),
        Index("ix_project_group_member_group", "group_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    group_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    role_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("role_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
    )
    added_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class GroupRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    description: Optional[str]
    external_id: Optional[str] = None
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


event.listen(ProjectGroupMember, "before_insert", stamp_tenant_from_project)
