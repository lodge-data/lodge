"""audit_chain_watermark singleton table

Revision ID: 0100
Revises: 0099
Create Date: 2026-04-27 14:00:00.000000

Tail-truncation defense for the audit hash chain. The chain alone
catches mutations and middle-row deletions but not "delete the last
N rows" — the remaining chain stays internally consistent. This
table holds the head observed at the last authorized write so the
verifier can spot a shortened chain.

Backfills the singleton row from the existing audit_log so an
existing deployment goes from "no watermark" → "watermark matches
current chain" without an intermediate state where verify_chain
flags a truncation that didn't happen.

Concurrency note: the backfill takes the same chain advisory lock
that ``record_event`` holds before inserting an audit row. That
prevents a concurrent write between the count + the insert from
seeding the watermark with a stale count (which would cause a
false-positive "truncated" status on the first verify after the
migration runs against a live deployment). With the lock held the
SELECT and INSERT see a consistent snapshot.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0100"
down_revision = "0099"
branch_labels = None
depends_on = None

WATERMARK_ROW_ID = "00000000-0000-0000-0000-000000000001"


def upgrade() -> None:
    op.create_table(
        "audit_chain_watermark",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latest_hash", sa.String(length=128), nullable=True),
        sa.Column("signature", sa.String(length=128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    bind = op.get_bind()

    # Take the chain advisory lock so a concurrent ``record_event``
    # call during a live deploy can't slip a row in between the
    # count and the insert. The lock is tx-scoped; alembic wraps
    # this migration in a single transaction.
    bind.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('audit_log_chain'))"))

    backfill = bind.execute(
        sa.text(
            """
            SELECT count(*) AS total,
                   (
                       SELECT row_hash FROM audit_log
                       ORDER BY created_at DESC, id DESC LIMIT 1
                   ) AS latest_hash
            FROM audit_log
            """,
        ),
    ).one()
    bind.execute(
        sa.text(
            """
            INSERT INTO audit_chain_watermark
                (id, total_rows, latest_hash, signature, updated_at)
            VALUES
                (:id, :total, :latest, NULL, NOW())
            """,
        ),
        {
            "id": WATERMARK_ROW_ID,
            "total": int(backfill.total or 0),
            "latest": backfill.latest_hash,
        },
    )


def downgrade() -> None:
    op.drop_table("audit_chain_watermark")
