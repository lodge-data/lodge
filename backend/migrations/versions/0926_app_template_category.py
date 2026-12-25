"""App template store categories.

Adds ``app_templates.category``, the store category a publisher files a
template under (see ``backend.models.app_templates.CATEGORIES``). Existing
templates have none until their owner republishes with one.

Revision ID: 0926_app_template_category
Revises: 0925_access_hold_relevant_writes
"""

import sqlalchemy as sa
from alembic import op

revision = "0926_app_template_category"
down_revision = "0925_access_hold_relevant_writes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_templates", sa.Column("category", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("app_templates", "category")
