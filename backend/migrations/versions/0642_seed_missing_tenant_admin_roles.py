"""Give every tenant its built-in ``tenant_admin`` role, and its admins the grant.

Migration 0446 seeded ``tenant_admin`` for the tenants that existed then, but
``seed_builtin_roles`` (tenant provisioning) seeded only the project built-ins.
Every tenant provisioned since has no ``tenant_admin`` row, so:

* its Roles list omits the role, and an operator cannot see what administering
  the tenant covers;
* ``sync_tenant_admin_grant`` finds no row and grants nothing, so its admins
  hold their authority only through the ``users.is_admin`` short-circuit, never
  through the grant the rest of the authorization model reads.

Provisioning now seeds the role. This revision backfills the tenants that missed
it with 0446's statements (idempotent: ``ON CONFLICT DO NOTHING``), then grants
it to their active ``is_admin`` accounts exactly as 0446 did.

``public_label`` and ``grants_project_read`` are written as the code derives them
for the tenant-admin capability set (``member``, ``false``), and the rows 0446
wrote as ``admin`` are brought into line. Nothing reads ``public_label`` for a
tenant-scope role (it labels project members), so this changes no behavior; it
removes the drift ``test_role_derivation_drift_contract`` guards against.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0642"
down_revision: Union[str, None] = "0641"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KEY = "tenant_admin"
NAME = "Tenant admin"
DESCRIPTION = "Administer the tenant: its users, settings, integrations, and governance."
# As backend.core.authz.builtin_roles derives them for the tenant_admin set; the
# drift contract pins these to the code.
PUBLIC_LABEL = "member"
GRANTS_PROJECT_READ = False


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            INSERT INTO role_definitions (
                id, tenant_id, project_id, scope, key, name, description,
                capabilities, builtin, public_label, grants_project_read,
                created_at, updated_at
            )
            SELECT
                gen_random_uuid(), t.id, NULL, 'tenant', :key, :name,
                :description, '[]'::jsonb, true, :public_label, :grants_project_read,
                now(), now()
            FROM tenants AS t
            ON CONFLICT ON CONSTRAINT uq_role_definition_tenant_project_key
            DO NOTHING
            """
        ).bindparams(
            key=KEY,
            name=NAME,
            description=DESCRIPTION,
            public_label=PUBLIC_LABEL,
            grants_project_read=GRANTS_PROJECT_READ,
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE role_definitions
               SET public_label = :public_label,
                   grants_project_read = :grants_project_read
             WHERE builtin AND scope = 'tenant' AND key = :key
               AND (public_label <> :public_label
                    OR grants_project_read <> :grants_project_read)
            """
        ).bindparams(key=KEY, public_label=PUBLIC_LABEL, grants_project_read=GRANTS_PROJECT_READ)
    )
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
             AND r.tenant_id = u.tenant_id
            WHERE u.is_admin AND u.is_active AND u.tenant_id IS NOT NULL
            ON CONFLICT ON CONSTRAINT uq_tenant_role_grant_principal_role DO NOTHING
            """
        ).bindparams(key=KEY)
    )


def downgrade() -> None:
    """Leave the rows in place.

    The backfilled rows are indistinguishable from the ones 0446 seeded, and
    removing them would strip tenant administration from those tenants' admins
    under every route that reads the grant. Keeping them is the safe direction.
    """
