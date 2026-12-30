"""Give every tenant its built-in project roles.

First-run setup created a self-hosted install's organization without them, and a
member's access is a grant of one of these roles, so nobody could be added to
it. Setup now seeds them. This revision backfills the organizations it already
made, writing the rows ``seed_builtin_roles`` writes. A tenant that has them is
left alone.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0987_seed_project_roles"
down_revision: Union[str, None] = "0986_slack_connections"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# scope, key, name, description, public_label, grants_project_read
ROLES = (
    ("project", "viewer", "Viewer", "Read the project's data and work products.", "member", True),
    (
        "project",
        "editor",
        "Editor",
        "Read and change the project's data and work products.",
        "member",
        True,
    ),
    (
        "project",
        "admin",
        "Admin",
        "Full control of the project, including who can reach it.",
        "admin",
        True,
    ),
    (
        "tenant",
        "tenant_admin",
        "Tenant admin",
        "Administer the tenant: its users, settings, integrations, and governance.",
        "member",
        False,
    ),
)


def upgrade() -> None:
    for scope, key, name, description, public_label, grants_project_read in ROLES:
        op.execute(
            sa.text(
                """
                INSERT INTO role_definitions (
                    id, tenant_id, project_id, scope, key, name, description,
                    capabilities, builtin, public_label, grants_project_read,
                    created_at, updated_at
                )
                SELECT
                    gen_random_uuid(), t.id, NULL, :scope, :key, :name,
                    :description, '[]'::jsonb, true, :public_label, :grants_project_read,
                    now(), now()
                FROM tenants AS t
                ON CONFLICT ON CONSTRAINT uq_role_definition_tenant_project_key
                DO NOTHING
                """
            ).bindparams(
                scope=scope,
                key=key,
                name=name,
                description=description,
                public_label=public_label,
                grants_project_read=grants_project_read,
            )
        )


def downgrade() -> None:
    """Leave the rows in place: members hold grants of them."""
