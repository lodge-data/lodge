"""Keep tenant inventory sizes in the same bigint range as asset listings.

Revision ID: 0846_tenant_asset_size_bigint
Revises: 0845_branch_mapping_approvals
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0846_tenant_asset_size_bigint"
down_revision = "0845_branch_mapping_approvals"
branch_labels = None
depends_on = None


def _install(filename: str) -> None:
    # PostgreSQL cannot change the return type of an existing function.
    op.execute("DROP FUNCTION lodge_private.tenant_asset_statuses(boolean, uuid, uuid[])")
    op.execute("DROP FUNCTION lodge_private.tenant_asset_inventory(boolean, uuid, uuid[])")
    op.execute(text((Path(__file__).parents[1] / "sql" / filename).read_text()))


def upgrade() -> None:
    _install("0846_tenant_admin_aggregates.sql")


def downgrade() -> None:
    _install("0818_tenant_admin_aggregates.sql")
