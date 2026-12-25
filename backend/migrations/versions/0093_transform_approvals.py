"""transform approval workflow

Revision ID: 0093
Revises: 0092
Create Date: 2026-04-27 00:35:00.000000

Propose / approve / deny workflow for pinning a specific
:class:`AssetVersion` of a transform as the "production"
version. Two changes:

1. New table ``transform_approval_proposals`` carrying the full
   proposal lifecycle (pending → approved / denied) with one
   pending proposal per transform via a partial unique index.
   Every transition emits a DomainEvent so the activity feed +
   notification dispatcher pick up reviewer decisions.

2. New columns on ``transforms``:
   - ``published_version_id`` — nullable FK to
     ``asset_versions.id`` (ON DELETE SET NULL). Set when an
     approval lands.
   - ``published_at`` — when the current published version
     became published.
   - ``published_by`` — the deciding admin (FK users, ON DELETE
     SET NULL).

The application layer enforces that ``published_version_id``
points at an ``asset_versions`` row whose ``asset_kind='transform'``
and ``asset_id`` matches the transform — Postgres FKs don't
encode polymorphic predicates. The restore endpoint uses the
same cross-kind guard.

Run-time gating (e.g. forcing scheduled runs to use the
published version's source_code) is intentionally NOT changed
here — the approval is recorded but the existing /run behavior
is preserved.

Idempotent guard mirrors the rest of the migration suite.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0093"
down_revision: Union[str, None] = "0092"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_column(table: str, column: str) -> bool:
    return any(c["name"] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def _has_index(table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in sa.inspect(op.get_bind()).get_indexes(table))


def upgrade() -> None:
    if not _has_table("transform_approval_proposals"):
        op.create_table(
            "transform_approval_proposals",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "transform_id",
                sa.Uuid(),
                sa.ForeignKey("transforms.id", ondelete="CASCADE"),
                nullable=False,
            ),
            # ``version_id`` is the AssetVersion being proposed
            # for production. ON DELETE SET NULL so a delete of
            # the version row preserves the audit trail of
            # historical proposals (the version_number denorm
            # below stays readable even if the version row goes).
            sa.Column(
                "version_id",
                sa.Uuid(),
                sa.ForeignKey("asset_versions.id", ondelete="SET NULL"),
                nullable=True,
            ),
            # Denormalized so a list of historical proposals
            # stays human-readable after the FK has been NULLed
            # out by a version delete.
            sa.Column("version_number", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column(
                "proposed_by",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "proposed_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column(
                "decided_by",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("decision_note", sa.Text(), nullable=True),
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
            sa.CheckConstraint(
                "status IN ('pending', 'approved', 'denied')",
                name="ck_transform_approval_status",
            ),
        )
        op.create_index(
            "ix_transform_approval_transform",
            "transform_approval_proposals",
            ["transform_id"],
        )
        op.create_index(
            "ix_transform_approval_status",
            "transform_approval_proposals",
            ["status"],
        )
        # Partial unique on (transform_id) WHERE status='pending'
        # so only ONE pending proposal can exist per transform —
        # operators can't flood the queue with duplicate
        # proposals while a prior is awaiting review. After a
        # decision lands the proposal is no longer pending and
        # the constraint releases for the next round.
        op.create_index(
            "uq_transform_approval_one_pending",
            "transform_approval_proposals",
            ["transform_id"],
            unique=True,
            postgresql_where=sa.text("status = 'pending'"),
        )

    if not _has_column("transforms", "published_version_id"):
        op.add_column(
            "transforms",
            sa.Column(
                "published_version_id",
                sa.Uuid(),
                sa.ForeignKey("asset_versions.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        op.create_index(
            "ix_transform_published_version",
            "transforms",
            ["published_version_id"],
        )
    if not _has_column("transforms", "published_at"):
        op.add_column(
            "transforms",
            sa.Column(
                "published_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )
    if not _has_column("transforms", "published_by"):
        op.add_column(
            "transforms",
            sa.Column(
                "published_by",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )


def downgrade() -> None:
    if _has_column("transforms", "published_by"):
        op.drop_column("transforms", "published_by")
    if _has_column("transforms", "published_at"):
        op.drop_column("transforms", "published_at")
    if _has_column("transforms", "published_version_id"):
        # Guard the index drop — a partial prior downgrade may
        # have removed the index but left the column, in which
        # case an unguarded drop_index raises and leaves the
        # table in a mixed state. Same idempotency posture
        # _has_table / _has_column already use.
        if _has_index("transforms", "ix_transform_published_version"):
            op.drop_index("ix_transform_published_version", table_name="transforms")
        op.drop_column("transforms", "published_version_id")
    if _has_table("transform_approval_proposals"):
        op.drop_index(
            "uq_transform_approval_one_pending",
            table_name="transform_approval_proposals",
        )
        op.drop_index(
            "ix_transform_approval_status",
            table_name="transform_approval_proposals",
        )
        op.drop_index(
            "ix_transform_approval_transform",
            table_name="transform_approval_proposals",
        )
        op.drop_table("transform_approval_proposals")
