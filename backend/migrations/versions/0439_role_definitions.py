"""role definitions and tenant role grants

Revision ID: 0439
Revises: 0438
Create Date: 2026-08-13 12:20:00.000000

Introduces the storage for capability-composed roles: ``role_definitions`` (a
named role and the capabilities it carries) and ``tenant_role_grants`` (a
tenant-wide grant to a user or group).

Seeds ``viewer``/``editor``/``admin`` per tenant, and gives every existing
tenant-scoped ``users.is_admin`` account an explicit ``admin`` grant so that
administrative authority becomes a revocable row instead of a boolean.

This revision deliberately does NOT touch ``project_members``,
``project_group_members``, ``asset_permissions``, or ``access_requests``. Moving
those from their ``role`` string to a ``role_id`` FK has to change every reader
and writer of those columns in the same commit (two columns describing one
authorization fact would be two sources of truth), which is a much larger and
separately reviewable change. Until then these tables are storage that the
resolver can read, not yet the authority for project grants.

Built-in rows carry ``capabilities = '[]'``: their sets are computed in code from
each capability's grade, so no future capability needs a data migration. A CHECK
enforces that so the two cannot drift.

Column names and role keys are repeated as literals here rather than imported
from the application, because a migration must keep describing the schema as it
was at this revision even after the application moves on.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0439"
down_revision: Union[str, None] = "0438"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (key, name, description, public_label) for the seeded built-ins. Their
# capability sets are computed in code from each capability's grade, so nothing
# capability-shaped is stored here and no future capability needs a migration.
_BUILTINS: tuple[tuple[str, str, str, str], ...] = (
    ("viewer", "Viewer", "Read the project's data and work products.", "member"),
    (
        "editor",
        "Editor",
        "Read and change the project's data and work products.",
        "member",
    ),
    (
        "admin",
        "Admin",
        "Full control of the project, including who can reach it.",
        "admin",
    ),
)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _create_role_definitions() -> None:
    op.create_table(
        "role_definitions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("scope", sa.String(length=16), nullable=False, server_default="project"),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.String(length=512), nullable=True),
        sa.Column("capabilities", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("builtin", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "public_label",
            sa.String(length=16),
            nullable=False,
            server_default="member",
        ),
        sa.Column(
            "grants_project_read",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("scope IN ('project', 'tenant')", name="ck_role_definition_scope"),
        sa.CheckConstraint(
            "NOT builtin OR (project_id IS NULL AND capabilities = '[]'::jsonb)",
            name="ck_role_definition_builtin_is_tenant_wide_and_empty",
        ),
        sa.CheckConstraint(
            "scope <> 'tenant' OR project_id IS NULL",
            name="ck_role_definition_tenant_scope_has_no_project",
        ),
        sa.CheckConstraint(
            "public_label IN ('member', 'admin')",
            name="ck_role_definition_public_label",
        ),
    )
    op.create_index("ix_role_definitions_tenant_id", "role_definitions", ["tenant_id"])
    op.create_index("ix_role_definitions_created_by", "role_definitions", ["created_by"])
    op.create_index(
        "ix_role_definition_tenant_project",
        "role_definitions",
        ["tenant_id", "project_id"],
    )
    # Dedicated single-column index for the CASCADE FK: the composite above leads
    # with tenant_id, so deleting a project would otherwise scan this table.
    op.create_index("ix_role_definitions_project_id", "role_definitions", ["project_id"])
    op.create_index("ix_role_definition_key", "role_definitions", ["key"])
    op.create_index(
        "ix_role_definition_capabilities",
        "role_definitions",
        ["capabilities"],
        postgresql_using="gin",
        postgresql_ops={"capabilities": "jsonb_path_ops"},
    )
    # NULLS NOT DISTINCT: the tenant-wide rows all carry project_id IS NULL and
    # must still collide on key, otherwise a tenant could hold two "admin" rows.
    op.execute(
        """
        ALTER TABLE role_definitions
        ADD CONSTRAINT uq_role_definition_tenant_project_key
        UNIQUE NULLS NOT DISTINCT (tenant_id, project_id, key)
        """
    )


def _create_tenant_role_grants() -> None:
    op.create_table(
        "tenant_role_grants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "group_id",
            sa.Uuid(),
            sa.ForeignKey("groups.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "role_id",
            sa.Uuid(),
            sa.ForeignKey("role_definitions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("added_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(user_id IS NOT NULL AND group_id IS NULL) OR "
            "(user_id IS NULL AND group_id IS NOT NULL)",
            name="ck_tenant_role_grant_principal_xor",
        ),
    )
    op.create_index("ix_tenant_role_grants_tenant_id", "tenant_role_grants", ["tenant_id"])
    op.create_index("ix_tenant_role_grants_added_by", "tenant_role_grants", ["added_by"])
    op.create_index("ix_tenant_role_grant_user", "tenant_role_grants", ["user_id"])
    op.create_index("ix_tenant_role_grant_group", "tenant_role_grants", ["group_id"])
    op.create_index("ix_tenant_role_grant_role", "tenant_role_grants", ["role_id"])
    op.execute(
        """
        ALTER TABLE tenant_role_grants
        ADD CONSTRAINT uq_tenant_role_grant_principal_role
        UNIQUE NULLS NOT DISTINCT (tenant_id, user_id, group_id, role_id)
        """
    )


def _seed_builtin_roles() -> None:
    """Seed viewer/editor/admin for every tenant that could hold a grant.

    The tenant set is the union of ``tenants``, ``projects``, and all four grant
    tables, plus NULL. Reading only ``tenants`` or only ``projects`` would miss a
    grant row whose tenant has no project (or a legacy NULL-tenant grant), and
    that row would then fail the backfill assertion for no good reason.
    """
    for key, name, description, public_label in _BUILTINS:
        op.execute(
            sa.text(
                """
                INSERT INTO role_definitions (
                    id, tenant_id, project_id, scope, key, name, description,
                    capabilities, builtin, public_label, grants_project_read,
                    created_at, updated_at
                )
                SELECT
                    gen_random_uuid(), t.tenant_id, NULL, 'project', :key, :name,
                    :description, '[]'::jsonb, true, :public_label, true,
                    now(), now()
                FROM (
                    SELECT id AS tenant_id FROM tenants
                    UNION SELECT tenant_id FROM projects
                    UNION SELECT tenant_id FROM project_members
                    UNION SELECT tenant_id FROM project_group_members
                    UNION SELECT tenant_id FROM asset_permissions
                    UNION SELECT tenant_id FROM access_requests
                    UNION SELECT NULL
                ) AS t
                ON CONFLICT ON CONSTRAINT uq_role_definition_tenant_project_key
                DO NOTHING
                """
            ).bindparams(
                key=key,
                name=name,
                description=description,
                public_label=public_label,
            )
        )


def _seed_tenant_admin_grants() -> None:
    """Give today's tenant admins an explicit, revocable grant.

    The project resolver stops honouring a bare ``users.is_admin`` for project
    authority, so without this every existing tenant admin would lose access to
    their own projects the moment the resolver ships. Users with ``is_admin`` and
    a NULL ``tenant_id`` are system operators and deliberately get no row: their
    authority continues to come from ``is_system_admin_request``. Deactivated
    accounts get no row either.

    This is a snapshot, and it forks one authority into two records. Until the
    writers of ``users.is_admin`` also maintain this row, clearing the boolean
    will not revoke the grant. That coupling has to land in the same change that
    makes the resolver read grants, which is why the resolver is not in this
    revision.
    """
    op.execute(
        """
        INSERT INTO tenant_role_grants (
            id, tenant_id, user_id, group_id, role_id, added_by,
            created_at, updated_at
        )
        SELECT
            gen_random_uuid(), u.tenant_id, u.id, NULL, r.id, NULL, now(), now()
        FROM users AS u
        JOIN role_definitions AS r
          ON r.builtin
         AND r.project_id IS NULL
         AND r.key = 'admin'
         AND r.tenant_id IS NOT DISTINCT FROM u.tenant_id
        WHERE u.is_admin AND u.is_active AND u.tenant_id IS NOT NULL
        ON CONFLICT ON CONSTRAINT uq_tenant_role_grant_principal_role DO NOTHING
        """
    )


def upgrade() -> None:
    if not _has_table("role_definitions"):
        _create_role_definitions()
    if not _has_table("tenant_role_grants"):
        _create_tenant_role_grants()

    _seed_builtin_roles()
    _seed_tenant_admin_grants()


def downgrade() -> None:
    """Drop both tables.

    Nothing else references them at this revision, so the downgrade is clean.
    Tenant-wide grants are lost, and any tenant-authored custom role with them:
    an operator who downgrades has to re-issue those, and the boolean
    ``users.is_admin`` still carries the authority those grants were made from.
    """
    if _has_table("tenant_role_grants"):
        op.drop_table("tenant_role_grants")
    if _has_table("role_definitions"):
        op.drop_table("role_definitions")
