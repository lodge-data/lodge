"""OAuth grants may cover a person's whole tenant: ``oauth_grants.project_id`` nullable.

A grant with no project is a tenant-wide connection: its access keys carry no
project allowlist, so they reach exactly the projects the approving person can
open in their tenant, with that person's permissions. A grant with a project
stays confined to it.

Revision ID: 0659
Revises: 0658
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "0659"
down_revision = "0658"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The table is small, but a blocked ALTER queues every read behind it.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.alter_column("oauth_grants", "project_id", nullable=True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    tenant_wide = (
        op.get_bind()
        .execute(text("SELECT count(*) FROM oauth_grants WHERE project_id IS NULL"))
        .scalar_one()
    )
    if tenant_wide:
        raise RuntimeError(
            f"{tenant_wide} OAuth grants cover a whole tenant and have no project. "
            "Revoke or delete them before downgrading past revision 0659."
        )
    op.alter_column("oauth_grants", "project_id", nullable=False)
