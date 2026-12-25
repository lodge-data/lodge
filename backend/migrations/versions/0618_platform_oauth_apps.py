"""Encrypted shared OAuth app registrations."""

import sqlalchemy as sa
from alembic import op

revision = "0618"
down_revision = "0617"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "platform_oauth_apps",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("namespace", sa.String(128), nullable=False, unique=True),
        sa.Column("credentials_encrypted", sa.Text(), nullable=False),
    )


def downgrade():
    op.drop_table("platform_oauth_apps")
