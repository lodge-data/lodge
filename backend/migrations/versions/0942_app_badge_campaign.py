"""Let a published app's managers name the campaign its badge link carries.

``public_app_badges`` gains ``utm_source`` and ``utm_campaign``. Both are
nullable: null keeps the default link (``built_with_lodge`` and the app's id),
so every existing badge links exactly as before. A value is a short lowercase
slug, checked in the database as well as by the API.

Revision ID: 0942_app_badge_campaign
Revises: 0941_resolution_pair_verdicts
"""

import sqlalchemy as sa
from alembic import op

revision = "0942_app_badge_campaign"
down_revision = "0941_resolution_pair_verdicts"
branch_labels = None
depends_on = None

_SLUG = "^[a-z0-9][a-z0-9_-]{0,63}$"
_COLUMNS = ("utm_source", "utm_campaign")


def upgrade() -> None:
    for name in _COLUMNS:
        op.add_column("public_app_badges", sa.Column(name, sa.Text(), nullable=True))
        op.create_check_constraint(
            f"ck_public_app_badges_{name}", "public_app_badges", f"{name} ~ '{_SLUG}'"
        )


def downgrade() -> None:
    for name in _COLUMNS:
        op.drop_constraint(f"ck_public_app_badges_{name}", "public_app_badges", type_="check")
        op.drop_column("public_app_badges", name)
