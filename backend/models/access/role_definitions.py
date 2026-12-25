"""A named, capability-composed role a tenant can grant.

This table replaced the ``role`` string columns on ``project_members``,
``project_group_members``, ``asset_permissions``, and ``access_requests``. Those
columns each carried a CHECK restricting them to ``viewer|editor|admin``, which
is precisely what made per-engagement roles impossible.

Two things about the shape are load-bearing:

``project_id`` is the whole per-engagement mechanism. NULL means the role is
available across the tenant; set means the role exists only inside that project,
so one customer engagement can define ``Case Reviewer`` without every other
project inheriting it. Grant helpers assert ``role.project_id in (None,
project_id)`` so an engagement role can never be assigned elsewhere.

``capabilities`` is empty for built-in roles, and the CHECK enforces that. The
built-in sets live in :mod:`backend.core.authz.builtin_roles` and are computed
from each capability's grade, so adding a capability reaches every tenant's
``editor`` with no data migration — and never widens a role a customer wrote by
hand. Storing the built-in sets here would mean a migration per capability,
forever.

``public_label`` and ``grants_project_read`` are derived from the capability set
and stored anyway. They are the only two derived columns, they are recomputed by
the role service on every write, and a drift contract pins them. ``public_label``
keeps the product's two-role vocabulary ("member"/"admin") answerable in the same
query that lists projects; ``grants_project_read`` keeps project listing from
resolving capability sets per project in Python, which would be an N+1.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

ROLE_SCOPES: tuple[str, ...] = ("project", "tenant")


class RoleDefinition(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One grantable role and the capabilities it carries."""

    __tablename__ = "role_definitions"
    __table_args__ = (
        # A tenant may define one role per key, and a project may shadow
        # nothing — (tenant, project, key) is the identity. NULLS NOT DISTINCT
        # so the tenant-wide rows (project_id IS NULL) collide with each other
        # on key as intended; without it Postgres treats every NULL project as
        # distinct and a tenant could hold two roles keyed "admin".
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "key",
            name="uq_role_definition_tenant_project_key",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_role_definition_tenant_project", "tenant_id", "project_id"),
        # Dedicated single-column index for the CASCADE FK: deleting a project
        # must not scan this table, and the composite above leads with tenant_id
        # so it cannot serve a project_id lookup.
        Index("ix_role_definitions_project_id", "project_id"),
        Index("ix_role_definition_key", "key"),
        # Recipient queries ("who on this project may approve an operation?")
        # probe with `capabilities @> '["operation.run.approve"]'`. jsonb_path_ops
        # is half the size of the default and supports exactly the containment
        # operator those queries use.
        Index(
            "ix_role_definition_capabilities",
            "capabilities",
            postgresql_using="gin",
            postgresql_ops={"capabilities": "jsonb_path_ops"},
        ),
        CheckConstraint(
            f"scope IN ({', '.join(repr(scope) for scope in ROLE_SCOPES)})",
            name="ck_role_definition_scope",
        ),
        # A built-in role resolves its capabilities from code, so storing any
        # here would create a second source of truth that silently wins or
        # loses depending on which reader you ask. A built-in is also always
        # tenant-wide: a project-scoped "admin" would shadow the real one.
        CheckConstraint(
            "NOT builtin OR (project_id IS NULL AND capabilities = '[]'::jsonb)",
            name="ck_role_definition_builtin_is_tenant_wide_and_empty",
        ),
        # Tenant-scoped roles grant administrative authority across the tenant;
        # binding one to a single project would be meaningless.
        CheckConstraint(
            "scope <> 'tenant' OR project_id IS NULL",
            name="ck_role_definition_tenant_scope_has_no_project",
        ),
        CheckConstraint(
            "public_label IN ('member', 'admin')",
            name="ck_role_definition_public_label",
        ),
    )

    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    scope: str = Field(default="project", max_length=16)
    key: str = Field(max_length=64)
    name: str = Field(max_length=128)
    description: Optional[str] = Field(default=None, max_length=512)
    capabilities: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    builtin: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": text("false")},
    )
    public_label: str = Field(
        default="member",
        max_length=16,
        sa_column_kwargs={"nullable": False, "server_default": text("'member'")},
    )
    grants_project_read: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": text("false")},
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        index=True,
    )


class RoleDefinitionRead(SQLModel):
    """Response payload for one role, with its resolved capability set.

    ``capabilities`` here is the *resolved* set — code-composed for built-ins,
    stored for custom roles — so a caller never has to know the difference.
    """

    id: uuid.UUID
    project_id: Optional[uuid.UUID]
    scope: str
    key: str
    name: str
    description: Optional[str]
    capabilities: list[str]
    builtin: bool
    public_label: str
    grants_project_read: bool


__all__ = ["ROLE_SCOPES", "RoleDefinition", "RoleDefinitionRead"]
