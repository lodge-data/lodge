"""Seed the built-in tenant_admin role and grant it to today's tenant admins.

``require_admin`` asks one boolean, ``users.is_admin``, for every administrative
surface in the product. Replacing it with named tenant capabilities needs a
grantable tenant role to hold them, and needs today's admins to already hold that
role -- otherwise the first converted route locks every tenant admin out of their
own tenant, at platform scale.

So this revision is population-PRESERVING by construction and must land before any
route converts:

* ``tenant_admin`` is seeded per tenant with ``scope='tenant'`` and an empty
  capability array, because built-in capability sets are computed in code from the
  catalog's scope and grade fields. Nothing capability-shaped is stored, so adding
  a fifteenth tenant capability later needs no migration.
* Every active ``users.is_admin`` row with a tenant gets a grant. Users with
  ``is_admin`` and a NULL ``tenant_id`` are system operators and deliberately get
  no row: their authority comes from ``is_system_admin_request``, which
  ``require_tenant_capability`` short-circuits on. That mirrors 0439 exactly.

0439 already granted those users the PROJECT ``admin`` role for project authority.
This is the tenant half, and it is a second row rather than a widening of the
first because a project role must never carry tenant authority -- the scope CHECK
on ``role_definitions`` and ``PROJECT_SCOPED_CAPABILITIES`` both depend on it.

The snapshot caveat from 0439 applies here too and is closed in the same change as
this revision, not deferred: the writers of ``users.is_admin``
(``api/admin_users/update.py``, ``modules/tenants/onboarding.py``, and the OIDC /
SCIM group sync) now maintain this grant, so clearing the boolean still revokes
the authority.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0446"
down_revision: Union[str, None] = "0445"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KEY = "tenant_admin"
_NAME = "Tenant admin"
_DESCRIPTION = "Administer the tenant: its users, settings, integrations, and governance."


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not (_has_table("role_definitions") and _has_table("tenant_role_grants")):
        # 0439 is what creates these. A database that somehow lacks them has
        # nothing to seed, and failing here would block an otherwise valid chain.
        return

    # Same tenant set as 0439's builtin seed, and for the same reason: reading
    # only `tenants` or only `projects` misses a tenant that holds grants but has
    # no project row, and that tenant's admins would then have no tenant role.
    op.execute(
        sa.text(
            """
            INSERT INTO role_definitions (
                id, tenant_id, project_id, scope, key, name, description,
                capabilities, builtin, public_label, grants_project_read,
                created_at, updated_at
            )
            SELECT
                gen_random_uuid(), t.tenant_id, NULL, 'tenant', :key, :name,
                :description, '[]'::jsonb, true, 'admin', false,
                now(), now()
            FROM (
                SELECT id AS tenant_id FROM tenants
                UNION SELECT tenant_id FROM projects
                UNION SELECT tenant_id FROM project_members
                UNION SELECT tenant_id FROM project_group_members
                UNION SELECT tenant_id FROM asset_permissions
                UNION SELECT tenant_id FROM access_requests
                UNION SELECT tenant_id FROM tenant_role_grants
                UNION SELECT NULL
            ) AS t
            ON CONFLICT ON CONSTRAINT uq_role_definition_tenant_project_key
            DO NOTHING
            """
        ).bindparams(key=_KEY, name=_NAME, description=_DESCRIPTION)
    )

    # grants_project_read is false: holding tenant_admin says nothing about which
    # projects you may open. Project authority still comes from the project role
    # 0439 granted, so a tenant admin who is removed from a project loses that
    # project without losing tenant administration.
    op.execute(
        sa.text(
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
             AND r.scope = 'tenant'
             AND r.key = :key
             AND r.tenant_id IS NOT DISTINCT FROM u.tenant_id
            WHERE u.is_admin AND u.is_active AND u.tenant_id IS NOT NULL
            ON CONFLICT ON CONSTRAINT uq_tenant_role_grant_principal_role DO NOTHING
            """
        ).bindparams(key=_KEY)
    )


def downgrade() -> None:
    """Remove the tenant_admin grants and the role itself.

    Narrowing, not widening: after this runs nobody holds a tenant capability, so
    any route already converted to require_tenant_capability refuses everyone
    except system operators. That is the safe direction for a downgrade, and it is
    why routes must not convert in a revision earlier than this one.
    """
    if not (_has_table("role_definitions") and _has_table("tenant_role_grants")):
        return
    op.execute(
        sa.text(
            """
            DELETE FROM tenant_role_grants
            WHERE role_id IN (
                SELECT id FROM role_definitions
                WHERE builtin AND scope = 'tenant' AND key = :key
            )
            """
        ).bindparams(key=_KEY)
    )
    op.execute(
        sa.text(
            "DELETE FROM role_definitions WHERE builtin AND scope = 'tenant' AND key = :key"
        ).bindparams(key=_KEY)
    )
