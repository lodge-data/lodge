"""create transform_tests table

Revision ID: 0092
Revises: 0091
Create Date: 2026-04-27 00:15:00.000000

Fixture-based tests for transforms. Operators attach named tests
to a transform; each test carries:

- ``fixture_inputs``: a dict mapping input slot names to row
  arrays — pre-canned DataFrames the test runs against
  instead of live project DataTables.
- ``expected_output``: the row array the transform's output
  must equal (order-independent) for the test to pass.

The test runner spawns the same sandboxed subprocess as
production runs, so a passing test gives operator-meaningful
confidence that the transform behaves correctly under the same
execution path real data hits.

Idempotent guard mirrors the rest of the migration suite.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0092"
down_revision: Union[str, None] = "0091"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("transform_tests"):
        return
    op.create_table(
        "transform_tests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "transform_id",
            sa.Uuid(),
            sa.ForeignKey("transforms.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "fixture_inputs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "expected_output",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        # Last-run-snapshot so the list endpoint can render
        # status badges without re-running. last_outcome is
        # NULL until the first run; pass / fail / error after.
        sa.Column("last_outcome", sa.String(length=16), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "last_actual_output",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        # ``(transform_id, name)`` unique so operators can
        # rename without colliding with another test of the
        # same name on the same transform.
        sa.UniqueConstraint(
            "tenant_id",
            "transform_id",
            "name",
            name="uq_transform_test_name",
            postgresql_nulls_not_distinct=True,
        ),
        # Storage-layer guard on last_outcome so a stray write
        # can't land an unknown status.
        sa.CheckConstraint(
            "last_outcome IN ('pass', 'fail', 'error') OR last_outcome IS NULL",
            name="ck_transform_test_outcome",
        ),
    )
    op.create_index(
        "ix_transform_tests_tenant_id",
        "transform_tests",
        ["tenant_id"],
    )
    op.create_index(
        "ix_transform_tests_transform_id",
        "transform_tests",
        ["transform_id"],
    )
    op.create_index(
        "ix_transform_tests_created_by",
        "transform_tests",
        ["created_by"],
    )


def downgrade() -> None:
    if not _has_table("transform_tests"):
        return
    op.drop_index("ix_transform_tests_created_by", table_name="transform_tests")
    op.drop_index("ix_transform_tests_transform_id", table_name="transform_tests")
    op.drop_index("ix_transform_tests_tenant_id", table_name="transform_tests")
    op.drop_table("transform_tests")
