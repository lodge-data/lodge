"""add data quality rule scheduling state

Revision ID: 0134
Revises: 0133
Create Date: 2026-04-30 10:05:00.000000

Stores per-rule cadence and retry state for scheduled data quality
checks. Existing rules remain due on the first scheduler tick because
``next_scheduled_run_at`` is left null.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0134"
down_revision: Union[str, None] = "0133"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _has_index(table: str, name: str) -> bool:
    return name in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    if not _has_column("data_quality_rules", "schedule_cron"):
        op.add_column(
            "data_quality_rules",
            sa.Column("schedule_cron", sa.String(length=64), nullable=True),
        )
    if not _has_column("data_quality_rules", "last_scheduled_run_at"):
        op.add_column(
            "data_quality_rules",
            sa.Column("last_scheduled_run_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_column("data_quality_rules", "next_scheduled_run_at"):
        op.add_column(
            "data_quality_rules",
            sa.Column("next_scheduled_run_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_column("data_quality_rules", "next_retry_at"):
        op.add_column(
            "data_quality_rules",
            sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_column("data_quality_rules", "retry_count"):
        op.add_column(
            "data_quality_rules",
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        )
        op.alter_column("data_quality_rules", "retry_count", server_default=None)

    if not _has_index("data_quality_rules", "ix_dq_rule_next_scheduled_run"):
        op.create_index(
            "ix_dq_rule_next_scheduled_run",
            "data_quality_rules",
            ["next_scheduled_run_at"],
        )
    if not _has_index("data_quality_rules", "ix_dq_rule_next_retry"):
        op.create_index(
            "ix_dq_rule_next_retry",
            "data_quality_rules",
            ["next_retry_at"],
        )


def downgrade() -> None:
    if _has_index("data_quality_rules", "ix_dq_rule_next_retry"):
        op.drop_index("ix_dq_rule_next_retry", table_name="data_quality_rules")
    if _has_index("data_quality_rules", "ix_dq_rule_next_scheduled_run"):
        op.drop_index("ix_dq_rule_next_scheduled_run", table_name="data_quality_rules")
    for column in (
        "retry_count",
        "next_retry_at",
        "next_scheduled_run_at",
        "last_scheduled_run_at",
        "schedule_cron",
    ):
        if _has_column("data_quality_rules", column):
            op.drop_column("data_quality_rules", column)
