"""managed transform kind

Revision ID: 0196
Revises: 0195
Create Date: 2026-05-17 19:20:00.000000

Adds ``kind='managed'`` for first-party/provider-backed transform
operations. ``operation_kind`` still names the product operation; the
runtime discriminator now has a value for transforms whose source is a
registry config instead of user-authored SQL/Python/notebook code.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0196"
down_revision: Union[str, None] = "0195"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_transform_kind", "transforms", type_="check")
    op.create_check_constraint(
        "ck_transform_kind",
        "transforms",
        "kind IN ('sql', 'python', 'notebook', 'managed')",
    )
    op.drop_constraint("ck_transform_usage_kind", "transform_usage_events", type_="check")
    op.create_check_constraint(
        "ck_transform_usage_kind",
        "transform_usage_events",
        "kind IN ('sql', 'python', 'notebook', 'managed')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_transform_usage_kind", "transform_usage_events", type_="check")
    op.create_check_constraint(
        "ck_transform_usage_kind",
        "transform_usage_events",
        "kind IN ('sql', 'python', 'notebook')",
    )
    op.drop_constraint("ck_transform_kind", "transforms", type_="check")
    op.create_check_constraint(
        "ck_transform_kind",
        "transforms",
        "kind IN ('sql', 'python', 'notebook')",
    )
