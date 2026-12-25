"""add prev_hash + row_hash to audit_log + backfill the chain

Revision ID: 0076
Revises: 0075
Create Date: 2026-04-20 00:40:00.000000

Append-only hash chain for audit_log. Adds two
nullable varchar(64) columns + back-populates them in a single
upgrade so the chain starts verifiable the moment the migration
runs.

Backfill strategy: walk existing rows in (created_at, id)
order, compute ``row_hash = SHA-256(prev_hash || canonical_row)``
for each, and UPDATE the row. The canonical serialization lives
in ``backend.core.ops.audit_chain.canonicalize_row`` — imported
here so the backfill uses the exact same byte stream the live
writer does. Otherwise the chain would be observable-post-
deploy as "tampered" when the first verify runs.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0076"
down_revision: Union[str, None] = "0075"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    cols = [c["name"] for c in inspector.get_columns(table)]
    return column in cols


def upgrade() -> None:
    if not _has_column("audit_log", "prev_hash"):
        op.add_column(
            "audit_log",
            sa.Column("prev_hash", sa.String(length=64), nullable=True),
        )
    if not _has_column("audit_log", "row_hash"):
        op.add_column(
            "audit_log",
            sa.Column("row_hash", sa.String(length=64), nullable=True),
        )

    # Backfill. Deferred import so the migration can run in
    # environments where the full backend package imports
    # cleanly (the audit_chain module has no side effects on
    # import — pure functions).
    from sqlmodel import Session, select

    from backend.core.ops.audit_chain import compute_row_hash
    from backend.models.audit.logs import AuditLog

    bind = op.get_bind()
    session = Session(bind=bind)
    try:
        stmt = select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        prev_hash: str | None = None
        updated = 0
        for row in session.scalars(stmt).all():
            # Skip rows already hashed (idempotent re-run).
            if row.row_hash is not None:
                prev_hash = row.row_hash
                continue
            row.prev_hash = prev_hash
            row.row_hash = compute_row_hash(prev_hash, row)
            session.add(row)
            prev_hash = row.row_hash
            updated += 1
        session.commit()
    finally:
        session.close()

    # Lock in the chain invariant at the schema level. After
    # backfill every existing row has prev_hash (NULL only on
    # the very first row) + row_hash populated; from here on
    # the column NOT NULL guarantees no code path can land a
    # row-without-a-hash. This is defence-in-depth — the
    # record_event helper always computes a hash, but a future
    # contributor adding a raw INSERT would otherwise bypass
    # the chain silently.
    op.alter_column("audit_log", "row_hash", nullable=False)
    # ``prev_hash`` stays nullable: the chain's first row
    # legitimately has no predecessor.


def downgrade() -> None:
    if _has_column("audit_log", "row_hash"):
        op.drop_column("audit_log", "row_hash")
    if _has_column("audit_log", "prev_hash"):
        op.drop_column("audit_log", "prev_hash")
