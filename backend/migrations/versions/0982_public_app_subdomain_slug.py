"""Add self-serve subdomain slug to public app publications.

Lets a published app claim a clean ``<slug>.<base>`` address (for example
``basketball.lodge.ac``) with uniqueness enforced across live publications.
Revoking a publication releases its slug so it can be claimed again.

Revision ID: 0982_public_app_subdomain_slug
Revises: 0981_recheck_identity_rules
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0982_public_app_subdomain_slug"
down_revision = "0981_recheck_identity_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "public_app_publications",
        sa.Column("subdomain_slug", sa.String(length=63), nullable=True),
    )
    op.create_check_constraint(
        "ck_public_app_publications_subdomain_slug",
        "public_app_publications",
        "subdomain_slug IS NULL OR subdomain_slug ~ '^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$'",
    )
    op.create_index(
        "uq_public_app_publications_live_subdomain_slug",
        "public_app_publications",
        ["subdomain_slug"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL AND subdomain_slug IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_public_app_publications_live_subdomain_slug",
        table_name="public_app_publications",
    )
    op.drop_constraint(
        "ck_public_app_publications_subdomain_slug",
        "public_app_publications",
        type_="check",
    )
    op.drop_column("public_app_publications", "subdomain_slug")
