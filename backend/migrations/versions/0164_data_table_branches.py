"""create data_table_branches + backfill main branch per DataTable

Revision ID: 0164
Revises: 0163
Create Date: 2026-05-04 02:35:00.000000

The schema mirrors qualitative_branches: each DataTable owns a
set of branches; one is flagged ``is_default``. A branch's
``head_transaction_id`` points at a row in
``data_table_transactions`` and is the read path's entry point
for ``?branch=`` query lookups.

Two upgrades:

1. Create the table + indexes + the partial unique index that
   enforces "exactly one default branch per datatable."
2. Backfill: for every existing DataTable insert a
   ``main`` branch flagged ``is_default=True`` whose
   ``head_transaction_id`` is the table's current
   ``live_transaction_id``. Tables that have no transactions yet
   (theoretical — every existing table has at least the seed
   commit) get a ``head=NULL`` branch so the row exists.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0164"
down_revision: Union[str, None] = "0163"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return inspector.has_table(table)


def upgrade() -> None:
    if not _has_table("data_table_branches"):
        op.create_table(
            "data_table_branches",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "datatable_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column(
                "head_transaction_id",
                postgresql.UUID(as_uuid=True),
                # ``data_table_transactions`` (created by 0160) has
                # no back-reference to branches today, so a regular
                # in-line FK is sufficient. A later ``branch_id``
                # column on transactions will create a circular dep —
                # ``use_alter`` will need to be added to one side of
                # the cycle at that point.
                sa.ForeignKey(
                    "data_table_transactions.id",
                    ondelete="SET NULL",
                    name="fk_data_table_branches_head_transaction_id",
                ),
                nullable=True,
            ),
            sa.Column(
                "is_default",
                sa.Boolean,
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column(
                "created_by",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.UniqueConstraint(
                "datatable_id",
                "name",
                name="uq_data_table_branch_datatable_name",
            ),
        )
        op.create_index(
            "ix_data_table_branches_datatable_id",
            "data_table_branches",
            ["datatable_id"],
        )
        op.create_index(
            "ix_data_table_branches_head_transaction_id",
            "data_table_branches",
            ["head_transaction_id"],
        )
        op.create_index(
            "ix_data_table_branches_name",
            "data_table_branches",
            ["name"],
        )
        op.create_index(
            "ix_data_table_branches_is_default",
            "data_table_branches",
            ["is_default"],
        )
        op.create_index(
            "ix_data_table_branches_tenant_id",
            "data_table_branches",
            ["tenant_id"],
        )
        op.create_index(
            "ix_data_table_branches_archived_at",
            "data_table_branches",
            ["archived_at"],
        )
        op.create_index(
            "ix_data_table_branches_created_by",
            "data_table_branches",
            ["created_by"],
        )
        # Hot lookup: "what's the head of branch X" — covered
        # alongside the FK index above for joinless reads.
        op.create_index(
            "ix_data_table_branches_datatable_head",
            "data_table_branches",
            ["datatable_id", "head_transaction_id"],
        )
        # Exactly one default branch per datatable. Partial index so
        # non-default branches don't collide.
        op.create_index(
            "uq_data_table_branches_default_per_datatable",
            "data_table_branches",
            ["datatable_id"],
            unique=True,
            postgresql_where=sa.text("is_default"),
        )

    # Backfill: every DataTable that doesn't yet have a default
    # branch gets a ``main`` branch pointing at its current
    # live_transaction_id. Idempotent on re-run via the ``WHERE NOT
    # EXISTS`` guard.
    op.execute(
        sa.text(
            """
            INSERT INTO data_table_branches (
                id, created_at, updated_at, archived_at, tenant_id,
                datatable_id, name, description, head_transaction_id,
                is_default, created_by
            )
            SELECT
                gen_random_uuid(),
                now(), now(), NULL,
                dt.tenant_id,
                dt.id,
                'main',
                NULL,
                dt.live_transaction_id,
                true,
                NULL
            FROM data_tables AS dt
            WHERE NOT EXISTS (
                SELECT 1
                FROM data_table_branches AS b
                WHERE b.datatable_id = dt.id
                  AND b.is_default = true
            )
            """
        )
    )


def downgrade() -> None:
    if _has_table("data_table_branches"):
        op.drop_table("data_table_branches")
