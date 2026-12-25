"""Find bundles by relationship id through the GIN index under row-level security.

Revision ID: 0847_bundle_relationship_probe
Revises: 0846_tenant_asset_size_bigint
"""

from alembic import op

from backend.migrations.cross_project_links import sql_file

revision = "0847_bundle_relationship_probe"
down_revision = "0846_tenant_asset_size_bigint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sql_file("0847_bundle_relationship_probe.template.sql"))


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION IF EXISTS public.lodge_bundles_holding_relationships(uuid, uuid, uuid[])"
    )
