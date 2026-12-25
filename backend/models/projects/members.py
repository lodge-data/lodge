"""Explicit project membership with role.

A row represents one user's access grant to one project.

Project ownership (``Project.owner_id``) is separate: owners have full
admin rights without needing a row here. ``project_members`` covers
everyone else who has been granted access — viewers, editors, and
additional admins.

The grant points at a row in ``role_definitions`` (``role_id``, FK
``ON DELETE RESTRICT``) rather than storing a role name. The three
built-ins reproduce the previous semantics:

- ``viewer``  — read the project's assets, no mutations
- ``editor``  — read + mutate non-governance state (asset bodies,
                notes, tags, materializations)
- ``admin``   — full control including membership management

A built-in's capability set is composed in code from each capability's
grade, never read from the row, so adding a capability reaches every
tenant's ``editor`` with no DDL and never widens a tenant-authored
custom role. A tenant or a single project may define its own role, so
``PROJECT_ROLES`` is the built-in key list, not the set of values this
column can hold — the FK is what constrains it, and there is no CHECK.
Resolve a name to a row through ``modules.permissions.role_lookup``.

``(project_id, user_id)`` is unique per row — one user holds one role
per project. A role change is an ``UPDATE`` on the same row, not an
``INSERT`` of a second row. ``ON DELETE CASCADE`` on both FKs so
deleting a project or user sweeps its membership rows automatically.

``tenant_id`` is always the project's tenant: a ``before_insert`` hook copies it
from the project, and member lookups match on exactly that.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey, event
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import (
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
    stamp_tenant_from_project,
)

# The BUILT-IN role keys. Not a constraint on ``role_id`` -- a tenant may
# define its own role -- but the set every tenant is seeded with, and the
# only keys whose capabilities are composed in code.
PROJECT_ROLES: tuple[str, ...] = ("viewer", "editor", "admin")


class ProjectMember(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One user's membership in one project."""

    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "user_id",
            name="uq_project_member_project_user",
        ),
        Index("ix_project_member_project", "project_id"),
        Index("ix_project_member_user", "user_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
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


event.listen(ProjectMember, "before_insert", stamp_tenant_from_project)
