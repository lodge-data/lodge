"""Add the immutable Hive raw sensor-envelope ledger."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0456"
down_revision: Union[str, None] = "0455"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hive_raw_envelopes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("observer", sa.String(length=64), nullable=False),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("modality", sa.String(length=16), nullable=False),
        sa.Column("topic", sa.String(length=256), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("signing_key_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("blob_key", sa.Text(), nullable=False),
        sa.Column("initial_disposition", sa.String(length=16), nullable=False),
        sa.Column("rejection_code", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_hive_raw_envelope_content_hash",
        ),
        sa.CheckConstraint(
            "signing_key_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_hive_raw_envelope_signing_key_fingerprint",
        ),
        sa.CheckConstraint(
            "initial_disposition IN ('accepted','rejected')",
            name="ck_hive_raw_envelope_disposition",
        ),
        sa.CheckConstraint(
            "(initial_disposition = 'accepted' AND rejection_code IS NULL) OR "
            "(initial_disposition = 'rejected' AND rejection_code IS NOT NULL)",
            name="ck_hive_raw_envelope_rejection",
        ),
        sa.CheckConstraint(
            "modality IN ('camera','ble')",
            name="ck_hive_raw_envelope_modality",
        ),
        sa.CheckConstraint("size_bytes > 0", name="ck_hive_raw_envelope_size"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_hive_raw_envelope_message",
        "hive_raw_envelopes",
        ["project_id", "observer", "message_id"],
        unique=True,
    )
    op.create_index(
        "ix_hive_raw_envelope_project_capture",
        "hive_raw_envelopes",
        ["tenant_id", "project_id", "captured_at"],
    )
    op.create_index(
        "ix_hive_raw_envelopes_tenant_id",
        "hive_raw_envelopes",
        ["tenant_id"],
    )
    op.execute(
        """
        CREATE FUNCTION reject_hive_raw_envelope_update()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'hive_raw_envelopes are immutable'
                USING ERRCODE = '55000';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_hive_raw_envelope_immutable
        BEFORE UPDATE ON hive_raw_envelopes
        FOR EACH ROW EXECUTE FUNCTION reject_hive_raw_envelope_update()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_hive_raw_envelope_immutable ON hive_raw_envelopes")
    op.execute("DROP FUNCTION IF EXISTS reject_hive_raw_envelope_update()")
    op.drop_table("hive_raw_envelopes")
